#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Сборка hdmi_viewer.exe (один файл) через PyInstaller.

Запуск на Windows (нужен установленный Python 3.8+):
    python build_exe.py

Результат: dist/hdmi_viewer.exe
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
    run([
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--console",
        "--name", "hdmi_viewer",
        "--collect-all", "cv2",
        "hdmi_viewer.py",
    ])
    exe = "hdmi_viewer.exe" if os.name == "nt" else "hdmi_viewer"
    print("\nГотово:", os.path.join(HERE, "dist", exe))


if __name__ == "__main__":
    main()
