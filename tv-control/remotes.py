# -*- coding: utf-8 -*-
"""
Управление ТВ/приставками с ПК.

Поддерживается:
  * Android TV / Fire TV — через ADB (кнопки) и scrcpy (экран + мышь/клавиатура);
  * Samsung Tizen — через WebSocket (порт 8001/8002);
  * LG webOS — базовый вариант через WebSocket (порт 3001); при неудаче
    используйте официальное приложение LG TV Remote.

Звук и видео самой приставки этими способами не передаются — только управление.
"""

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time

# ---- Коды кнопок Android (KEYCODE_*) ----
ANDROID_KEYS = {
    "up": "KEYCODE_DPAD_UP",
    "down": "KEYCODE_DPAD_DOWN",
    "left": "KEYCODE_DPAD_LEFT",
    "right": "KEYCODE_DPAD_RIGHT",
    "ok": "KEYCODE_DPAD_CENTER",
    "enter": "KEYCODE_ENTER",
    "back": "KEYCODE_BACK",
    "home": "KEYCODE_HOME",
    "menu": "KEYCODE_MENU",
    "volume_up": "KEYCODE_VOLUME_UP",
    "volume_down": "KEYCODE_VOLUME_DOWN",
    "mute": "KEYCODE_VOLUME_MUTE",
    "play_pause": "KEYCODE_MEDIA_PLAY_PAUSE",
    "stop": "KEYCODE_MEDIA_STOP",
    "power": "KEYCODE_POWER",
}

# ---- Ключи Samsung Tizen ----
SAMSUNG_KEYS = {
    "up": "KEY_UP",
    "down": "KEY_DOWN",
    "left": "KEY_LEFT",
    "right": "KEY_RIGHT",
    "ok": "KEY_ENTER",
    "enter": "KEY_ENTER",
    "back": "KEY_RETURN",
    "home": "KEY_HOME",
    "menu": "KEY_MENU",
    "volume_up": "KEY_VOLUP",
    "volume_down": "KEY_VOLDOWN",
    "mute": "KEY_MUTE",
    "play_pause": "KEY_PLAY",
    "stop": "KEY_STOP",
    "power": "KEY_POWER",
}

# ---- Ключи LG webOS ----
LG_KEYS = {
    "up": "UP",
    "down": "DOWN",
    "left": "LEFT",
    "right": "RIGHT",
    "ok": "ENTER",
    "enter": "ENTER",
    "back": "BACK",
    "home": "HOME",
    "menu": "MENU",
    "volume_up": "VOLUMEUP",
    "volume_down": "VOLUMEDOWN",
    "mute": "MUTE",
    "play_pause": "PLAY",
    "stop": "STOP",
    "power": "POWER",
}


def _base_dir():
    """Папка с ресурсами: в exe — распакованная папка PyInstaller, иначе папка файла."""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


# Где лежат встроенные инструменты относительно папки tools/.
_BUNDLED = {
    "adb": os.path.join("platform-tools", "adb"),
    "scrcpy": os.path.join("scrcpy", "scrcpy"),
}


def bundled_tool(name):
    """Путь к инструменту, встроенному в exe/папку проекта (или None)."""
    rel = _BUNDLED.get(name)
    if not rel:
        return None
    suffix = ".exe" if os.name == "nt" else ""
    path = os.path.join(_base_dir(), "tools", rel + suffix)
    return path if os.path.isfile(path) else None


def find_tool(name):
    """Сначала встроенная версия, потом системный PATH."""
    return bundled_tool(name) or shutil.which(name)


def quiet_kwargs():
    """Не показывать окно консоли для вызовов adb (важно для exe без консоли)."""
    if os.name == "nt":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


def find_executable(name):
    return find_tool(name)


def adb_available():
    return find_tool("adb") is not None


def scrcpy_available():
    return find_tool("scrcpy") is not None


class AdbRemote:
    """Управление Android TV / Fire TV через ADB."""

    def __init__(self, ip, port=5555):
        self.ip = ip
        self.port = port
        self.connected = False

    def _adb(self, *args, timeout=10):
        adb = find_tool("adb")
        if not adb:
            raise RuntimeError("adb не найден. Установите Android SDK Platform-Tools.")
        cmd = [adb, *args]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **quiet_kwargs())

    def connect(self):
        if not adb_available():
            raise RuntimeError("adb не найден")
        r = self._adb("connect", f"{self.ip}:{self.port}")
        out = (r.stdout or "") + (r.stderr or "")
        self.connected = "connected" in out.lower() or "already connected" in out.lower()
        if not self.connected:
            raise RuntimeError(f"Не удалось подключиться к {self.ip}:{self.port}. {out.strip()}")
        return True

    def key(self, name):
        code = ANDROID_KEYS.get(name)
        if not code:
            raise ValueError(f"Неизвестная кнопка: {name}")
        r = self._adb("-s", f"{self.ip}:{self.port}", "shell", "input", "keyevent", code)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout or "ошибка adb").strip())
        return True

    def disconnect(self):
        try:
            self._adb("disconnect", f"{self.ip}:{self.port}")
        except Exception:
            pass


