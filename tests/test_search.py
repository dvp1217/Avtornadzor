import sqlite3

import pytest

from normai.db import connect, insert_clauses, stats, upsert_document
from normai.ingest.markdown_doc import import_markdown_file, parse_body
from normai.rag import ask
from normai.search.hybrid import search
from tests.conftest import FIXTURES


@pytest.fixture()
def conn(tmp_path):
    c = connect(tmp_path / "test.db")
    yield c
    c.close()


def test_import_markdown(conn):
    result = import_markdown_file(conn, FIXTURES / "sample_norm.md")
    assert result["code"] == "СП 99.00000.2024"
    assert result["clauses"] >= 3
    s = stats(conn)
    assert s["documents"] == 1
    assert s["clauses"] >= 3

    doc = conn.execute("SELECT * FROM documents").fetchone()
    assert doc["status"] == "active"
    assert doc["kind"] == "sp"
    assert doc["in_force_since"] == "2024-09-01"


def test_parse_body_paths():
    text = (FIXTURES / "sample_norm.md").read_text("utf-8")
    _, body = text.split("---", 2)[0], "---".join(text.split("---")[2:]).lstrip("\n")
    clauses = parse_body(body)
    paths = [c["path"] for c in clauses]
    assert "1.1" in paths and "2.2" in paths
    c22 = next(c for c in clauses if c["path"] == "2.2")
    assert "ЛЭП" in c22["text"]
    assert "[[" not in c22["text"]  # wiki-ссылки разворачиваются
    assert "^c" not in c22["text"]  # якоря убираются
    # разделы привязаны к пунктам
    c21 = next(c for c in clauses if c["path"] == "2.1")
    assert c21["heading"].startswith("2")


def test_search_finds_clause(conn):
    import_markdown_file(conn, FIXTURES / "sample_norm.md")
    hits = search(conn, "минимальное расстояние от жилого здания до границы участка")
    assert hits
    top = hits[0]
    assert top.doc_code == "СП 99.00000.2024"
    assert "3 м" in top.text or top.path == "2.1"


def test_search_by_code(conn):
    import_markdown_file(conn, FIXTURES / "sample_norm.md")
    hits = search(conn, "СП 99.00000.2024")
    assert hits
    assert all(h.doc_code == "СП 99.00000.2024" for h in hits[:3])


def test_search_energy_query(conn):
    import_markdown_file(conn, FIXTURES / "sample_norm.md")
    hits = search(conn, "расстояние от ЛЭП до жилого здания")
    assert hits
    assert any("ЛЭП" in h.text for h in hits)


def test_ask_without_llm(conn):
    import_markdown_file(conn, FIXTURES / "sample_norm.md")
    result = ask(conn, "какое минимальное расстояние до границы участка?", use_llm=False)
    assert result.mode == "search"
    assert result.hits
    assert result.answer is None


def test_ask_empty(conn):
    result = ask(conn, "совсем несвязанный запрос про космос", use_llm=False)
    assert result.mode in ("search", "empty")


def test_upsert_replaces_clauses(conn):
    doc = {
        "code": "СП 99.00000.2024",
        "code_key": "сп 99.00000.2024",
        "title": "Тест",
        "kind": "sp",
        "status": "active",
    }
    doc_id = upsert_document(conn, doc)
    insert_clauses(conn, doc_id, doc["code"], [{"path": "1.1", "text": "старый"}])
    insert_clauses(conn, doc_id, doc["code"], [{"path": "1.1", "text": "новый"}])
    rows = conn.execute("SELECT text FROM clauses").fetchall()
    assert len(rows) == 1 and rows[0]["text"] == "новый"

    # повторный импорт: upsert чистит старые пункты, затем загружаются новые
    doc_id2 = upsert_document(conn, doc)
    assert doc_id2 == doc_id
    assert conn.execute("SELECT COUNT(*) c FROM clauses").fetchone()["c"] == 0
    insert_clauses(conn, doc_id, doc["code"], [{"path": "1.1", "text": "финал"}])
    rows = conn.execute("SELECT text FROM clauses").fetchall()
    assert len(rows) == 1 and rows[0]["text"] == "финал"
