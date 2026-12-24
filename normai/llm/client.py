"""Клиент OpenAI-совместимого Chat Completions API.

Подходит для:
  * llama.cpp llama-server   (http://127.0.0.1:8080/v1)
  * Ollama                   (http://127.0.0.1:11434/v1)
  * LM Studio, vLLM и др.
  * любого endpoint на телефоне (на Android MVP — внешний сервер/приложение).

Никаких внешних сервисов: endpoint только локальный или свой.

Анти-зависание: ответ читается потоково, с тремя независимыми лимитами —
первый токен (`llm_first_token_sec`), пауза между токенами (`llm_silence_sec`)
и общий потолок (`llm_timeout_sec`). Пользователь может прервать запрос
кнопкой «Стоп» (`cancel()`). Если ответ успел прийти частично — он
сохраняется в атрибуте `partial` ошибки и не выбрасывается.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import AsyncIterator, Optional

import httpx

from .. import config


class LlmError(RuntimeError):
    """Ошибка запроса к LLM. ``partial`` — успевший прийти текст ответа."""

    def __init__(self, message: str, partial: str = "", no_retry: bool = False):
        super().__init__(message)
        self.partial = partial
        # True: повтор бессмыслен (сервер не запущен, HTTP 4xx) — не тратим
        # время пользователя на повторные попытки, показываем причину сразу.
        self.no_retry = no_retry


class LlmAborted(LlmError):
    """Запрос прерван пользователем (кнопка «Стоп»)."""


class _Silence(Exception):
    """Внутренняя: модель не прислала данные в отведённый интервал."""


# Теги «мышления» рассуждающих моделей (qwen3, deepseek-r1 и т.п.)
OPEN_TAG = "<think>"
CLOSE_TAG = "</think>"


class ThinkFilter:
    """Убирает блоки ``<think>…</think>`` из потокового текста ответа."""

    def __init__(self) -> None:
        self.buf = ""
        self.in_think = False

    def push(self, s: str) -> str:
        self.buf += s
        out = ""
        while True:
            if self.in_think:
                i = self.buf.find(CLOSE_TAG)
                if i < 0:
                    # хвост — на случай разрезанного между чанками тега
                    self.buf = self.buf[-(len(CLOSE_TAG) - 1) :]
                    return out
                self.buf = self.buf[i + len(CLOSE_TAG) :]
                self.in_think = False
                continue
            i = self.buf.find(OPEN_TAG)
            if i >= 0:
                out += self.buf[:i]
                self.buf = self.buf[i + len(OPEN_TAG) :]
                self.in_think = True
                continue
            keep = 0
            for k in range(min(len(OPEN_TAG) - 1, len(self.buf)), 0, -1):
                if OPEN_TAG.startswith(self.buf[len(self.buf) - k :]):
                    keep = k
                    break
            out += self.buf[: len(self.buf) - keep]
            self.buf = self.buf[len(self.buf) - keep :]
            return out

    def flush(self) -> str:
        """Хвост после последнего `push`. Незакрытый блок мышления отбрасывается."""
        r = "" if self.in_think else self.buf
        self.buf = ""
        return r


def _run_sync(coro):
    """`asyncio.run`, безопасный и при работающем event loop (запуск в потоке)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(asyncio.run, coro).result()


