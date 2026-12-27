@echo off
rem Запуск управления ТВ-приставкой (Windows).
cd /d "%~dp0"
python tv_control.py %*
