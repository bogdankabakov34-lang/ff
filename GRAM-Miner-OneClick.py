#!/usr/bin/env python3
"""
GRAM-Miner-OneClick — ВСЁ в одной программе (Python 3, только стандартная библиотека).

Что делает сам, без ваших действий:
  1. спрашивает только адрес вашего TON-кошелька (публичный UQ.../EQ...)
  2. скачивает официальный lolMiner 1.98a с GitHub и распаковывает его
  3. определяет вашу GPU (nvidia-smi), генерирует секретный токен агента
  4. запускает настоящий майнер InfinityTON (Ethash -> GRAM) на ваш username пула
  5. открывает панель http://127.0.0.1:3000 (статистика, старт/стоп, лог — в браузере)

От вас нужно (один раз):
  * адрес кошелька — в терминале при запуске
  * username пула InfinityTON из Telegram-бота https://t.me/infiniteTON_bot
    (это обязательный аккаунт пула: бот создаёт его под ваш Telegram и привязывает кошелёк выплат;
     username сохраняется в конфиг (~/.gram-miner/config.json), дальше вводить не нужно)

⛔ Seed-фразу / приватный ключ вводить НЕЛЬЗЯ и не нужно: майнинг платит на адрес,
   программа принимает только публичный адрес и отклонит фразу из слов.

Запуск:  python3 GRAM-Miner-OneClick.py          (или: python GRAM-Miner-OneClick.py в Windows)
Флаги:   --wallet UQ... --pool-user USERNAME --algo ETHASH --port 3000
         --install-only   только скачать/установить lolMiner и выйти
         --no-start       не запускать майнер автоматически
         --check          только показать платформу и GPU
"""
import argparse
import base64
import html
import json
import os
import platform
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "1.0.0"
LOLMINER_VERSION = "1.98a"
GITHUB = "https://github.com/Lolliedieb/lolMiner-releases/releases/download/" + LOLMINER_VERSION
DOWNLOAD_URLS = {
    "Linux": (GITHUB + "/lolMiner_v1.98a_Lin64.tar.gz", "lolMiner"),
    "Windows": (GITHUB + "/lolMiner_v1.98a_Win64.zip", "lolMiner.exe"),
}
INF_POOLS = {  # алгоритм -> эндпоинт InfinityTON (конвертирует в GRAM)
    "ETHASH": "ethash.infinityton.com:4444",
    "ETCHASH": "etchash.infinityton.com:4445",
    "KAWPOW": "kawpow.infinityton.com:4446",
    "KASPA": "kheavyhash.infinityton.com:4447",
}
YIELD_PER_MHS_SEC = 0.000008  # оценка GRAM за MH/s*сек (истина — баланс в боте пула)

HOME_DIR = Path.home() / ".gram-miner"
CONFIG_FILE = HOME_DIR / "config.json"
MINER_DIR = HOME_DIR / "miners" / LOLMINER_VERSION

# ------------------------------------------------------------ конфиг
def default_config():
    return {
        "wallet": "",
        "poolUser": "",
        "worker": "rig1",
        "poolHost": "",  # необязательно: "IP:порт" пула напрямую (обход DNS-проблем), пусто = INF_POOLS[algo]
        "algo": "ETHASH",
        "token": secrets.token_urlsafe(24),
        "host": "127.0.0.1",
        "port": 3000,
        "autoStart": True,
        "minerCmd": "",          # необязательно: своя команда (шаблон {miner} {poolUser} {worker} {wallet} {algo} {pool})
        "minerPath": "",
        "earnedEstimateGram": 0.0,
    }


def load_config():
    cfg = default_config()
    try:
        if CONFIG_FILE.exists():
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            cfg.update({k: v for k, v in saved.items() if k in cfg})
    except Exception as e:
        print(f"⚠ Не удалось прочитать конфиг ({e}), использую новый.")
    return cfg


def save_config(cfg):
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_FILE)


