#!/usr/bin/env python3
"""
GRAM Miner Agent — запускается НА GPU-сервере (Colab / Kaggle / VPS / домашний ПК).

Что делает:
  * запускает/останавливает настоящий майнер (команду задаёте вы)
  * отдаёт консоле статистику: GPU, хешрейт (парсится из вывода майнера),
    температуру/мощность (nvidia-smi), принятые шары
  * работает только по токену (AGENT_TOKEN), если он задан

Чего НЕ делает:
  * не спрашивает и не хранит seed-фразу / приватные ключи
  * не подключается ни к чему сам — консоль обращается к нему по HTTP

Запуск (пример):
  python3 miner-agent.py --port 8765 --wallet UQ... \
      --miner-cmd "./gram-mining-pool --address {wallet} --gpu-auto --miner cuda" \
      --token "придумайте-секрет"

Консоль затем опрашивает http://<ваш-хост>:8765/stats . Если сервер за NAT
(Colab/Kaggle), пробросьте порт туннелем, например:
  cloudflared tunnel --url http://localhost:8765
  ngrok http 8765
и вставьте выданный https:// URL в панель.
"""
import argparse
import json
import os
import re
import shlex
import signal
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

START_TS = time.time()
state = {
    "proc": None,
    "log": [],            # последние строки вывода майнера
    "shares_accepted": 0,
    "shares_rejected": 0,
    "hashrate_mhs": 0.0,  # MH/s, обновляется парсером лога / nvidia-smi утилизацией как фолбэк
    "balance_gram": None, # если зададите --balance-file с числом (баланс пула) — консоль начислит прирост
    "lock": threading.Lock(),
    "args": None,
}

HASH_RE = re.compile(r"([\d.]+)\s*(GH/s|MH/s|KH/s|TH/s|H/s)", re.I)
UNIT_DIV = {"th/s": 1e6, "gh/s": 1e3, "mh/s": 1.0, "kh/s": 1e-3, "h/s": 1e-6}


