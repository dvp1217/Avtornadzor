"""Предполётная проверка LLM (`LlmClient.ensure_ready`) и отказ от
бессмысленных повторов: «ИИ не ответил» больше не появляется без точной
причины, а частые причины чинятся автоматически.

* сервер не запущен → точное сообщение сразу (без таймаутов и ретраев);
* endpoint без ``/v1`` → исправляется автоматически;
* имя модели не совпадает с серверным (Ollama: ``qwen2.5:7b``) →
  подбирается ближайшая;
* ``rag.ask`` при мёртвом endpoint → фолбэк с найденными пунктами и
  понятной причиной, быстро.
"""

from __future__ import annotations

import socket
import threading
import time

import pytest

from normai.llm.client import LlmClient, LlmError, _closest_model
from normai.rag import ask, short_reason


# --------------------------------------------------------------- TCP-сервер
def _serve_models(port_model_pairs, model_ids: list[str] | None = None):
    """Одноразовый HTTP-сервер: GET /models (и /v1/models) → список моделей."""
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(2)

    def run():
        try:
            for _ in range(4):  # несколько соединений за тест
                conn, _ = srv.accept()
                conn.settimeout(5)
                try:
                    conn.recv(65536)
                except OSError:
                    pass
                body = b'{"data": [' + b",".join(
                    b'{"id": "' + m.encode() + b'"}' for m in model_ids
                ) + b"]}"
                head = (
                    b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n"
                    + f"content-length: {len(body)}\r\n".encode()
                    + b"connection: close\r\n\r\n"
                )
                conn.sendall(head + body)
                conn.close()
        except OSError:
            pass
        finally:
            srv.close()

    threading.Thread(target=run, daemon=True).start()
    return port


def _dead_port() -> int:
    """Порт, на котором гарантированно никто не слушает."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# --------------------------------------------------------------- ensure_ready
def test_ensure_ready_server_down_is_fast_and_precise():
    port = _dead_port()
    c = LlmClient(base_url=f"http://127.0.0.1:{port}/v1", model="m")
    t0 = time.monotonic()
    with pytest.raises(LlmError) as exc:
        c.ensure_ready()
    elapsed = time.monotonic() - t0
    assert "не запущен" in str(exc.value)
    assert exc.value.no_retry is True
    assert elapsed < 10  # без ожидания генерации — сразу понятная причина


def test_ensure_ready_appends_missing_v1():
    ids = ["qwen2.5:7b"]
    port = _serve_models(None, model_ids=ids)
    # endpoint без /v1 — типичная опечатка, из-за которой всё падало в 404
    c = LlmClient(base_url=f"http://127.0.0.1:{port}", model="qwen2.5:7b")
    note = c.ensure_ready()
    assert c.base_url.endswith("/v1")
    assert note == ""


def test_ensure_ready_autocorrects_model_name():
    ids = ["qwen2.5:7b"]
    port = _serve_models(None, model_ids=ids)
    # имя из настроек по умолчанию не совпадает с олламовским
    c = LlmClient(base_url=f"http://127.0.0.1:{port}/v1", model="qwen2.5-7b-instruct")
    note = c.ensure_ready()
    assert c.model == "qwen2.5:7b"
    assert "использую" in note


def test_closest_model_matches_without_punctuation():
    ids = ["qwen2.5:7b", "llama3.1:8b"]
    assert _closest_model("qwen2.5-7b", ids) == "qwen2.5:7b"
    assert _closest_model("QWEN 2.5 7B", ids) == "qwen2.5:7b"
    assert _closest_model("совершенно другое", ids) is None


# --------------------------------------------------------------- rag.ask
def _db(tmp_path):
    from normai.db import connect, insert_clauses, upsert_document

    conn = connect(tmp_path / "t.db")
    doc_id = upsert_document(
        conn,
        {
            "code": "СП 124.13330.2012",
            "code_key": "сп 124.13330 2012",
            "title": "ТЕПЛОВЫЕ СЕТИ",
            "kind": "sp",
            "status": "active",
        },
    )
    insert_clauses(
        conn,
        doc_id,
        "СП 124.13330.2012",
        [
            {
                "path": "9.6",
                "text": "Уклон трубопроводов тепловой сети следует принимать не менее 0,002.",
            },
            {
                "path": "9.8",
                "text": "Расстояния от тепловых сетей до зданий и сооружений принимают по приложению А.",
            },
        ],
    )
    return conn


def test_ask_dead_endpoint_falls_back_fast(tmp_path):
    """Мёртвый endpoint: фолбэк с пунктами и точной причиной, быстро."""
    conn = _db(tmp_path)
    port = _dead_port()
    c = LlmClient(base_url=f"http://127.0.0.1:{port}/v1", model="m")
    t0 = time.monotonic()
    res = ask(conn, "уклон тепловой сети", use_llm=True, client=c)
    elapsed = time.monotonic() - t0
    assert res.fallback is True
    assert res.error and "не запущен" in res.error
    assert res.answer and "9.6" in res.answer  # найденный пункт на экране
    assert elapsed < 10  # без 45+120 с ожидания
    conn.close()


def test_short_reason_mapping():
    assert "не запущен" in short_reason("ИИ-сервер не запущен: 127.0.0.1:8080 не отвечает")
    assert "таймаут" in short_reason("модель не ответила вовремя (нет первого токена 45 с)")
    assert "пустой ответ" in short_reason("модель вернула пустой ответ: ...")
    assert "ошибку" in short_reason("LLM HTTP 404: not found")
    assert short_reason("неизвестный сбой") == "ИИ сейчас не отвечает."
