@echo off
rem Запуск HDMI Viewer на Windows.
rem Если устройство не указано, программа сама покажет список доступных.
cd /d "%~dp0"
python hdmi_viewer.py %*