class SamsungRemote:
    """Управление Samsung Tizen через WebSocket."""

    def __init__(self, ip, port=8001, name="tv-control"):
        self.ip = ip
        self.port = port
        self.name = name
        self.ws = None
        self.token = None

    def connect(self):
        import websocket  # websocket-client
        url = f"ws://{self.ip}:{self.port}/api/v2/channels/samsung.remote.control?name={self._b64(self.name)}"
        try:
            self.ws = websocket.create_connection(url, timeout=5)
        except Exception as e:
            raise RuntimeError(f"Не удалось подключиться к {self.ip}:{self.port}: {e}")
        # Новые ТВ присылают token в первом сообщении.
        try:
            first = self.ws.recv()
            try:
                data = json.loads(first)
                self.token = data.get("data", {}).get("token")
            except Exception:
                pass
        except Exception:
            pass
        return True

    @staticmethod
    def _b64(s):
        return base64.b64encode(s.encode()).decode()

    def key(self, name):
        key = SAMSUNG_KEYS.get(name)
        if not key:
            raise ValueError(f"Неизвестная кнопка: {name}")
        if self.ws is None:
            raise RuntimeError("Нет подключения")
        params = {
            "Cmd": "Click",
            "DataOfCmd": key,
            "Option": "false",
            "TypeOfRemote": "SendRemoteKey",
        }
        if self.token:
            params["token"] = self.token
        msg = {"method": "ms.remote.control", "params": params}
        self.ws.send(json.dumps(msg))
        return True

    def close(self):
        try:
            if self.ws:
                self.ws.close()
        except Exception:
            pass


class LgRemote:
    """
    Базовое управление LG webOS через WebSocket (порт 3001).
    При первом подключении на телевизоре появится запрос на сопряжение —
    подтвердите его. Функция может не работать на новых прошивках.
    """

    def __init__(self, ip, port=3001, client_key=None):
        self.ip = ip
        self.port = port
        self.client_key = client_key or self._make_key()
        self.ws = None
        self.registered = False

    @staticmethod
    def _make_key():
        import secrets
        return secrets.token_hex(16)

    def connect(self, timeout=6.0):
        import websocket
        url = f"ws://{self.ip}:{self.port}"
        try:
            self.ws = websocket.create_connection(url, timeout=timeout)
        except Exception as e:
            raise RuntimeError(f"Не удалось подключиться к {self.ip}:{self.port}: {e}")

        # Регистрация: webOS требует подтверждения на самом ТВ.
        reg = {
            "type": "register",
            "payload": {
                "forcePairing": True,
                "pairingType": "PROMPT",
                "clientKey": self.client_key,
                "message": "register",
            },
        }
        try:
            self.ws.send(json.dumps(reg))
            end = time.time() + timeout
            while time.time() < end:
                raw = self.ws.recv()
                data = json.loads(raw)
                if data.get("type") == "registered":
                    self.registered = True
                    key = (data.get("payload") or {}).get("client-key")
                    if key:
                        self.client_key = key
                    return True
                if data.get("type") == "error":
                    raise RuntimeError(f"LG отклонил регистрацию: {data}")
        except RuntimeError:
            raise
        except Exception as e:
            raise RuntimeError(f"Ошибка регистрации на LG: {e}")
        raise RuntimeError("LG не ответил на запрос регистрации (таймаут)")

    def key(self, name):
        key = LG_KEYS.get(name)
        if not key:
            raise ValueError(f"Неизвестная кнопка: {name}")
        if self.ws is None:
            raise RuntimeError("Нет подключения")
        msg = {
            "type": "request",
            "id": f"key_{int(time.time() * 1000)}",
            "uri": "ssap://com.webos.service.tv.remote.controller/sendKey",
            "payload": {"key": key},
        }
        try:
            self.ws.send(json.dumps(msg))
        except Exception as e:
            raise RuntimeError(f"Ошибка отправки кнопки: {e}")
        return True

    def close(self):
        try:
            if self.ws:
                self.ws.close()
        except Exception:
            pass


def make_remote(device, logger=print):
    """Создать пульт по типу устройства."""
    kind = (device.get("type") or "").lower()
    ip = device.get("ip")
    if not ip:
        raise RuntimeError("У устройства нет IP-адреса")
    if kind == "android":
        return AdbRemote(ip)
    if kind == "samsung":
        return SamsungRemote(ip)
    if kind == "lg":
        return LgRemote(ip)
    raise RuntimeError(
        f"Управление для типа '{kind}' не поддерживается. "
        "Поддерживаются: android, samsung, lg."
    )
