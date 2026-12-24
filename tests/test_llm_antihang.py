"""Анти-зависание ИИ: таймауты (первый токен/тишина/потолок), «Стоп»,
повторы, сохранение частичного ответа и фолбэк на пункты НТД.

Сетевые тесты гоняют настоящий LLM-клиент против одноразового HTTP-сервера
на 127.0.0.1 — герметично, без интернета.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from types import SimpleNamespace

import pytest

from normai.llm.client import CLOSE_TAG, OPEN_TAG, LlmAborted, LlmClient, LlmError, ThinkFilter


# --------------------------------------------------------------- TCP-сервер
def _serve_once(body: bytes, stall: float = 0.5, content_length: int | None = None,
                trickle_delay: float = 0.0):
    """Одноразовый HTTP-сервер: отдаёт body (возможно, неполный/каплями) и «висит»."""
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(1)

    def run():
        try:
            conn, _ = srv.accept()
            conn.settimeout(5)
            try:
                conn.recv(65536)
            except OSError:
                pass
            head = (
                b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n"
                + f"content-length: {content_length if content_length is not None else len(body)}\r\n".encode()
                + b"connection: close\r\n\r\n"
            )
            conn.sendall(head)
            if trickle_delay:
                i = 0
                while i < len(body):
                    conn.sendall(body[i : i + 20])
                    i += 20
                    time.sleep(trickle_delay)  # «капляющий» поток
            else:
                conn.sendall(body)
            time.sleep(stall)  # «зависание» сервера, если тело неполное
            conn.close()
        except OSError:
            pass
        finally:
            srv.close()

    threading.Thread(target=run, daemon=True).start()
    return port


def _client(port: int, **kw) -> LlmClient:
    c = LlmClient(base_url=f"http://127.0.0.1:{port}/v1", model="m")
    c.first_token_sec = kw.get("first", 3.0)
    c.silence_sec = kw.get("silence", 3.0)
    c.timeout = kw.get("total", 10)
    return c


MSG = [{"role": "user", "content": "привет"}]


# --------------------------------------------------------------- ThinkFilter
def test_think_filter_strips_blocks_across_chunks():
    f = ThinkFilter()
    out = (
        f.push("до " + OPEN_TAG[:3])
        + f.push(OPEN_TAG[3:] + " думаю " + CLOSE_TAG[:4])
        + f.push(CLOSE_TAG[4:] + " после")
    )
    assert "думаю" not in out
    assert "до" in out and "после" in out
    assert OPEN_TAG not in out and CLOSE_TAG not in out
    assert f.flush() == ""


def test_think_filter_drops_unterminated_thinking():
    f = ThinkFilter()
    assert f.push("ответ " + OPEN_TAG + " обрыв") == "ответ "
    assert f.flush() == ""  # незакрытый блок мышления не показываем


# --------------------------------------------------------------- поток и таймеры
def test_stream_sse_success():
    body = (
        b'data: {"choices":[{"delta":{"content":"\xd0\x9f\xd1\x80\xd0\xb8\xd0\xb2\xd0\xb5\xd1\x82, "}}]}\n\n'
        b'data: {"choices":[{"delta":{"content":"\xd0\xbc\xd0\xb8\xd1\x80"}}]}\n\n'
        b"data: [DONE]\n\n"
    )
    port = _serve_once(body)
    assert _client(port).chat(MSG) == "Привет, мир"


def test_plain_json_response_when_stream_ignored():
    body = json.dumps(
        {"choices": [{"message": {"content": "готово"}}]}, ensure_ascii=False
    ).encode("utf-8")
    port = _serve_once(body)
    assert _client(port).chat(MSG) == "готово"


def test_first_token_timeout():
    """Сервер принял запрос и молчит → быстрый отказ вместо зависания."""
    port = _serve_once(b"", stall=5, content_length=100)
    t0 = time.monotonic()
    with pytest.raises(LlmError, match="не ответила вовремя"):
        _client(port, first=0.3, silence=0.3, total=30).chat(MSG)
    assert time.monotonic() - t0 < 5


def test_silence_timeout_keeps_partial():
    head = b'data: {"choices":[{"delta":{"content":"\xd0\x9d\xd0\xb0\xd1\x87\xd0\xb0\xd0\xbb\xd0\xbe"}}]}\n\n'
    port = _serve_once(head, stall=5, content_length=len(head) + 100)
    with pytest.raises(LlmError, match="замолчала") as exc:
        _client(port, first=3, silence=0.3, total=30).chat(MSG)
    assert exc.value.partial.startswith("Начало")


def test_total_deadline_trickling_stream():
    """Медленная капля текста не может тянуть дольше общего потолка."""
    body = b"".join(
        b'data: {"choices":[{"delta":{"content":"x"}}]}\n\n' for _ in range(50)
    )
    port = _serve_once(body, stall=1, content_length=len(body) + 100, trickle_delay=0.2)
    t0 = time.monotonic()
    with pytest.raises(LlmError, match="превышено общее время"):
        _client(port, first=3, silence=1.0, total=1.2).chat(MSG)
    assert time.monotonic() - t0 < 5


def test_cancel_aborts_quickly():
    """Кнопка «Стоп» прерывает ожидание без задержек."""
    port = _serve_once(b"", stall=5, content_length=100)
    c = _client(port, first=30, silence=30, total=60)
    threading.Timer(0.3, c.cancel).start()
    t0 = time.monotonic()
    with pytest.raises(LlmAborted):
        c.chat(MSG)
    assert time.monotonic() - t0 < 5


def test_cancel_before_call():
    port = _serve_once(b"data: [DONE]\n\n", stall=1)
    c = _client(port)
    c.cancel()
    with pytest.raises(LlmAborted):
        c.chat(MSG)  # прерывается даже до подключения
    c.reset_cancel()
    # сервер жил и не принял первого запроса — второй доходит до него
    with pytest.raises(LlmError, match="пустой ответ"):
        c.chat(MSG)  # [DONE] без текста — это уже НЕ зависание, а пустой ответ


# --------------------------------------------------------------- повторы и фолбэк
def _hits():
    return [
        SimpleNamespace(
            doc_code="СП 99.13330.2016",
            doc_title="Тепловые сети",
            path="5.2",
            heading="Прокладка",
            text="Минимальное расстояние 5 м от границы участка.",
            doc_status="active",
        ),
        SimpleNamespace(
            doc_code="СП 22.13330.2016",
            doc_title="Основания",
            path="7.1",
            heading=None,
            text="Требования к основаниям.",
            doc_status="unknown",
        ),
    ]


class _StubClient:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0
        self.cancelled = False

    def is_cancelled(self):
        return self.cancelled

    def cancel(self):
        self.cancelled = True

    def chat(self, messages):
        self.calls += 1
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def _ask(monkeypatch, stub, **kw):
    import normai.rag as rag

    monkeypatch.setattr(rag, "hybrid_search", lambda *a, **k: _hits())
    monkeypatch.setattr(rag.time, "sleep", lambda s: None)
    return rag.ask(None, "расстояние до границы", use_llm=True, client=stub, **kw)


def test_retries_then_fallback_answer(monkeypatch):
    """ИИ молчит обе попытки → фолбэк-ответ из найденных пунктов, а не тишина."""
    stub = _StubClient(
        [
            LlmError("LLM недоступен (http://x): timeout"),
            LlmError("LLM недоступен (http://x): timeout"),
        ]
    )
    result = _ask(monkeypatch, stub)
    assert stub.calls == 2
    assert result.fallback and not result.llm_used and not result.aborted
    assert result.mode == "fallback"
    assert "ИИ не успел ответить" in result.answer  # точная причина вместо общего текста
    assert "СП 99.13330.2016" in result.answer  # пункты не потеряны
    assert "timeout" in (result.error or "")


def test_short_error_retries_then_fallback(monkeypatch):
    stub = _StubClient(
        [
            LlmError("модель вернула пустой ответ: лимит токенов"),
            LlmError("модель вернула пустой ответ: лимит токенов"),
        ]
    )
    result = _ask(monkeypatch, stub)
    assert stub.calls == 2
    assert result.fallback


def test_partial_answer_is_kept(monkeypatch):
    """Ответ пришёл частично и оборвался → сохраняем и не переспрашиваем."""
    partial = "x" * 300
    stub = _StubClient([LlmError("модель замолчала", partial=partial)])
    result = _ask(monkeypatch, stub)
    assert stub.calls == 1
    assert result.llm_used and not result.fallback
    assert result.answer.startswith(partial)
    assert "Повторить" in result.answer


def test_abort_stops_without_fallback(monkeypatch):
    """«Стоп» → никакого фолбэка: пользователь сам решил прервать."""
    stub = _StubClient([LlmAborted("ИИ-ответ остановлен пользователем")])
    result = _ask(monkeypatch, stub)
    assert stub.calls == 1
    assert result.aborted and result.answer is None and not result.fallback


def test_cancelled_between_attempts(monkeypatch):
    stub = _StubClient([])
    stub.cancelled = True
    result = _ask(monkeypatch, stub)
    assert stub.calls == 0
    assert result.aborted


def test_build_fallback_answer_shapes():
    from normai.rag import build_fallback_answer

    text = build_fallback_answer(_hits(), "ИИ сейчас не отвечает.")
    assert text.startswith("**ИИ сейчас не отвечает.**")
    assert "СП 99.13330.2016" in text and "п. 5.2" in text
    assert "без пояснений ИИ" in text
    empty = build_fallback_answer([], "Причина.")
    assert "ничего не нашлось" in empty
