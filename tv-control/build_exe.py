#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Сборка tv_control.exe (один файл, без консоли) через PyInstaller.

Порядок на Windows:
    python fetch_tools.py     # скачать adb и scrcpy в tools/ (нужен интернет)
    python build_exe.py       # собрать exe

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
    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", "tv_control",
        "--collect-submodules", "zeroconf",
        "--collect-submodules", "websocket",
    ]
    tools = os.path.join(HERE, "tools")
    if os.path.isdir(tools):
        args += ["--add-data", f"{tools}{sep}tools"]
    else:
        print("ВНИМАНИЕ: папка tools/ не найдена — adb и scrcpy не войдут в exe. "
              "Запустите сначала fetch_tools.py.")
    args.append("tv_control.py")
    run(args)
    exe = "tv_control.exe" if os.name == "nt" else "tv_control"
    print("\nГотово:", os.path.join(HERE, "dist", exe))


if __name__ == "__main__":
    main()
