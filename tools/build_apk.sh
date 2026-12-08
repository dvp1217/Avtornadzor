#!/usr/bin/env bash
# Сборка APK (Linux/macOS). Требования: Python 3.10+, JDK 17, Android SDK.
# Flet сам установит JDK/SDK при первой сборке. Результат: build/apk/
set -euo pipefail
cd "$(dirname "$0")/.."

python3 -m pip install -r requirements.txt
python3 -m normai.cli init

flet build apk app/main.py --yes --split-per-abi
echo "Готово! APK: build/apk/"