def _closest_model(want: str, ids: list[str]) -> Optional[str]:
    """Ближайшее имя модели: сравнение без пунктуации (qwen2.5-7b ≈ qwen2.5:7b)."""
    import re as _re

    def norm(s: str) -> str:
        return _re.sub(r"[^a-z0-9]+", "", s.lower())

    w = norm(want)
    if not w:
        return None
    best, best_score = None, 0
    for i in ids:
        n = norm(i)
        if n == w:
            return i
        if n.startswith(w) or w.startswith(n):
            score = min(len(n), len(w)) * 2
        else:
            common = 0
            for a, b in zip(w, n):
                if a != b:
                    break
                common += 1
            score = common
        if score > best_score:
            best, best_score = i, score
    # порог: совпадение хотя бы половины нормализованного имени
    return best if best_score >= max(4, len(w) // 2) else None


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
        self.first_token_sec = float(settings.get("llm_first_token_sec") or 45)
        self.silence_sec = float(settings.get("llm_silence_sec") or 30)
        self._cancel = threading.Event()

    # ----------------------------------------------------------------- отмена
    def cancel(self) -> None:
        """Прервать текущий/следующий запрос (кнопка «Стоп» в интерфейсе)."""
        self._cancel.set()

    def reset_cancel(self) -> None:
        self._cancel.clear()

    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    @property
    def enabled(self) -> bool:
        return bool(config.load_settings().get("llm_enabled"))

    @staticmethod
    def _is_loopback(url: str) -> bool:
        from urllib.parse import urlsplit

        host = (urlsplit(url).hostname or "").lower()
        return host in ("127.0.0.1", "localhost", "::1")

    # -------------------------------------------------------- pre-flight
    def ensure_ready(self) -> str:
        """Быстрая проверка перед генерацией ответа (до ~5 с).

        1) сервер доступен — иначе точная причина сразу («не запущен»),
           а не 45+ секунд ожидания и общее «ИИ не ответил»;
        2) endpoint корректен: если адрес без ``/v1`` — он добавляется
           автоматически (частая причина вечных HTTP 404);
        3) модель существует: если сервер отдаёт список моделей и запрошенной
           там нет — подбирается ближайшая (Ollama именует модели
           ``qwen2.5:7b``, в настройках по умолчанию — ``qwen2.5-7b-instruct``).

        Возвращает заметку об автопоправке ("" если всё совпало).
        Бросает LlmError(no_retry=True), если генерировать бессмысленно.
        """
        from urllib.parse import urlsplit

        candidates = [self.base_url]
        if not self.base_url.rstrip("/").endswith("/v1"):
            candidates.insert(0, self.base_url.rstrip("/") + "/v1")
        resp = None
        conn_err: Optional[Exception] = None
        http_err: Optional[str] = None
        for base in candidates:
            try:
                with httpx.Client(timeout=5) as cl:
                    r = cl.get(f"{base}/models")
            except Exception as exc:  # noqa: BLE001
                conn_err = exc
                continue
            conn_err = None
            if r.status_code == 200:
                resp = r
                self.base_url = base
                break
            http_err = f"HTTP {r.status_code}"
        if resp is None:
            host = urlsplit(self.base_url).netloc or self.base_url
            if conn_err is not None:
                raise LlmError(
                    f"ИИ-сервер не запущен: {host} не отвечает "
                    f"({type(conn_err).__name__}). Запустите llama-server / "
                    "Ollama / LM Studio или выключите ИИ-ответ в настройках.",
                    no_retry=True,
                )
            raise LlmError(
                f"ИИ-сервер отвечает ошибкой ({http_err or 'нет ответа'}) на "
                f"{self.base_url}/models. Проверьте endpoint в настройках.",
                no_retry=True,
            )
        # --- автопоправка имени модели по списку сервера ---
        note = ""
        try:
            ids = [str((m or {}).get("id") or "") for m in resp.json().get("data", [])]
            ids = [i for i in ids if i]
        except ValueError:
            ids = []
        if ids and self.model and self.model not in ids:
            fixed = _closest_model(self.model, ids)
            if fixed:
                note = f"модель «{self.model}» на сервере нет — использую «{fixed}»"
                self.model = fixed
            else:
                note = (
                    f"модели «{self.model}» нет на сервере; доступно: "
                    + ", ".join(ids[:5])
                )
        return note

    # ------------------------------------------------------------------ chat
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
        if self._cancel.is_set():
            raise LlmAborted("ИИ-ответ остановлен пользователем")
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        try:
            return _run_sync(self._achat(url, payload))
        except LlmError:
            raise
        except httpx.ConnectError as exc:
            raise LlmError(
                f"ИИ-сервер не запущен на {self.base_url} — подключение "
                "отклонено. Запустите llama-server / Ollama / LM Studio "
                "или выключите ИИ-ответ в настройках.",
                no_retry=True,
            ) from exc
        except httpx.ConnectTimeout as exc:
            raise LlmError(
                f"ИИ-сервер недоступен на {self.base_url} — соединение не "
                "установлено. Проверьте адрес endpoint в настройках.",
                no_retry=True,
            ) from exc
        except Exception as exc:  # noqa: BLE001
            # ConnectionError/OSError (отказ соединения) повторять бессмысленно
            no_retry = isinstance(exc, (ConnectionError, OSError))
            raise LlmError(
                f"LLM недоступен ({self.base_url}): {exc}. "
                "Запустите llama-server или отключите ИИ-ответ в настройках.",
                no_retry=no_retry,
            ) from exc

    # -------------------------------------------------- потоковое ядро + таймеры
    async def _achat(self, url: str, payload: dict) -> str:
        """Потоковый запрос: SSE-дельты с тремя лимитами времени.

        * модель молчит при старте дольше `first_token_sec` → «не ответила»;
        * пауза между чанками дольше `silence_sec` → «замолчала»;
        * общий срок свыше `timeout` → «превышено время ожидания».
        """
        total = float(self.timeout)
        deadline = time.monotonic() + total
        collected: list[str] = []
        plain: list[str] = []
        saw_data = False
        got_data = False
        think = ThinkFilter()

        def fail(message: str) -> LlmError:
            partial = "".join(collected).strip()
            return LlmError(message, partial=partial)

        # read-таймаут httpx — только страховка; точные лимиты — ниже
        timeout = httpx.Timeout(
            max(total, 10),
            connect=10,
            read=max(self.silence_sec, self.first_token_sec) + 15,
            pool=10,
        )
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", url, json=payload) as resp:
                if resp.status_code != 200:
                    body = await resp.aread()
                    raise fail(
                        f"LLM HTTP {resp.status_code}: "
                        f"{body[:200].decode('utf-8', 'ignore')}"
                    )
                it = resp.aiter_lines()
                while True:
                    remain_total = deadline - time.monotonic()
                    if remain_total <= 0:
                        raise fail(
                            f"превышено общее время ожидания ({total:.0f} с)"
                        )
                    limit = self.first_token_sec if not got_data else self.silence_sec
                    try:
                        line = await self._next_line(it, min(limit, remain_total))
                    except StopAsyncIteration:
                        break
                    except _Silence:
                        if time.monotonic() >= deadline:
                            raise fail(
                                f"превышено общее время ожидания ({total:.0f} с)"
                            )
                        if not got_data:
                            raise fail(
                                "модель не ответила вовремя (нет первого токена "
                                f"{self.first_token_sec:.0f} с)"
                            )
                        raise fail(
                            f"модель замолчала (нет данных {self.silence_sec:.0f} с)"
                        )
                    if not line:
                        continue
                    if line.startswith("data:"):
                        saw_data = True
                        got_data = True
                        data = line[5:].strip()
                        if not data:
                            continue
                        if data == "[DONE]":
                            break
                        try:
                            obj = json.loads(data)
                        except ValueError:
                            continue  # битый кадр SSE — пропускаем
                        if isinstance(obj, dict) and obj.get("error"):
                            err = obj["error"]
                            if isinstance(err, dict):
                                err = err.get("message", str(err))
                            raise fail(str(err)[:200])
                        try:
                            delta = (obj.get("choices") or [{}])[0].get("delta") or {}
                        except (IndexError, AttributeError):
                            continue
                        text = delta.get("content")
                        if text:
                            t = think.push(text)
                            if t:
                                collected.append(t)
                    else:
                        got_data = True
                        plain.append(line)

        tail = think.flush()
        if tail:
            collected.append(tail)
        text = "".join(collected).strip()
        if not text and not saw_data and plain:
            # сервер проигнорировал stream:true и вернул обычный JSON
            try:
                obj = json.loads("\n".join(plain))
                text = (obj["choices"][0]["message"]["content"] or "").strip()
            except (ValueError, KeyError, IndexError, TypeError):
                pass
        return text

    async def _next_line(self, it: AsyncIterator[str], timeout: float) -> str:
        """Следующая строка потока: таймаут → `_Silence`, «Стоп» → `LlmAborted`."""
        if self._cancel.is_set():
            raise LlmAborted("ИИ-ответ остановлен пользователем")
        nxt = asyncio.ensure_future(it.__anext__())
        try:
            end = time.monotonic() + timeout
            while True:
                if self._cancel.is_set():
                    raise LlmAborted("ИИ-ответ остановлен пользователем")
                remain = end - time.monotonic()
                if remain <= 0:
                    raise _Silence()
                done, _ = await asyncio.wait({nxt}, timeout=min(0.25, remain))
                if nxt in done:
                    return nxt.result()
        finally:
            if not nxt.done():
                nxt.cancel()
                try:
                    await nxt
                except BaseException:  # noqa: BLE001 — очистка при обрыве
                    pass

    # ------------------------------------------------------------------ ping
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
