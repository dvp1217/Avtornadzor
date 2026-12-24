"""
normai.config
=============
Загрузка/сохранение настроек приложения (data/settings.json).
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Optional

DEFAULT_SETTINGS = {
    "llm_endpoint": "http://127.0.0.1:8080/v1",
    "llm_model": "qwen2.5-7b-instruct-q4_k_m",
    "llm_enabled": False,          # ИИ-ответ выключен по умолчанию (основной режим — поиск)
    "llm_timeout": 60,
    "offline_mode": False,
    "auto_update_check": True,
    "theme": "light",
}


@dataclass
class Settings:
    llm_endpoint: str = DEFAULT_SETTINGS["llm_endpoint"]
    llm_model: str = DEFAULT_SETTINGS["llm_model"]
    llm_enabled: bool = DEFAULT_SETTINGS["llm_enabled"]
    llm_timeout: int = DEFAULT_SETTINGS["llm_timeout"]
    offline_mode: bool = DEFAULT_SETTINGS["offline_mode"]
    auto_update_check: bool = DEFAULT_SETTINGS["auto_update_check"]
    theme: str = DEFAULT_SETTINGS["theme"]

    @classmethod
    def load(cls, path: str) -> "Settings":
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                return cls(**{**DEFAULT_SETTINGS, **data})
            except (json.JSONDecodeError, TypeError):
                pass
        return cls()

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, ensure_ascii=False, indent=2)


def data_dir() -> str:
    d = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
    os.makedirs(d, exist_ok=True)
    return d


def settings_path() -> str:
    return os.path.join(data_dir(), "settings.json")
