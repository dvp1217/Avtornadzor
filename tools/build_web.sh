#!/usr/bin/env bash
# Сборка веб-версии для размещения онлайн (статика Flutter Web).
# Результат: build/web/ — залейте на любой хостинг (nginx, GitHub Pages…)
set -euo pipefail
cd "$(dirname "$0")/.."

python3 -m pip install -r requirements.txt
python3 -m normai.cli init

flet build web app/main.py --yes --no-cdn
echo "Готово! Веб-версия: build/web/"
echo "Локальный просмотр: python3 -m http.server 8080 --directory build/web"
