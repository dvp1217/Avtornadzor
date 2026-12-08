"""Пути и настройки приложения.

Все данные хранятся в каталоге ``data/`` (по умолчанию рядом с проектом,
можно переопределить переменной окружения ``NORMAI_DATA``).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

APP_NAME = "ИИ инженер"
VERSION = "1.0.0"

# Корень проекта (каталог, в котором лежит папка normai/)
ROOT = Path(__file__).resolve().parent.parent

DATA_DIR = Path(os.environ.get("NORMAI_DATA", ROOT / "data"))
DB_PATH = DATA_DIR / "normai.db"
MODELS_DIR = DATA_DIR / "models"
SETTINGS_PATH = DATA_DIR / "settings.json"

DEFAULT_SETTINGS: dict = {
    # Локальный LLM (OpenAI-совместимый endpoint: llama-server, ollama, LM Studio)
    "llm_enabled": False,
    "llm_base_url": "http://127.0.0.1:8080/v1",
    "llm_model": "qwen2.5-7b-instruct",
    "llm_timeout_sec": 120,
    # Онлайн-проверка статусов (protect.gost.ru / api.faufcc.ru)
    "status_check_enabled": True,
    "http_timeout_sec": 15,
    # Оффлайн-режим: запрет ВСЕХ сетевых запросов (кроме loopback-LLM)
    "offline_mode": False,
    # Автообновление: проверка новой версии приложения при запуске
    "auto_update_check": True,
    "update_repo": "dvp1217/Avtornadzor",
    # Активная тема поиска (tepl_seti / energo / pozh / stroit / None)
    "active_topic": None,
}


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)


def load_settings() -> dict:
    settings = dict(DEFAULT_SETTINGS)
    if SETTINGS_PATH.is_file():
        try:
            settings.update(json.loads(SETTINGS_PATH.read_text("utf-8")))
        except (ValueError, OSError):
            pass
    return settings


def save_settings(settings: dict) -> None:
    ensure_dirs()
    merged = dict(DEFAULT_SETTINGS)
    merged.update(settings)
    SETTINGS_PATH.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2), "utf-8"
    )
