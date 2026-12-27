#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Скачивает adb (Android Platform-Tools) и scrcpy для Windows, чтобы встроить их в exe.

Запуск перед сборкой:
    python fetch_tools.py

Результат: tools/platform-tools/adb.exe и tools/scrcpy/scrcpy.exe.
Нужен доступ в интернет (dl.google.com и github.com).
"""

import io
import json
import os
import shutil
import sys
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(HERE, "tools")

PLATFORM_TOOLS_URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
SCRCPY_API = "https://api.github.com/repos/Genymobile/scrcpy/releases/latest"
SCRCPY_FALLBACK_TAG = "v5.2"


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "tv-control-build"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return r.read()


def _scrcpy_url():
    """Ссылка на Windows-сборку последнего релиза scrcpy (с запасным вариантом)."""
    try:
        data = json.loads(_get(SCRCPY_API).decode("utf-8"))
        for asset in data.get("assets", []):
            name = asset.get("name", "")
            if name.startswith("scrcpy-win64-") and name.endswith(".zip"):
                return asset["browser_download_url"]
    except Exception as e:
        print(f"Не удалось узнать последний релиз scrcpy ({e}), беру {SCRCPY_FALLBACK_TAG}.")
    tag = SCRCPY_FALLBACK_TAG
    return f"https://github.com/Genymobile/scrcpy/releases/download/{tag}/scrcpy-win64-{tag}.zip"


def _download_into(url, target_name):
    """Скачать zip и распаковать его содержимое в tools/<target_name>."""
    print(f"Скачиваю {url}")
    data = _get(url)
    tmp = os.path.join(TOOLS, "_tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(tmp)
    entries = os.listdir(tmp)
    if len(entries) == 1 and os.path.isdir(os.path.join(tmp, entries[0])):
        src = os.path.join(tmp, entries[0])  # архив с одной папкой внутри
    else:
        src = tmp
    dst = os.path.join(TOOLS, target_name)
    shutil.rmtree(dst, ignore_errors=True)
    shutil.move(src, dst)
    shutil.rmtree(tmp, ignore_errors=True)
    return dst


def main():
    os.makedirs(TOOLS, exist_ok=True)
    _download_into(PLATFORM_TOOLS_URL, "platform-tools")
    _download_into(_scrcpy_url(), "scrcpy")

    adb = os.path.join(TOOLS, "platform-tools", "adb.exe")
    scrcpy = os.path.join(TOOLS, "scrcpy", "scrcpy.exe")
    missing = [p for p in (adb, scrcpy) if not os.path.isfile(p)]
    if missing:
        print("Не найдены файлы:", ", ".join(missing))
        return 1
    print("Готово:", adb)
    print("Готово:", scrcpy)
    return 0


if __name__ == "__main__":
    sys.exit(main())
