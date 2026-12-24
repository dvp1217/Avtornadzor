import json

import pytest

from normai.status import _status_from_label, check_protect_gost
from tests.conftest import FIXTURES


class _FakeResp:
    def __init__(self, text=None, json_data=None):
        self.text = text
        self._json = json_data

    def json(self):
        return self._json


def test_status_from_label():
    assert _status_from_label("Действует") == "active"
    assert _status_from_label("действует только в рф") == "active"
    assert _status_from_label("Срок действия истек") == "cancelled"
    assert _status_from_label("Отменен") == "cancelled"
    assert _status_from_label("") == "unknown"
    assert _status_from_label("что-то иное") == "unknown"


def test_protect_gost_parsing(monkeypatch):
    html = (FIXTURES / "protect_search.html").read_text("utf-8")

    def fake_get(url, **kwargs):
        return _FakeResp(text=html)

    monkeypatch.setattr("normai.ingest.fetch.get", fake_get)
    results = check_protect_gost("СП 22.13330.2016")
    assert results
    active = [r for r in results if r["code"] == "СП 22.13330.2016"]
    assert active and active[0]["status"] == "active"
    assert "protect.gost.ru" in active[0]["url"]
    expired = [r for r in results if r["code"] == "СП 22.13330.2011"]
    assert expired and expired[0]["status"] == "cancelled"


def test_fcs_search(monkeypatch):
    data = json.loads((FIXTURES / "faufcc_entries.json").read_text("utf-8"))

    def fake_get(url, **kwargs):
        return _FakeResp(json_data=data)

    monkeypatch.setattr("normai.ingest.fetch.get", fake_get)
    from normai.ingest.fcs import search

    result = search("22.13330")
    assert result["items"]
    item = result["items"][0]
    assert item["code"] == "СП 22.13330.2016"
    assert item["pdf_url"].startswith("https://api.faufcc.ru/")


def test_check_status_offline_graceful(monkeypatch):
    """При недоступной сети check_status не падает, а возвращает ошибку."""
    from normai.status import check_status

    def boom(*a, **k):
        raise RuntimeError("offline")

    import normai.status as st

    monkeypatch.setattr(st, "check_protect_gost", boom)
    monkeypatch.setattr(st, "check_fcs", boom)
    result = check_status("СП 22.13330.2016")
    assert result["results"] == []
    assert result["error"]