def nvidia_smi():
    """(имя GPU, температура C, мощность W, загрузка %) или (None, 0, 0, 0)."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,temperature.gpu,power.draw,utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip().splitlines()
        if not out:
            return None, 0, 0, 0
        name, temp, power, util = [x.strip() for x in out[0].split(",")]
        return name, float(temp), float(power), float(util)
    except Exception:
        return None, 0, 0, 0


def parse_line(line: str):
    low = line.lower()
    with state["lock"]:
        state["log"].append(line)
        state["log"] = state["log"][-200:]
        if "accepted" in low or "share accepted" in low:
            state["shares_accepted"] += 1
        if "rejected" in low or "share rejected" in low or "invalid" in low:
            state["shares_rejected"] += 1
        m = HASH_RE.search(line)
        if m:
            val = float(m.group(1)) * UNIT_DIV[m.group(2).lower()]
            # не верим одиночным выбросам на порядки больше — сглаживаем
            prev = state["hashrate_mhs"]
            state["hashrate_mhs"] = val if prev == 0 else prev * 0.6 + val * 0.4


def reader_thread(proc):
    for line in proc.stdout:
        parse_line(line.rstrip())
    with state["lock"]:
        state["proc"] = None
        state["hashrate_mhs"] = 0.0


def start_miner(cmd: str):
    with state["lock"]:
        if state["proc"] and state["proc"].poll() is None:
            return {"ok": True, "already": True}
    proc = subprocess.Popen(
        shlex.split(cmd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1, cwd=os.path.dirname(os.path.abspath(__file__)) or ".",
    )
    with state["lock"]:
        state["proc"] = proc
        state["shares_accepted"] = 0
        state["shares_rejected"] = 0
    threading.Thread(target=reader_thread, args=(proc,), daemon=True).start()
    return {"ok": True, "pid": proc.pid}


def stop_miner():
    with state["lock"]:
        proc = state["proc"]
    if proc and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    with state["lock"]:
        state["proc"] = None
        state["hashrate_mhs"] = 0.0
    return {"ok": True}


def read_balance():
    path = state["args"].balance_file
    if not path:
        return None
    try:
        with open(path) as f:
            return float(f.read().strip())
    except Exception:
        return None


def stats():
    name, temp, power, util = nvidia_smi()
    with state["lock"]:
        proc = state["proc"]
        running = bool(proc and proc.poll() is None)
        hr = state["hashrate_mhs"]
        if running and hr == 0 and util:
            # фолбэк: майнер молчит — показываем оценку по утилизации от номинального
            nominal = state["args"].nominal_mhs
            hr = nominal * (util / 100.0) if nominal else 0.0
        return {
            "ok": True,
            "gpuName": name or "GPU (nvidia-smi недоступен)",
            "tempC": temp, "powerW": power, "gpuUtilPct": util,
            "hashrateMHs": round(hr, 2),
            "sharesAccepted": state["shares_accepted"],
            "sharesRejected": state["shares_rejected"],
            "minerRunning": running,
            "balanceGram": read_balance(),
            "uptimeSec": int(time.time() - START_TS),
        }


def authorized(handler, token):
    if not token:
        return True
    auth = handler.headers.get("Authorization", "")
    return auth == f"Bearer {token}" or handler.headers.get("X-Agent-Token") == token


class Handler(BaseHTTPRequestHandler):
    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Agent-Token")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._json(204, {})

    def do_GET(self):
        if not authorized(self, state["args"].token):
            return self._json(401, {"error": "unauthorized: неверный токен агента"})
        if self.path in ("/health", "/"):
            name, *_ = nvidia_smi()
            return self._json(200, {"ok": True, "agent": "gram-miner-agent/1.0", "gpuName": name, "ts": int(time.time())})
        if self.path == "/stats":
            return self._json(200, stats())
        if self.path == "/log":
            with state["lock"]:
                return self._json(200, {"lines": state["log"][-50:]})
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        if not authorized(self, state["args"].token):
            return self._json(401, {"error": "unauthorized: неверный токен агента"})
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            body = {}
        if self.path == "/start":
            cmd = body.get("cmd") or state["args"].miner_cmd
            if not cmd:
                return self._json(400, {"error": "Не задана команда майнера (--miner-cmd или поле cmd)"})
            cmd = cmd.replace("{wallet}", state["args"].wallet or "<ВАШ_TON_АДРЕС>")
            try:
                return self._json(200, start_miner(cmd))
            except Exception as e:
                return self._json(500, {"error": f"Не удалось запустить майнер: {e}"})
        if self.path == "/stop":
            return self._json(200, stop_miner())
        return self._json(404, {"error": "not found"})

    def log_message(self, fmt, *args):
        pass


def main():
    ap = argparse.ArgumentParser(description="GRAM Miner Agent (запускается на GPU-сервере)")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--wallet", default=os.environ.get("WALLET_ADDRESS", ""), help="TON-адрес для подстановки {wallet}")
    ap.add_argument("--miner-cmd", default=os.environ.get("MINER_CMD", ""),
                    help='Команда майнера, напр. "./gram-mining-pool --address {wallet} --gpu-auto --miner cuda"')
    ap.add_argument("--token", default=os.environ.get("AGENT_TOKEN", ""), help="Секретный токен (рекомендуется)")
    ap.add_argument("--nominal-mhs", type=float, default=0, help="Номинальный хешрейт MH/s для фолбэка по утилизации GPU")
    ap.add_argument("--balance-file", default="", help="Файл с балансом пула в GRAM (число) — консоль начислит прирост")
    args = ap.parse_args()
    state["args"] = args
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[gram-agent] listen http://{args.host}:{args.port}  token={'on' if args.token else 'OFF'}  wallet={args.wallet[:6] + '…' if args.wallet else '(не задан)'}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        stop_miner()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: (stop_miner(), exit(0)))
    main()
