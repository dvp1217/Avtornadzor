"""Тесты: синонимы (тепловые сети), пакеты, оффлайн-режим, автообновление."""

import json

import pytest

from normai.search.expand import expand_query
from tests.conftest import FIXTURES


# ---------------------------------------------------------------- синонимы
def test_expand_heating_synonyms():
    q = expand_query("расстояние от теплосети до здания")
    assert "тепловая" in q or "теплоснабжение" in q
    assert "расстояние от теплосети до здания" in q  # исходный запрос сохранён


def test_expand_noop_for_unrelated():
    q = "какая погода в казани завтра"
    assert expand_query(q) == q


def test_expand_backpressure():
    q = expand_query("обратный трубопровод")
    assert "обратка" in q or "обратного" in q


# ------------------------------------------------------------------ пакеты
def test_packs_registry():
    from normai.packs import get_pack, list_packs, pack_codes

    names = [p["name"] for p in list_packs()]
    assert "tepl_seti" in names and "energo" in names
    pack = get_pack("tepl_seti")
    assert any(d["code"] == "СП 124.13330.2012" for d in pack["docs"])
    assert "СП 124.13330.2012" in pack_codes("tepl_seti")
    assert pack_codes("nope") == []


def test_register_pack_docs_keeps_imported(tmp_path):
    from normai.db import connect, insert_clauses, upsert_document
    from normai.packs import register_pack_docs

    conn = connect(tmp_path / "t.db")
    # уже импортированный документ с пунктами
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
    insert_clauses(conn, doc_id, "СП 124.13330.2012", [{"path": "9.8", "text": "расстояния по приложению А"}])

    reg = register_pack_docs(conn, "tepl_seti")
    assert reg["added"] == reg["total"] - 1  # один уже был
    # пункты импортированного документа не тронуты
    n = conn.execute("SELECT COUNT(*) c FROM clauses").fetchone()["c"]
    assert n == 1
    conn.close()


# ------------------------------------------------------------- оффлайн
def test_offline_blocks_fetch(monkeypatch):
    from normai import config
    from normai.ingest import fetch

    settings = config.load_settings()
    settings["offline_mode"] = True
    config.save_settings(settings)
    try:
        with pytest.raises(fetch.FetchError, match="оффлайн"):
            fetch.get("https://meganorm.ru/")
    finally:
        settings["offline_mode"] = False
        config.save_settings(settings)


def test_offline_blocks_status_check():
    from normai import config
    from normai.status import check_status

    settings = config.load_settings()
    settings["offline_mode"] = True
    config.save_settings(settings)
    try:
        result = check_status("СП 124.13330.2012")
        assert result["results"] == []
        assert "оффлайн" in (result["error"] or "")
    finally:
        settings["offline_mode"] = False
        config.save_settings(settings)


def test_offline_blocks_external_llm_but_allows_loopback():
    from normai import config
    from normai.llm.client import LlmClient, LlmError

    settings = config.load_settings()
    settings["offline_mode"] = True
    config.save_settings(settings)
    try:
        ext = LlmClient(base_url="http://192.168.1.5:8080/v1", model="m")
        with pytest.raises(LlmError, match="оффлайн"):
            ext.chat([{"role": "user", "content": "привет"}])
        local = LlmClient(base_url="http://127.0.0.1:8080/v1", model="m")
        assert local._is_loopback(local.base_url)
        ok, msg = ext.ping()
        assert not ok and "оффлайн" in msg
    finally:
        settings["offline_mode"] = False
        config.save_settings(settings)


# -------------------------------------------------------- автообновление
def test_version_tuple_compare():
    from normai.updater import _version_tuple

    assert _version_tuple("v0.2.0") > _version_tuple("0.1.0")
    assert _version_tuple("1.0.0") > _version_tuple("0.9.9")
    assert _version_tuple("0.1.0") == _version_tuple("0.1.0")
    assert _version_tuple("") == (0,)


def test_check_app_version_offline():
    from normai import config
    from normai.updater import check_app_version

    settings = config.load_settings()
    settings["offline_mode"] = True
    config.save_settings(settings)
    try:
        v = check_app_version()
        assert v["update_available"] is False
        assert "оффлайн" in v["error"]
    finally:
        settings["offline_mode"] = False
        config.save_settings(settings)


def test_check_app_version_parses_release(monkeypatch):
    """check_app_version корректно разбирает ответ GitHub API."""
    import httpx

    from normai import updater

    payload = {
        "tag_name": "v9.9.9",
        "html_url": "https://github.com/x/y/releases/tag/v9.9.9",
        "name": "v9.9.9",
    }

    class FakeResp:
        status_code = 200
        headers = {}

        def json(self):
            return payload

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, **k):
            return FakeResp()

    monkeypatch.setattr(updater.httpx, "Client", FakeClient)
    v = updater.check_app_version(repo="x/y")
    assert v["latest"] == "9.9.9"
    assert v["update_available"] is True
    assert v["url"].endswith("v9.9.9")


def test_docs_needing_status(tmp_path):
    import time

    from normai.db import connect, upsert_document
    from normai.updater import docs_needing_status_check

    conn = connect(tmp_path / "t.db")
    upsert_document(conn, {"code": "СП 1.11111.2020", "title": "А", "status": "unknown"})
    upsert_document(
        conn,
        {
            "code": "СП 2.22222.2020",
            "title": "Б",
            "status": "active",
            "status_checked": "2020-01-01",
        },
    )
    docs = docs_needing_status_check(conn, max_docs=10)
    codes = [d["code"] for d in docs]
    assert "СП 1.11111.2020" in codes  # без статуса
    assert "СП 2.22222.2020" in codes  # давняя проверка
    conn.close()


def test_chat_empty_answer_raises(monkeypatch, tmp_path):
    """Пустой ответ модели (qwen3 съел лимит на «мышление») → LlmError, не тишина."""
    import pytest

    monkeypatch.setenv("NORMAI_DATA", str(tmp_path))
    import importlib

    import normai.config as cfg

    importlib.reload(cfg)
    from normai.llm.client import LlmClient, LlmError

    client = LlmClient(base_url="http://127.0.0.1:9/v1", model="m")
    monkeypatch.setattr(client, "_chat", lambda *a, **k: "")
    with pytest.raises(LlmError, match="пустой ответ"):
        client.chat([{"role": "user", "content": "x"}])

    monkeypatch.setattr(client, "_chat", lambda *a, **k: "  ответ  ")
    assert client.chat([{"role": "user", "content": "x"}]) == "ответ"
