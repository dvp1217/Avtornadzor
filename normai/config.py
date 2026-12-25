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
VERSION = "1.5.1"

# Корень проекта (каталог, в котором лежит папка normai/).
# В собранной версии (EXE/APK) это каталог внутри сборки.
ROOT = Path(__file__).resolve().parent.parent


def _exe_data_dir() -> Path | None:
    """Каталог data/ рядом с исполняемым файлом (портативные сборки).

    ``sys.frozen`` ставит только PyInstaller; в сборках Flet
    (serious_python) ``sys.executable`` перенаправлен на главный exe
    приложения, поэтому достаточно взять каталог рядом с ним. В dev-окружении
    это каталог интерпретатора (.venv/bin) — базы там нет, и на подбор
    данных этот кандидат влияет только если база действительно лежит рядом.
    """
    if not sys.executable:
        return None
    try:
        # Без resolve(): sys.executable уже абсолютен, а resolve() на
        # Windows-раннерах падал на служебных путях хоста (OSError).
        return Path(sys.executable).parent / "data"
    except (OSError, ValueError):
        return None


def _android_data_dir() -> Path | None:
    """Постоянный каталог данных на Android (``<files>/data``).

    Готовый payload (app.zip) распаковывается в ``<files>/flet/app`` и
    ПОЛНОСТЬЮ пересоздаётся при каждом обновлении APK, поэтому базу и
    настройки храним в соседнем ``<files>/data`` — его serious_python не
    трогает (см. serious_python_android.dart, prepareApp(): «leave the
    sibling <support>/data (user data) alone — it must survive app
    updates»).
    """
    if os.environ.get("FLET_PLATFORM") != "android" and sys.platform != "android":
        return None
    pythonhome = os.environ.get("PYTHONHOME")
    if not pythonhome:
        return None
    base = Path(pythonhome)
    # PYTHONHOME на Android указывает на <files>/flet
    if base.name != "flet":
        return None
    return base.parent / "data"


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

    Приоритет: NORMAI_DATA → Android-каталог, переживающий обновления APK →
    каталог с уже существующей базой (рядом с exe, затем в проекте) →
    каталог проекта/бандла → пользовательский каталог (база из read-only
    сборки копируется туда).
    """
    env = os.environ.get("NORMAI_DATA")
    if env:
        return Path(env)

    # Android: постоянный <files>/data, бандл переносится туда при первом
    # запуске (сам payload при обновлении APK пересоздаётся).
    android = _android_data_dir()
    if android is not None and _writable(android):
        if not (android / "normai.db").is_file():
            bundled = ROOT / "data"
            if (bundled / "normai.db").is_file():
                try:
                    for item in bundled.glob("normai.db*"):
                        if not (android / item.name).is_file():
                            shutil.copy2(item, android / item.name)
                except OSError:
                    pass
        if (android / "normai.db").is_file():
            return android
        # база не появилась — обычный подбор ниже (appDir/data и т.п.)

    root_data = ROOT / "data"
    exe_data = _exe_data_dir()
    candidates = [c for c in (exe_data, root_data) if c]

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

    # 3. Базы нет — каталог проекта/бандла, затем рядом с exe, затем user
    for cand in (root_data, exe_data):
        if cand and _writable(cand):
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
    # Анти-зависание: модель не ответила первым токеном за N секунд →
    # попытка прерывается; пауза между токенами больше N секунд → тоже.
    "llm_first_token_sec": 45,
    "llm_silence_sec": 30,
    # Сколько попыток подряд (с паузой), прежде чем показать пункты без ИИ.
    "llm_attempts": 2,
    # Лимит токенов ответа: у моделей с «мышлением» (qwen3) расходуются
    # и на рассуждения — 700 не хватало, ответ выходил пустым.
    "llm_max_tokens": 2048,
    # Контекст для ИИ: сколько пунктов уходит в модель (не путать с
    # показанными 12) и предельный объём контекста в символах.
    "llm_answer_clauses": 8,
    "llm_context_chars": 12000,
    # Онлайн-проверка статусов (protect.gost.ru / api.faufcc.ru)
    "status_check_enabled": True,
    "http_timeout_sec": 15,
    # Оффлайн-режим: запрет ВСЕХ сетевых запросов (кроме loopback-LLM)
    "offline_mode": False,
    # Автообновление: проверка новой версии приложения при запуске
    "auto_update_check": True,
    # Тихая установка обновлений программы (Windows, без подтверждения).
    # Выключено по умолчанию — включать осознанно.
    "auto_install_updates": False,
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
