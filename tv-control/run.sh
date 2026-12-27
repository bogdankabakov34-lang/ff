#!/bin/sh
# Запуск управления ТВ-приставкой (Linux/macOS).
set -e
cd "$(dirname "$0")"
exec python3 -u tv_control.py "$@"