# ------------------------------------------------------------ кошелёк
def validate_wallet(addr):
    """Принимает ТОЛЬКО публичный TON-адрес. Seed-фразы отклоняет специально."""
    a = (addr or "").strip()
    if not a:
        return False, "Введите адрес кошелька"
    if any(ch.isspace() for ch in a):
        return False, ("Похоже на seed-фразу (слова через пробел). ⛔ ВВОДИТЬ ЕЁ НЕЛЬЗЯ никуда.\n"
                        "Для майнинга нужен только ПУБЛИЧНЫЙ адрес вида UQ…/EQ… (48 символов) из вашего кошелька.")
    if re.fullmatch(r"-?\d+:[0-9a-fA-F]{64}", a):
        return True, ""
    if re.fullmatch(r"[A-Za-z0-9_-]{48}", a):
        try:
            buf = base64.b64decode(a.replace("-", "+").replace("_", "/"))
            if len(buf) == 36 and buf[0] in (0x11, 0x51):
                return True, ""
        except Exception:
            pass
    return False, "Не похож на TON-адрес. Нужен адрес вида UQ…/EQ… (48 символов) из Tonkeeper / MyTonWallet."


def prompt_wallet():
    print("\n" + "=" * 64)
    print("  GRAM Miner — одна программа на всё")
    print("=" * 64)
    print("Вставьте АДРЕС вашего TON-кошелька (публичный, вида UQ…):")
    print("⛔ Seed-фразу и приватные ключи вводить НЕЛЬЗЯ — они не нужны для майнинга.")
    while True:
        raw = input("Адрес кошелька: ").strip()
        ok, err = validate_wallet(raw)
        if ok:
            return raw
        print("⛔ " + err)


def prompt_pool_user():
    print("\nДля начисления GRAM пул InfinityTON требует username, созданный в его боте:")
    print("  1) откройте https://t.me/infiniteTON_bot -> /start")
    print("  2) выберите GPU rig (ETHW ethash), укажите ваш TON-адрес выплат, придумайте username")
    print("  3) впишите username сюда (один раз — сохранится; Enter = пропустить, укажете в панели)")
    try:
        return input("Username пула InfinityTON (Enter — позже): ").strip()
    except EOFError:
        return ""


# ------------------------------------------------------------ GPU / установка
def detect_gpu():
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=6)
        line = out.stdout.strip().splitlines()[0] if out.stdout.strip() else ""
        return line or None
    except Exception:
        return None


def nvidia_stats():
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,temperature.gpu,power.draw,utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5).stdout.strip().splitlines()
        if not out:
            return None, 0, 0, 0
        name, temp, power, util = [x.strip() for x in out[0].split(",")]
        return name, float(temp), float(power), float(util)
    except Exception:
        return None, 0, 0, 0


def _safe_members(names, dest):
    dest = dest.resolve()
    for n in names:
        target = (dest / n).resolve()
        if dest not in target.parents and target != dest:
            raise RuntimeError(f"extract: опасный путь {n!r}")


def download(url, dest_path):
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    last_err = None
    for attempt in range(1, 4):
        try:
            print(f"  ↓ {url}" + (f"  (попытка {attempt}/3)" if attempt > 1 else ""))
            req = urllib.request.Request(url, headers={"User-Agent": "GRAM-Miner-OneClick/" + VERSION})
            total = 0
            with urllib.request.urlopen(req, timeout=120) as r, open(dest_path, "wb") as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    total += len(chunk)
                    print(f"\r  скачано {total / 1e6:.1f} MB", end="", flush=True)
            print()
            return dest_path
        except Exception as e:
            last_err = e
            print(f"\n  ⚠ загрузка прервалась: {e}")
            if attempt < 3:
                wait = 2 * attempt + 1
                print(f"  повтор через {wait} c…")
                time.sleep(wait)
    raise last_err


