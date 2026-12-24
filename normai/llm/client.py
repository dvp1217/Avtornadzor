"""
normai.llm.client
=================

OpenAI-совместимый клиент к локальному LLM (llama.cpp / Ollama / LM Studio).

Главное отличие от «наивного» вызова: клиент НЕ выбрасывает голое
«ИИ не ответил». Он различает причины сбоя и возвращает типизированные
ошибки, по которым UI может показать внятное сообщение и откатиться
на поиск по пунктам (RAG-резерв).

Типы ошибок:
    LLMNotConfigured   — endpoint не задан или ИИ-ответ выключен
    LLMConnectionError — сервер недоступен (не запущен / не тот адрес)
    LLMTimeout         — превышено время ожидания ответа
    LLMHTTPError       — сервер вернул HTTP-ошибку (4xx/5xx)
    LLMEmptyResponse   — сервер ответил, но тело пустое/некорректное
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import List, Optional

import requests


# --------------------------------------------------------------------------
# Исключения
# --------------------------------------------------------------------------
class LLMError(Exception):
    """Базовый класс ошибок LLM-клиента."""

    # Короткое, понятное пользователю описание причины.
    user_message: str = "Ошибка обращения к ИИ."


class LLMNotConfigured(LLMError):
    user_message = (
        "ИИ-ответ выключен или не задан endpoint. "
        "Включите «ИИ-ответ» в настройках и укажите адрес локального LLM "
        "(например, http://127.0.0.1:8080/v1)."
    )


class LLMConnectionError(LLMError):
    user_message = (
        "Локальный LLM недоступен: сервер не запущен или указан неверный адрес. "
        "Запустите llama-server / Ollama и проверьте endpoint в настройках."
    )


class LLMTimeout(LLMError):
    user_message = (
        "Локальный LLM не ответил вовремя (превышен таймаут). "
        "Попробуйте более лёгкую модель или увеличьте таймаут в настройках."
    )


class LLMHTTPError(LLMError):
    def __init__(self, status_code: int, detail: str = ""):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"HTTP {status_code}: {detail}")

    @property
    def user_message(self) -> str:  # type: ignore[override]
        return (
            f"Сервер ИИ вернул ошибку {self.status_code}. "
            "Проверьте, что модель загружена и endpoint указан верно."
        )


class LLMEmptyResponse(LLMError):
    user_message = (
        "Сервер ИИ вернул пустой ответ. Возможно, модель ещё не готова — "
        "подождите загрузки и повторите запрос."
    )


# --------------------------------------------------------------------------
# Результат
# --------------------------------------------------------------------------
@dataclass
class LLMReply:
    text: str
    model: str
    elapsed: float


# --------------------------------------------------------------------------
# Клиент
# --------------------------------------------------------------------------
class LLMClient:
    """Минимальный OpenAI-совместимый клиент (chat/completions)."""

    def __init__(
        self,
        endpoint: str,
        model: str,
        api_key: str = "not-needed",
        timeout: float = 60.0,
        max_retries: int = 2,
        retry_backoff: float = 0.5,
    ):
        self.endpoint = (endpoint or "").rstrip("/")
        self.model = model or ""
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff

    # -- валидация -------------------------------------------------------
    def is_configured(self) -> bool:
        return bool(self.endpoint) and bool(self.model)

    def _chat_url(self) -> str:
        # Принимаем как голый host, так и уже полный путь /v1
        if self.endpoint.endswith("/chat/completions"):
            return self.endpoint
        if self.endpoint.endswith("/v1"):
            return self.endpoint + "/chat/completions"
        return self.endpoint.rstrip("/") + "/v1/chat/completions"

    # -- основной вызов --------------------------------------------------
    def chat(
        self,
        messages: List[dict],
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> LLMReply:
        if not self.is_configured():
            raise LLMNotConfigured()

        url = self._chat_url()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }

        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                start = time.monotonic()
                resp = requests.post(
                    url, headers=headers, json=payload, timeout=self.timeout
                )
                elapsed = time.monotonic() - start
                return self._parse(resp, elapsed)
            except requests.exceptions.ConnectionError as e:
                last_err = LLMConnectionError()
                last_err.__cause__ = e
            except requests.exceptions.Timeout as e:
                last_err = LLMTimeout()
                last_err.__cause__ = e
            except requests.exceptions.RequestException as e:
                last_err = LLMConnectionError()
                last_err.__cause__ = e

            # короткая пауза перед повтором (кроме последней попытки)
            if attempt < self.max_retries:
                time.sleep(self.retry_backoff * (attempt + 1))

        # все попытки исчерпаны — пробрасываем последнюю типизированную ошибку
        assert last_err is not None
        raise last_err

    # -- разбор ответа ---------------------------------------------------
    @staticmethod
    def _parse(resp: "requests.Response", elapsed: float) -> LLMReply:
        if resp.status_code >= 400:
            raise LLMHTTPError(resp.status_code, resp.text[:300])
        try:
            data = resp.json()
        except ValueError as e:
            raise LLMEmptyResponse() from e

        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise LLMEmptyResponse() from e

        content = (content or "").strip()
        if not content:
            raise LLMEmptyResponse()

        model = data.get("model", "")
        return LLMReply(text=content, model=model, elapsed=elapsed)
