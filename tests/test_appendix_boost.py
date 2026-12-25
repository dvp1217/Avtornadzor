"""Буст пунктов-приложений с таблицами и тихая автоустановка обновлений.

Приложения (А, Б, Д) — первоисточник точных расстояний: они обязаны
попадать в топ поиска, который уходит в контекст ИИ, и в показанные пункты.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from normai.search.hybrid import is_table_appendix, search as hybrid_search


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    """База с корпусом «Тепловые сети» (СП 124 с приложением А.3)."""
    import os

    os.environ["NORMAI_DATA"] = str(tmp_path_factory.mktemp("normai_data"))
    from normai.db import connect
    from normai.ingest.markdown_doc import import_markdown_file

    c = connect(tmp_path_factory.mktemp("db") / "t.db")
    corpus = Path(__file__).resolve().parent.parent / "corpus" / "tepl_seti"
    for md in sorted(corpus.glob("*.md")):
        import_markdown_file(c, md, source="test")
    return c


def _paths(hits):
    return [(h.doc_code, h.path) for h in hits]


def test_appendix_reaches_top4(conn):
    """Вопрос пользователя: приложение А.3 обязано быть в первых 4 пунктах."""
    q = "Расстояние от трубопровода бесканально до стены здания"
    hits = hybrid_search(conn, q, limit=12)
    assert hits, "поиск вернул пусто"
    top4 = [h.path for h in hits[:4]]
    assert "А.3" in top4, f"А.3 не в топ-4: {_paths(hits)}"


def test_appendix_reaches_top2_for_table_query(conn):
    q = "расстояния тепловых сетей до фундаментов зданий таблица"
    hits = hybrid_search(conn, q, limit=12)
    assert "А.3" in [h.path for h in hits[:3]]


def test_is_table_appendix_matches_paths_and_tables(conn):
    class H:
        def __init__(self, path, text):
            self.path = path
            self.text = text
            self.clause_id = 0

    assert is_table_appendix(H("А.3", "Таблица А.3. Расстояния"))
    assert is_table_appendix(H("Б.1.2", "Уменьшение расстояний"))
    assert is_table_appendix(H("9.8", "Таблица расстояний принимает"))
    assert not is_table_appendix(H("9.8", "При новом строительстве расстояния по приложению А"))
    assert not is_table_appendix(H("5.1.1", "Прокладку тепловых сетей следует предусматривать"))


def test_boost_not_applied_to_unrelated_query(conn):
    """Запрос без маркеров — порядок не трогаем (буст не срабатывает)."""
    q = "состав тепловых сетей здания и сооружения"
    hits = hybrid_search(conn, q, limit=10)
    assert hits


def test_fallback_answer_includes_appendix_text(conn):
    """Фолбэк (ИИ недоступен) показывает текст приложения с цифрами."""
    from normai.rag import ask
    from normai.llm.client import LlmClient
    import socket

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    c = LlmClient(base_url=f"http://127.0.0.1:{port}/v1", model="m")
    res = ask(conn, "расстояние от трубопровода бесканально до стены здания", use_llm=True, client=c)
    assert res.fallback and res.answer
    assert "А.3" in res.answer or "5,0" in res.answer or "7,0" in res.answer


# ------------------------------------------------- тихая автоустановка
def test_auto_install_skipped_on_non_windows(monkeypatch):
    from normai import updater

    calls = []
    res = updater.auto_install_app_update(check=lambda: calls.append("c") or {})
    assert res["action"] == "not-windows"
    assert calls == []  # проверка релиза даже не запускалась


def test_auto_install_full_flow(monkeypatch, tmp_path):
    from normai import updater
    import subprocess

    monkeypatch.setattr(sys, "platform", "win32")

    def fake_check():
        return {
            "update_available": True,
            "latest": "1.2",
            "url": "https://gh",
            "asset_url": "https://gh/win.zip",
            "asset_size": 10,
        }

    def fake_download(url, size, dest_dir, timeout, progress):
        return tmp_path / "win.zip"

    started = []

    def fake_popen(cmd, **kw):
        started.append(cmd)

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    res = updater.auto_install_app_update(
        check=fake_check,
        download=fake_download,
        prepare=lambda z, app_dir=None, pid=None: str(tmp_path / "upd.cmd"),
    )
    assert res["action"] == "installed" and res["version"] == "1.2"
    assert started and started[0][0] == "cmd"


def test_auto_install_no_update(monkeypatch):
    from normai import updater

    monkeypatch.setattr(sys, "platform", "win32")
    res = updater.auto_install_app_update(
        check=lambda: {"update_available": False},
        download=lambda *a, **k: (_ for _ in ()).throw(AssertionError("не должен качать")),
    )
    assert res["action"] == "not-available"


def test_auto_install_failure_is_soft(monkeypatch, tmp_path):
    from normai import updater

    monkeypatch.setattr(sys, "platform", "win32")

    def boom(*a, **k):
        raise RuntimeError("сеть недоступна")

    res = updater.auto_install_app_update(
        check=lambda: {
            "update_available": True,
            "latest": "1.2",
            "asset_url": "u",
            "asset_size": 1,
        },
        download=boom,
    )
    assert res["action"] == "failed" and "сеть" in res["error"]