def install_lolminer(cfg):
    system = platform.system()
    if system not in DOWNLOAD_URLS:
        raise RuntimeError(f"lolMiner не поддерживает {system}. Поставьте Linux/Windows или укажите --miner-cmd своей командой.")
    url, binary_name = DOWNLOAD_URLS[system]
    binary = MINER_DIR / binary_name
    if binary.exists() and os.access(binary, os.X_OK):
        print(f"✓ lolMiner уже установлен: {binary}")
        cfg["minerPath"] = str(binary)
        return binary
    MINER_DIR.mkdir(parents=True, exist_ok=True)
    archive = HOME_DIR / "downloads" / Path(url).name
    download(url, archive)
    print("  распаковываю…")
    extract_dir = HOME_DIR / "downloads" / ("lolminer-" + LOLMINER_VERSION)
    extract_dir.mkdir(parents=True, exist_ok=True)
    if archive.suffix == ".gz" or str(archive).endswith(".tar.gz"):
        with tarfile.open(archive, "r:gz") as tf:
            _safe_members(tf.getnames(), extract_dir)
            tf.extractall(extract_dir)
    elif archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as zf:
            _safe_members(zf.namelist(), extract_dir)
            zf.extractall(extract_dir)
    found = next(extract_dir.rglob(binary_name), None)
    if not found:
        raise RuntimeError("В архиве lolMiner не найден бинарник " + binary_name)
    shutil.copy2(found, binary)
    if system != "Windows":
        binary.chmod(binary.stat().st_mode | 0o755)
    cfg["minerPath"] = str(binary)
    print(f"✓ lolMiner {LOLMINER_VERSION} установлен: {binary}")
    return binary


# ------------------------------------------------------------ майнер
HASH_RE = re.compile(r"([\d.]+)\s*(GH/s|MH/s|KH/s|TH/s|H/s)", re.I)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")  # lolMiner красит лог ANSI-цветами — в панели они не нужны
UNIT_DIV = {"th/s": 1e6, "gh/s": 1e3, "mh/s": 1.0, "kh/s": 1e-3, "h/s": 1e-6}


