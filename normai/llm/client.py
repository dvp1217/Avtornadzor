"""Клиент OpenAI-совместимого Chat Completions API.

Подходит для:
  * llama.cpp llama-server   (http://127.0.0.1:8080/v1)
  * Ollama                   (http://127.0.0.1:11434/v1)
  * LM Studio, vLLM и др.
  * любого endpoint на телефоне (на Android MVP — внешний сервер/приложение).

Никаких внешних сервисов: endpoint только локальный или свой.
"""

from __future__ import annotations

from typing import Optional

import httpx

from .. import config


class LlmError(RuntimeError):
    pass


class LlmClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: Optional[int] = None,
    ):
        settings = config.load_settings()
        self.base_url = (base_url or settings["llm_base_url"]).rstrip("/")
        self.model = model or settings["llm_model"]
        self.timeout = timeout or settings.get("llm_timeout_sec", 120)

    @property
    def enabled(self) -> bool:
        return bool(config.load_settings().get("llm_enabled"))

    @staticmethod
    def _is_loopback(url: str) -> bool:
        from urllib.parse import urlsplit

        host = (urlsplit(url).hostname or "").lower()
        return host in ("127.0.0.1", "localhost", "::1")

    def chat(
        self,
        messages: list[dict],
        temperature: float = 0.1,
        max_tokens: int = 2048,
    ) -> str:
        from .. import config

        try:
            override = int(config.load_settings().get("llm_max_tokens") or 0)
            if override > 0:
                max_tokens = override
        except (TypeError, ValueError):
            pass
        try:
            text = self._chat(messages, temperature, max_tokens)
        except LlmError:
            raise
        except Exception as exc:  # noqa: BLE001 — любая ошибка → LlmError
            raise LlmError(
                f"сбой ИИ-запроса ({self.base_url}): {type(exc).__name__}: {exc}"
            ) from exc
        text = (text or "").strip()
        if not text:
            # типично для qwen3: «мышлением» съедает лимит токенов,
            # итоговый content пуст — раньше карточка молча пропадала
            raise LlmError(
                "модель вернула пустой ответ: лимит "
                f"{max_tokens} токенов израсходован на внутренние рассуждения. "
                "Увеличьте llm_max_tokens в data/settings.json или возьмите "
                "модель без режима рассуждений (например, qwen2.5:7b)."
            )
        return text

    def _chat(
        self,
        messages: list[dict],
        temperature: float,
        max_tokens: int,
    ) -> str:
        from .. import config

        if config.load_settings().get("offline_mode") and not self._is_loopback(
            self.base_url
        ):
            raise LlmError(
                "оффлайн-режим: внешний LLM-отключён. Локальный endpoint "
                "(127.0.0.1) продолжает работать."
            )
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPError as exc:
            raise LlmError(
                f"LLM недоступен ({self.base_url}): {exc}. "
                "Запустите llama-server или отключите ИИ-ответ в настройках."
            ) from exc
        try:
            return data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise LlmError(f"неожиданный ответ LLM: {exc}") from exc

    def ping(self) -> tuple[bool, str]:
        """Проверка соединения: GET {base}/models."""
        from .. import config

        if config.load_settings().get("offline_mode") and not self._is_loopback(
            self.base_url
        ):
            return False, "оффлайн-режим: внешние endpoint недоступны"
        try:
            with httpx.Client(timeout=5) as client:
                resp = client.get(f"{self.base_url}/models")
                resp.raise_for_status()
                models = [m.get("id") for m in resp.json().get("data", [])]
            return True, f"OK, модели: {', '.join(models[:5]) or '—'}"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)
