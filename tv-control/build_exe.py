#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Сборка tv_control.exe (один файл) через PyInstaller.

Запуск на Windows (нужен установленный Python 3.8+):
    python build_exe.py

Результат: dist/tv_control.exe
Собирать exe можно только на той ОС, для которой он нужен (Windows -> .exe).
"""

import os
import subprocess
import sys

# Вывод в UTF-8 даже когда stdout перенаправлен (иначе на Windows падает на кириллице).
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))


def run(cmd):
    print(">", " ".join(cmd))
    subprocess.check_call(cmd, cwd=HERE)


def main():
    run([sys.executable, "-m", "pip", "install", "--upgrade", "-r", "requirements.txt", "pyinstaller>=6.0"])
    sep = ";" if os.name == "nt" else ":"
    run([
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--console",
        "--name", "tv_control",
        "--add-data", f"web{sep}web",
        "--collect-submodules", "zeroconf",
        "--collect-submodules", "websocket",
        "tv_control.py",
    ])
    exe = "tv_control.exe" if os.name == "nt" else "tv_control"
    print("\nГотово:", os.path.join(HERE, "dist", exe))
    print("Для показа экрана Android TV рядом положите adb и scrcpy или добавьте их в PATH.")


if __name__ == "__main__":
    main()
