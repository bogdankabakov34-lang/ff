@echo off
title GRAM Miner - OneClick
cd /d "%~dp0"
py -3 GRAM-Miner-OneClick.py %*
if errorlevel 9009 (
  echo.
  echo Python (py) не найден, пробую python...
  python GRAM-Miner-OneClick.py %*
  if errorlevel 9009 (
    echo.
    echo ERROR: Python 3 not found. Install it: https://www.python.org/downloads/
    echo Tick "Add python.exe to PATH" during install.
  )
)
pause
