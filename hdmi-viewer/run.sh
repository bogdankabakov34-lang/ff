#!/bin/sh
# Запуск HDMI Viewer на Linux/macOS.
# Если устройство не указано, программа сама покажет список доступных.
set -e
cd "$(dirname "$0")"
exec python3 hdmi_viewer.py "$@"
