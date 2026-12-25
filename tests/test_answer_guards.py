"""Защита от выдуманных цитат ИИ и контроль объёма контекста.

Модель с обрезанным контекстом (типовой Ollama 4k) выдумывает номера
пунктов («п. 16.41 СП 124» — таких не существует) и запреты. Здесь:
  * контекст для ИИ компактный (лимит символов, таблицам — больше места);
  * после ответа проверяется каждая ссылка «п. X.Y» и «СП …» — если её нет
    среди найденных фрагментов, результат помечается bad_citations.
"""

from __future__ import annotations

import pytest

import normai.rag as rag
from normai.rag import (
    RagResult,
    _context_block,
    ask,
    check_citations,
)
from normai.search.hybrid import SearchHit


def _hit(doc="СП 124.13330.2012", path="9.8", text="Расстояния по приложению А.", status="active"):
    return SearchHit(
        clause_id=abs(hash(path)) % (10**8),
        doc_id=1,
        doc_code=doc,
        doc_title="Тепловые сети",
        doc_status=status,
        doc_kind="sp",
        path=path,
        heading=None,
        text=text,
        score=1.0,
    )


def _ask(monkeypatch, stub, hits):
    monkeypatch.setattr(rag, "hybrid_search", lambda *a, **k: hits)
    monkeypatch.setattr(rag.time, "sleep", lambda s: None)
    return ask(None, "расстояние до здания", use_llm=True, client=stub)


class _CapturingStub:
    """Запоминает messages и возвращает готовый ответ."""

    def __init__(self, reply: str):
        self.reply = reply
        self.messages = None

    def is_cancelled(self):
        return False

    def chat(self, messages):
        self.messages = messages
        return self.reply


# ------------------------------------------------------------- контекст
def test_context_block_truncates_long_clauses():
    big = _hit(path="9.1", text="Х" * 5000)
    table = _hit(path="А.3", text="Таблица А.3. " + "Ц" * 4000)
    block = _context_block([big, table])
    assert "…(текст сокращён)" in block
    # таблице оставлено больше места, чем обычному пункту
    table_part = [p for p in block.split("\n\n") if "А.3" in p][0]
    plain_part = [p for p in block.split("\n\n") if "9.1" in p][0]
    assert len(table_part) > len(plain_part) > 500


def test_context_block_respects_total_limit():
    hits = [_hit(path=f"9.{i}", text="Т" * 900) for i in range(1, 9)]
    block = _context_block(hits, per_clause=900, per_table=1800, max_total=12000)
    assert len(block) <= 12000 + 200  # накладные расходы заголовков


def test_ask_sends_capped_context(monkeypatch):
    hits = [_hit(path="А.3", text="Таблица А.3. " + "Ц" * 4000)] + [
        _hit(path=f"9.{i}", text="Т" * 2000) for i in range(1, 9)
    ]
    stub = _CapturingStub("Ответ: 5,0 м (п. А.3)")
    res = _ask(monkeypatch, stub, hits)
    user_msg = stub.messages[1]["content"]
    assert len(user_msg) < 15000  # типовой Ollama-контекст 16k выдержит
    assert "Таблица А.3" in user_msg  # таблица попала в контекст


# ------------------------------------------------------------- цитаты
def test_check_citations_flags_invented_paths():
    hits = [_hit(path="9.8"), _hit(path="А.3"), _hit(doc="СНиП 41-02-2003", path="5.2.9")]
    bad = check_citations(
        "Согласно п. 16.41 и п 16.54 СП 124.13330.2012 бесканальную прокладку запрещено принимать.",
        hits,
    )
    assert any("16.41" in b for b in bad)
    assert any("16.54" in b for b in bad)


def test_check_citations_accepts_real_paths():
    hits = [_hit(path="9.8"), _hit(path="А.3"), _hit(doc="СНиП 41-02-2003", path="5.2.9")]
    bad = check_citations(
        "По СП 124.13330.2012, п. 9.8 и табл. А.3 — 5,0 м; СНиП 41-02-2003, п. 5.2.9.",
        hits,
    )
    assert bad == []


def test_check_citations_flags_invented_docs():
    hits = [_hit(doc="СП 124.13330.2012", path="9.8")]
    bad = check_citations("Согласно ГОСТ 99999-9999 требуется фугляр.", hits)
    assert any("99999" in b for b in bad)


def test_check_citations_latin_lookalike_paths():
    # модель может выдать латинскую «A» вместо кириллической «А»
    hits = [_hit(path="А.3")]
    bad = check_citations("см. табл. A.3", hits)
    assert bad == []


# ------------------------------------------------------------- интеграция
def test_ask_marks_bad_citations(monkeypatch):
    hits = [_hit(path="9.8"), _hit(path="А.3", text="Таблица А.3. " + "Ц" * 3000)]
    stub = _CapturingStub(
        "Согласно п. 16.41 СП 124.13330.2012 бесканальную прокладку запрещено принимать."
    )
    res = _ask(monkeypatch, stub, hits)
    assert res.llm_used
    assert res.bad_citations and any("16.41" in b for b in res.bad_citations)
    assert res.context_chars > 0


def test_ask_clean_answer_has_no_warnings(monkeypatch):
    hits = [_hit(path="9.8"), _hit(path="А.3", text="Таблица А.3: до 500 мм — 5,0 м.")]
    stub = _CapturingStub("СП 124.13330.2012, табл. А.3: 5,0 м (до 500 мм).")
    res = _ask(monkeypatch, stub, hits)
    assert res.llm_used
    assert res.bad_citations == []


def test_llm_note_on_big_context(monkeypatch):
    hits = [_hit(path=f"9.{i}", text="Т" * 1800) for i in range(1, 9)]
    stub = _CapturingStub("п. 9.1")

    class _StubWithUrl(_CapturingStub):
        base_url = "http://127.0.0.1:11434/v1"

    res = _ask(monkeypatch, _StubWithUrl("п. 9.1"), hits)
    assert res.context_chars >= 8000
    assert "OLLAMA_CONTEXT_LENGTH" in res.llm_note
