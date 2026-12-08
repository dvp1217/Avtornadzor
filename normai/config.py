"""Пути и настройки приложения.

Все данные хранятся в каталоге ``data/`` (по умолчанию рядом с проектом,
можно переопределить переменной окружения ``NORMAI_DATA``).
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP_NAME = "ИИ инженер"
VERSION = "1.0.0"

# Корень проекта (каталог, в котором лежит папка normai/).
# В собранной версии (EXE/APK) это каталог внутри сборки.
ROOT = Path(__file__).resolve().parent.parent


def _exe_data_dir() -> Path | None:
    """Каталог data/ рядом с исполняемым файлом (портативные сборки)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "data"
    return None


def _user_data_dir() -> Path:
    """Запасной записываемый каталог (если сборка только на чтение)."""
    bases: list[Path] = []
    try:
        bases.append(Path.home() / ".iinzhener" / "data")
    except (RuntimeError, OSError):
        pass
    bases.append(Path(tempfile.gettempdir()) / "iinzhener-data")
    for base in bases:
        try:
            base.mkdir(parents=True, exist_ok=True)
            return base
        except OSError:
            continue
    return bases[-1]


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_probe"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _pick_data_dir() -> Path:
    """Выбирает каталог данных приложения.

    Приоритет: NORMAI_DATA → каталог с уже существующей базой
    (рядом с exe, затем в проекте) → первый записываемый кандидат →
    пользовательский каталог (база из read-only сборки копируется туда).
    """
    env = os.environ.get("NORMAI_DATA")
    if env:
        return Path(env)

    candidates = [c for c in (_exe_data_dir(), ROOT / "data") if c]

    # 1. Готовая база в записываемом каталоге
    bundled: Path | None = None
    for cand in candidates:
        if not (cand / "normai.db").is_file():
            continue
        if _writable(cand):
            return cand
        bundled = bundled or cand

    # 2. База только на чтение (сборка) — копируем к пользователю
    if bundled is not None:
        dest = _user_data_dir()
        for name in ("normai.db", "settings.json"):
            src = bundled / name
            if src.is_file() and not (dest / name).is_file():
                shutil.copy2(src, dest / name)
        return dest

    # 3. Базы нет — первый записываемый каталог
    for cand in candidates:
        if _writable(cand):
            return cand
    return _user_data_dir()


DATA_DIR = _pick_data_dir()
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