class Miner:
    def __init__(self, cfg):
        self.cfg = cfg
        self.proc = None
        self.lock = threading.Lock()
        self.log = []
        self.hashrate = 0.0
        self.shares_ok = 0
        self.shares_bad = 0
        self.started_at = None

    def build_cmd(self):
        cfg = self.cfg
        pool = cfg.get("poolHost") or INF_POOLS.get(cfg.get("algo") or "ETHASH", INF_POOLS["ETHASH"])
        if cfg.get("minerCmd"):
            cmd = (cfg["minerCmd"]
                   .replace("{miner}", cfg.get("minerPath") or "lolMiner")
                   .replace("{poolUser}", cfg.get("poolUser") or "")
                   .replace("{worker}", cfg.get("worker") or "rig1")
                   .replace("{wallet}", cfg.get("wallet") or "")
                   .replace("{algo}", cfg.get("algo") or "ETHASH")
                   .replace("{pool}", pool))
            return shlex.split(cmd, posix=(platform.system() != "Windows"))
        binary = cfg.get("minerPath") or str(MINER_DIR / ("lolMiner.exe" if platform.system() == "Windows" else "lolMiner"))
        user = f"{cfg.get('poolUser')}.{cfg.get('worker') or 'rig1'}"
        return [binary, "--algo", cfg.get("algo") or "ETHASH", "--pool",
                pool,
                "--user", user, "--pass", "x"]

    def _reader(self, proc):
        for line in proc.stdout:
            line = ANSI_RE.sub("", line.rstrip())
            low = line.lower()
            with self.lock:
                self.log.append(line)
                self.log = self.log[-200:]
                if "accepted" in low:
                    self.shares_ok += 1
                if "rejected" in low or "invalid" in low:
                    self.shares_bad += 1
                m = HASH_RE.search(line)
                if m:
                    val = float(m.group(1)) * UNIT_DIV[m.group(2).lower()]
                    prev = self.hashrate
                    self.hashrate = val if prev == 0 else prev * 0.6 + val * 0.4
        with self.lock:
            # только если это всё ещё текущий процесс (при рестарте старый поток
            # не должен затирать ссылку на новый процесс)
            if self.proc is proc:
                self.proc = None
                self.hashrate = 0.0
                self.started_at = None

    def _accrual(self, proc):
        ticks = 0
        while proc.poll() is None:
            time.sleep(1)
            with self.lock:
                hr = self.hashrate
            if hr > 0:
                self.cfg["earnedEstimateGram"] = float(self.cfg.get("earnedEstimateGram") or 0) + hr * YIELD_PER_MHS_SEC
            ticks += 1
            if ticks % 15 == 0:
                try:
                    save_config(self.cfg)
                except Exception:
                    pass

    def start(self):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                return {"ok": True, "already": True}
        if not self.cfg.get("minerCmd") and not self.cfg.get("poolUser"):
            return {"ok": False, "error": "Укажите username из бота https://t.me/infiniteTON_bot в панели ниже — без него пул не начислит GRAM."}
        cmd = self.build_cmd()
        if not self.cfg.get("minerCmd") and not Path(cmd[0]).exists():
            return {"ok": False, "error": "lolMiner не установлен. Перезапустите программу — она скачает его сама."}
        cwd = str(Path(cmd[0]).resolve().parent) if Path(cmd[0]).exists() else str(Path.cwd())
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, bufsize=1, cwd=cwd)
        except Exception as e:
            return {"ok": False, "error": f"Не удалось запустить майнер: {e}"}
        with self.lock:
            self.proc = proc
            self.started_at = time.time()
            self.shares_ok = 0
            self.shares_bad = 0
            self.hashrate = 0.0
        threading.Thread(target=self._reader, args=(proc,), daemon=True).start()
        threading.Thread(target=self._accrual, args=(proc,), daemon=True).start()
        return {"ok": True, "pid": proc.pid, "cmd": " ".join(cmd)}

    def stop(self):
        with self.lock:
            proc = self.proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        try:
            save_config(self.cfg)
        except Exception:
            pass
        return {"ok": True}

    def stats(self):
        name, temp, power, util = nvidia_stats()
        with self.lock:
            return {
                "ok": True,
                "gpuName": name or "GPU не видна (nvidia-smi недоступен)",
                "tempC": temp, "powerW": power, "gpuUtilPct": util,
                "hashrateMHs": round(self.hashrate, 2),
                "sharesAccepted": self.shares_ok, "sharesRejected": self.shares_bad,
                "minerRunning": bool(self.proc and self.proc.poll() is None),
                "uptimeSec": int(time.time() - self.started_at) if self.started_at else 0,
                "estimatedGram": round(float(self.cfg.get("earnedEstimateGram") or 0), 6),
                "wallet": self.cfg.get("wallet") or "",
                "poolUser": self.cfg.get("poolUser") or "",
                "worker": self.cfg.get("worker") or "rig1",
                "algo": self.cfg.get("algo") or "ETHASH",
                "poolHost": self.cfg.get("poolHost") or "",
                "logTail": self.log[-20:],
            }


MINER = None  # выставляется в main()


def authorized(handler, token):
    if not token:
        return True
    auth = handler.headers.get("Authorization", "")
    return auth == f"Bearer {token}" or handler.headers.get("X-Agent-Token") == token \
        or handler.headers.get("X-Token") == token


