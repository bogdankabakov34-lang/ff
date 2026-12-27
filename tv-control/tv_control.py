#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Управление ТВ-приставкой с ПК без карты захвата.

Что делает:
  1. Ищет ТВ/приставки в локальной сети (SSDP + mDNS).
  2. Открывает веб-страницу (отдельное окно браузера) с пультом.
  3. Android TV / Fire TV: показывает экран приставки в отдельном окне
     через scrcpy и даёт полное управление (мышь, клавиатура, пульт).
  4. Samsung Tizen: пульт по сети (WebSocket).
  5. LG webOS: пульт по сети (WebSocket), базовый вариант.

Запуск:
    python3 tv_control.py
    python3 tv_control.py --port 8765 --host 127.0.0.1
    python3 tv_control.py --scan        # только показать устройства и выйти

Зависимости: websocket-client, zeroconf (см. requirements.txt).
Для показа экрана Android TV дополнительно нужны adb и scrcpy.
"""

import argparse
import json
import os
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import discovery
import remotes

def _app_dir():
    """Папка с ресурсами: при сборке PyInstaller — распакованная временная папка."""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


WEB_DIR = os.path.join(_app_dir(), "web")

# Активное подключение к пульту (один девайс одновременно).
_state = {
    "remote": None,
    "device": None,
    "lock": threading.Lock(),
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # Тихий лог, печатаем только важное.
        pass

    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length) if length else b"{}"
            return json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            return {}

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send_file("index.html", "text/html; charset=utf-8")
        elif path == "/api/tools":
            self._send_json({
                "adb": remotes.adb_available(),
                "scrcpy": remotes.scrcpy_available(),
                "adb_path": remotes.find_executable("adb"),
                "scrcpy_path": remotes.find_executable("scrcpy"),
            })
        elif path == "/api/status":
            self._send_json({
                "connected": _state["remote"] is not None,
                "device": _state["device"],
            })
        else:
            self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        data = self._read_json()

        if path == "/api/scan":
            self._handle_scan()
        elif path == "/api/connect":
            self._handle_connect(data)
        elif path == "/api/disconnect":
            self._handle_disconnect()
        elif path == "/api/key":
            self._handle_key(data)
        elif path == "/api/scrcpy":
            self._handle_scrcpy(data)
        else:
            self._send_json({"error": "not found"}, 404)

    def _send_file(self, name, content_type):
        full = os.path.join(WEB_DIR, name)
        try:
            with open(full, "rb") as f:
                body = f.read()
        except OSError:
            self._send_json({"error": "web-файл не найден"}, 500)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _handle_scan(self):
        def work():
            try:
                devices = discovery.scan_all()
                self._send_json({"ok": True, "devices": devices})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)})

        threading.Thread(target=work, daemon=True).start()

    def _handle_connect(self, data):
        ip = data.get("ip")
        kind = (data.get("type") or "").lower()
        if not ip:
            self._send_json({"ok": False, "error": "Не указан IP"})
            return
        with _state["lock"]:
            if _state["remote"] is not None:
                _state["remote"] = None
            try:
                remote = remotes.make_remote({"ip": ip, "type": kind})
                remote.connect()
                _state["remote"] = remote
                _state["device"] = {"ip": ip, "type": kind}
                print(f"Подключено: {ip} ({kind})")
                self._send_json({"ok": True})
            except Exception as e:
                _state["remote"] = None
                print(f"Ошибка подключения к {ip}: {e}")
                self._send_json({"ok": False, "error": str(e)})

    def _handle_disconnect(self):
        with _state["lock"]:
            remote = _state["remote"]
            _state["remote"] = None
            _state["device"] = None
        try:
            if remote is not None:
                close = getattr(remote, "close", None) or getattr(remote, "disconnect", None)
                if close:
                    close()
        except Exception:
            pass
        self._send_json({"ok": True})

    def _handle_key(self, data):
        remote = _state["remote"]
        if remote is None:
            self._send_json({"ok": False, "error": "Нет подключения"})
            return
        key = data.get("key")
        if not key:
            self._send_json({"ok": False, "error": "Не указана кнопка"})
            return
        try:
            remote.key(key)
            self._send_json({"ok": True})
        except Exception as e:
            print(f"Ошибка кнопки {key}: {e}")
            self._send_json({"ok": False, "error": str(e)})

    def _handle_scrcpy(self, data):
        ip = data.get("ip")
        if not ip:
            self._send_json({"ok": False, "error": "Не указан IP"})
            return
        if not remotes.scrcpy_available():
            self._send_json({
                "ok": False,
                "error": "scrcpy не найден. Установите scrcpy (и adb).",
            })
            return
        try:
            # Сначала пробуем подключить ADB по сети.
            if remotes.adb_available():
                subprocess.run(
                    [remotes.find_executable("adb"), "connect", f"{ip}:5555"],
                    capture_output=True, text=True, timeout=15,
                )
            cmd = [
                remotes.find_executable("scrcpy"),
                "--tcpip", f"{ip}:5555",
                "--window-title", f"Приставка {ip}",
            ]
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            print("Запущен scrcpy:", " ".join(cmd))
            self._send_json({"ok": True})
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)})


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Управление ТВ-приставкой с ПК через сеть (пульт + экран для Android TV)."
    )
    p.add_argument("--host", default="127.0.0.1", help="Адрес для веб-интерфейса (по умолчанию 127.0.0.1)")
    p.add_argument("--port", type=int, default=8765, help="Порт веб-интерфейса (по умолчанию 8765)")
    p.add_argument("--no-browser", action="store_true", help="Не открывать браузер автоматически")
    p.add_argument("--scan", action="store_true", help="Только просканировать сеть и выйти")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    if args.scan:
        print("Сканирую сеть…")
        devices = discovery.scan_all()
        if not devices:
            print("Устройства не найдены. Проверьте, что ТВ/приставка и ПК в одной сети.")
            return 1
        print(f"Найдено устройств: {len(devices)}")
        for d in devices:
            name = d.get("friendly_name") or d.get("model") or d.get("name") or "—"
            print(f"  {d['ip']:<16} {d.get('type') or 'unknown':<9} {name}")
        return 0

    open_host = "127.0.0.1" if args.host in ("0.0.0.0", "::", "") else args.host
    url = f"http://{open_host}:{args.port}/"
    print("=" * 56)
    print("  Управление ТВ-приставкой")
    print("=" * 56)
    print(f"  Откройте в браузере: {url}")
    print()
    print("  Поддержка:")
    print("    Android TV / Fire TV — пульт (adb) + экран (scrcpy)")
    print("    Samsung Tizen       — пульт (WebSocket)")
    print("    LG webOS            — пульт (WebSocket, базовый)")
    print()
    print("  Для показа экрана Android TV установите adb и scrcpy")
    print("  (подробности в README.md).")
    print("=" * 56)

    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстанавливаю…")
    finally:
        server.server_close()
        with _state["lock"]:
            remote = _state["remote"]
            _state["remote"] = None
        try:
            if remote is not None:
                close = getattr(remote, "close", None) or getattr(remote, "disconnect", None)
                if close:
                    close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    sys.exit(main())