DASHBOARD_HTML = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<title>GRAM Miner — одна программа</title><style>
body{background:#0b0f17;color:#e8eefc;font-family:system-ui,Arial,sans-serif;margin:0;padding:20px}
h1{font-size:20px} .card{background:#121826;border:1px solid #24314d;border-radius:12px;padding:16px;margin:14px 0;max-width:900px}
button{background:#2f7bff;color:#fff;border:0;border-radius:8px;padding:9px 16px;font-weight:700;cursor:pointer;margin-right:8px}
button.stop{background:#3a1420;color:#ff8f9b} input,select{background:#0a0f1c;color:#e8eefc;border:1px solid #24314d;border-radius:8px;padding:8px;margin:4px 8px 4px 0}
pre{background:#070b14;padding:12px;border-radius:8px;overflow:auto;height:220px;font-size:12px}
big{font-size:28px;font-weight:800} .muted{color:#93a4c3;font-size:13px}
</style></head><body>
<h1>⛏️ GRAM Miner (одна программа)</h1>
<div class="card">
<div>Хешрейт: <big id="hr">0</big> MH/s · <span id="st">—</span></div>
<div class="muted" id="info">GPU: —</div>
<div class="muted" id="earn">Оценка начислений пула: 0 GRAM (истина — баланс в боте пула)</div>
<div style="margin-top:12px">
<button id="start">▶ Старт майнинг</button><button id="stop" class="stop">■ Стоп</button>
</div><div id="msg" style="margin-top:8px"></div></div>
<div class="card"><h3>Настройки (сохраняются)</h3>
<label>TON-адрес <input id="wallet" size="52" value="__WALLET__"></label><br>
<label>Username из бота InfinityTON <input id="poolUser" value="__POOLUSER__"></label>
<label>Worker <input id="worker" size="10" value="__WORKER__"></label>
<label>Алгоритм <select id="algo">
<option>ETHASH</option><option>ETCHASH</option><option>KAWPOW</option><option>KASPA</option>
</select></label>
<label>Хост пула (пусто = авто; IP:порт — если DNS не резолвит домен) <input id="poolHost" value="__POOLHOST__" placeholder="1.2.3.4:4444"></label><br>
<button id="save">💾 Сохранить и перезапустить майнер</button>
<p class="muted">⛔ Сюда вводится только публичный адрес. Seed-фразу не вводите никуда.
Username получают в https://t.me/infiniteTON_bot (GPU rig → ETHW ethash → ваш адрес выплат).</p>
</div>
<div class="card"><h3>Лог майнера</h3><pre id="log"></pre></div>
<script>
const TOKEN="__TOKEN__";
const H={"Authorization":"Bearer "+TOKEN,"Content-Type":"application/json"};
const $=id=>document.getElementById(id);
async function api(p,o={}){const r=await fetch(p,{headers:H,...o});const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||r.status);return d}
$("algo").value="__ALGO__";
$("start").onclick=async()=>{try{const d=await api("/api/start",{method:"POST"});$("msg").textContent="Майнер запущен: "+(d.cmd||"")}catch(e){$("msg").textContent="⛔ "+e.message}};
$("stop").onclick=async()=>{await api("/api/stop",{method:"POST"});$("msg").textContent="Остановлено"};
$("save").onclick=async()=>{try{await api("/api/settings",{method:"POST",body:JSON.stringify({wallet:$("wallet").value.trim(),poolUser:$("poolUser").value.trim(),worker:$("worker").value.trim()||"rig1",algo:$("algo").value,poolHost:$("poolHost").value.trim()})});$("msg").textContent="✅ Сохранено"}catch(e){$("msg").textContent="⛔ "+e.message}};
async function tick(){try{const s=await api("/api/stats");$("hr").textContent=s.hashrateMHs;$("st").textContent=s.minerRunning?"● MINING":"○ остановлен";
$("info").textContent=`${s.gpuName} · ${s.tempC}°C · ${s.powerW} W · шаров ${s.sharesAccepted}/${s.sharesRejected}`;
$("earn").textContent=`Оценка начислений пула: ${s.estimatedGram} GRAM · кошелёк ${s.wallet||"—"} · user ${s.poolUser||"—"}.${s.worker} · ${s.algo}`;
$("log").textContent=(s.logTail||[]).join("\n")}catch(e){}}
tick();setInterval(tick,2000);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Agent-Token, X-Token")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth(self):
        return authorized(self, MINER.cfg.get("token"))

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return {}

    def do_OPTIONS(self):
        self._json(204, {})

    def do_GET(self):
        cfg = MINER.cfg
        if self.path == "/" or self.path == "/index.html":
            page = (DASHBOARD_HTML
                    .replace("__TOKEN__", html.escape(cfg.get("token") or "", quote=True))
                    .replace("__WALLET__", html.escape(cfg.get("wallet") or "", quote=True))
                    .replace("__POOLUSER__", html.escape(cfg.get("poolUser") or "", quote=True))
                    .replace("__POOLHOST__", html.escape(cfg.get("poolHost") or "", quote=True))
                    .replace("__WORKER__", html.escape(cfg.get("worker") or "rig1", quote=True))
                    .replace("__ALGO__", html.escape(cfg.get("algo") or "ETHASH", quote=True)))
            data = page.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if not self._auth():
            return self._json(401, {"error": "unauthorized: неверный токен"})
        if self.path in ("/health", "/api/health"):
            name, *_ = nvidia_stats()
            return self._json(200, {"ok": True, "agent": f"GRAM-Miner-OneClick/{VERSION}", "gpuName": name})
        if self.path in ("/stats", "/api/stats"):
            return self._json(200, MINER.stats())
        if self.path == "/log":
            st = MINER.stats()
            return self._json(200, {"lines": st["logTail"]})
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        if not self._auth():
            return self._json(401, {"error": "unauthorized: неверный токен"})
        if self.path in ("/start", "/api/start"):
            return self._json(200, MINER.start())
        if self.path in ("/stop", "/api/stop"):
            return self._json(200, MINER.stop())
        if self.path == "/api/settings":
            cfg = MINER.cfg
            b = self._body()
            if b.get("wallet") is not None:
                ok, err = validate_wallet(str(b["wallet"]))
                if not ok:
                    return self._json(400, {"error": err})
                cfg["wallet"] = str(b["wallet"]).strip()
            if b.get("poolUser") is not None:
                pu = str(b["poolUser"]).strip()
                if pu and not re.fullmatch(r"[A-Za-z0-9_.\-]{1,80}", pu):
                    return self._json(400, {"error": "Username: только латиница, цифры, . _ -"})
                cfg["poolUser"] = pu
            if b.get("worker"):
                cfg["worker"] = str(b["worker"]).strip()[:40] or "rig1"
            if b.get("poolHost") is not None:
                ph = str(b["poolHost"]).strip()
                if ph and not re.fullmatch(r"[A-Za-z0-9.\-]+:\d{1,5}", ph):
                    return self._json(400, {"error": "Хост пула: формат домен:порт или IP:порт, например 1.2.3.4:4444"})
                cfg["poolHost"] = ph
            if b.get("algo") in INF_POOLS:
                cfg["algo"] = b["algo"]
            save_config(cfg)
            was = MINER.stats()["minerRunning"]
            if was:
                MINER.stop()
                res = MINER.start()
                return self._json(200, {"ok": True, "restarted": res})
            return self._json(200, {"ok": True})
        return self._json(404, {"error": "not found"})

    def log_message(self, fmt, *args):
        pass


# ------------------------------------------------------------ main
def main():
    global MINER
    try:
        sys.stdout.reconfigure(line_buffering=True)  # вывод не теряется в логах при nohup/background
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="GRAM Miner — одна программа: установка lolMiner + майнинг InfinityTON + панель")
    ap.add_argument("--wallet", default="", help="Публичный TON-адрес (UQ.../EQ...)")
    ap.add_argument("--pool-user", default="", help="Username из Telegram-бота InfinityTON)")
    ap.add_argument("--worker", default="", help="Имя воркера (по умолчанию rig1)")
    ap.add_argument("--algo", default="", choices=list(INF_POOLS), help="Алгоритм (по умолчанию ETHASH)")
    ap.add_argument("--pool-host", default="", help="Хост пула IP:порт напрямую (обход DNS), напр. 203.0.113.7:4444")
    ap.add_argument("--host", default="", help="Адрес привязки панели (по умолчанию 127.0.0.1)")
    ap.add_argument("--port", type=int, default=0, help="Порт панели (по умолчанию 3000)")
    ap.add_argument("--token", default="", help="Секретный токен агента (по умолчанию сгенерируется и сохранится)")
    ap.add_argument("--miner-cmd", default="", help="Своя команда майнера вместо скачивания lolMiner")
    ap.add_argument("--install-only", action="store_true", help="Только установить lolMiner и выйти")
    ap.add_argument("--no-start", action="store_true", help="Не запускать майнер автоматически")
    ap.add_argument("--no-open-browser", action="store_true", help="Не открывать браузер")
    ap.add_argument("--check", action="store_true", help="Показать платформу/GPU и выйти")
    args = ap.parse_args()

    cfg = load_config()
    if args.wallet:
        ok, err = validate_wallet(args.wallet)
        if not ok:
            print("⛔ " + err)
            return 2
        cfg["wallet"] = args.wallet.strip()
    if args.pool_user:
        cfg["poolUser"] = args.pool_user.strip()
    if args.worker:
        cfg["worker"] = args.worker.strip()
    if args.algo:
        cfg["algo"] = args.algo
    if getattr(args, "pool_host", ""):
        cfg["poolHost"] = args.pool_host.strip()
    if args.host:
        cfg["host"] = args.host
    if args.port:
        cfg["port"] = args.port
    if args.token:
        cfg["token"] = args.token
    if args.miner_cmd:
        cfg["minerCmd"] = args.miner_cmd

    print("=" * 64)
    print(f"  GRAM-Miner-OneClick v{VERSION} · {platform.system()} {platform.machine()} · Python {platform.python_version()}")
    gpu = detect_gpu()
    print(f"  GPU: {gpu or 'НЕ ВИДНА (нужен драйвер NVIDIA / GPU у провайдера)'}")
    print("=" * 64)
    if args.check:
        print("Проверка завершена.")
        return 0

    interactive = sys.stdin.isatty()
    if not cfg.get("wallet"):
        if not interactive:
            print("⛔ Укажите кошелёк: --wallet UQ... (публичный адрес, не seed-фразу).")
            return 2
        cfg["wallet"] = prompt_wallet()
    else:
        ok, err = validate_wallet(cfg["wallet"])
        if not ok:
            print("⛔ Сохранённый адрес невалиден: " + err)
            return 2

    if not cfg.get("poolUser") and interactive and not args.install_only:
        pu = prompt_pool_user()
        if pu:
            cfg["poolUser"] = pu
    if not cfg.get("poolUser"):
        print("\n⚠ Username пула пока не задан: майнер не стартует, пока не получите его в")
        print("  https://t.me/infiniteTON_bot (GPU rig → ETHW ethash → ваш адрес выплат)")
        print("  Указать можно сейчас (--pool-user), позже в панели, или перезапуском программы.")

    # установка майнера — автоматически
    if cfg.get("minerCmd"):
        print("\n✓ Используется своя команда майнера из --miner-cmd.")
    else:
        print(f"\nУстанавливаю lolMiner {LOLMINER_VERSION} (один раз, дальше из кэша {MINER_DIR})…")
        try:
            install_lolminer(cfg)
        except Exception as e:
            print(f"\n⛔ Не удалось установить lolMiner: {e}")
            print("Проверьте интернет, затем перезапустите программу.")
            return 1
    save_config(cfg)

    print("\nГотово к работе:")
    print(f"  Кошелёк:   {cfg['wallet'][:6]}…{cfg['wallet'][-4:]}")
    print(f"  Пул:       {cfg.get('poolUser') or '(не задан — см. выше)'}.{cfg.get('worker') or 'rig1'} · {cfg.get('algo')}")
    print(f"  Конфиг:    {CONFIG_FILE} (токен агента внутри — никому не показывайте)")

    if args.install_only:
        print("\nТолько установка выполнена. Запуск: python GRAM-Miner-OneClick.py")
        return 0

    MINER = Miner(cfg)
    if cfg.get("autoStart", True) and not args.no_start and cfg.get("poolUser"):
        res = MINER.start()
        print(f"\n▶ Майнер: {res}")
    elif cfg.get("poolUser"):
        print("\nМайнер не запущен (--no-start). Кнопка «Старт» — в панели.")

    server = ThreadingHTTPServer((cfg.get("host") or "127.0.0.1", int(cfg.get("port") or 3000)), Handler)
    url = f"http://{cfg.get('host') or '127.0.0.1'}:{cfg.get('port') or 3000}"
    print(f"\n🌐 Панель: {url}")
    print("   Остановка — Ctrl+C. Этот же порт работает как агент для внешней панели (URL=http://127.0.0.1:8765 не нужен).")
    if (cfg.get("host") or "127.0.0.1") in ("127.0.0.1", "localhost") and not args.no_open_browser:
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстанавливаю майнер…")
        MINER.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
