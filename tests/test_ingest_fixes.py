"""Регрессии на исправленные дефекты импорта.

* User-Agent в fetch.py был кириллицей — httpx падал с UnicodeEncodeError
  до отправки запроса, поэтому не работали проверка статусов и загрузка
  с meganorm/cntd/fcs.
* markdown_doc.parse_body пропускал пункты с жирным номером (**3.2** …),
  из-за чего ГОСТ 31937-2024 и СП 56.13330.2021 приходили пустыми.
"""

import normai.ingest.fetch as fetch
from normai.ingest.markdown_doc import parse_body
from normai.ingest.meganorm import _code_from_title, _is_document_link


class _FakeResponse:
    def raise_for_status(self):
        pass


class _FakeClient:
    captured: dict = {}

    def __init__(self, headers=None, **kwargs):
        _FakeClient.captured = dict(headers or {})

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url):
        return _FakeResponse()


def test_user_agent_is_ascii():
    # httpx кодирует заголовки в ASCII; кириллица здесь — это
    # UnicodeEncodeError на каждом запросе.
    fetch.USER_AGENT.encode("ascii")


def test_fetch_sends_ascii_user_agent(monkeypatch):
    monkeypatch.setattr(fetch, "allowed", lambda url: True)
    monkeypatch.setattr(fetch.httpx, "Client", _FakeClient)
    fetch.get("https://example.org/x")
    assert _FakeClient.captured["User-Agent"] == fetch.USER_AGENT
    _FakeClient.captured["User-Agent"].encode("ascii")


def test_markdown_bold_clause_and_heading():
    body = """## 3 Термины и определения

**3.2** **безопасность эксплуатации здания:** Комплексное свойство объекта.

**7.3 Проверка устойчивости стенок**

7.4 Обычный пункт после жирного заголовка.
"""
    clauses = parse_body(body)
    paths = [c["path"] for c in clauses]
    assert "3.2" in paths
    assert "7.4" in paths
    assert "7.3" not in paths  # это заголовок, а не пункт
    c = next(c for c in clauses if c["path"] == "3.2")
    assert "безопасность эксплуатации здания" in c["text"]
    assert "**" not in c["text"]
    c74 = next(c for c in clauses if c["path"] == "7.4")
    assert c74["heading"] == "7.3 Проверка устойчивости стенок"


def test_markdown_bold_single_number_is_not_clause():
    # «**1** ИСПОЛНИТЕЛЬ …» и «**1**, 2 - супеси» — не пункты.
    body = "**1** ИСПОЛНИТЕЛЬ - Организация\n\n**1**, 2 - супеси; 3 - суглинки.\n"
    assert parse_body(body) == []


def test_meganorm_code_from_title():
    assert _code_from_title("СП 22.13330.2016 Основания зданий") == "СП 22.13330.2016"
    assert _code_from_title("Однослово") == "Однослово"
    assert _code_from_title("") == ""


def test_meganorm_document_link_filter():
    from bs4 import BeautifulSoup

    html = """
    <a href="/mega_doc/norm/pravila/0/sp_477_1325800_2020_x.html">
      "СП 477.1325800.2020. Свод правил. Здания и комплексы высотные"</a>
    <a href="/mega_doc/norm/norm.html">2026</a>
    <a href="/mega_doc/PUE/pue/0/spravochnaya.html">ПУЭ</a>
    <a href="/mega_doc/norm/sp_svod-pravil/sp_svod-pravil_1.html">2</a>
    """
    links = BeautifulSoup(html, "html.parser").find_all("a", href=True)
    assert [a["href"] for a in links if _is_document_link(a)] == [
        "/mega_doc/norm/pravila/0/sp_477_1325800_2020_x.html"
    ]


def test_fcs_real_response_shape(monkeypatch):
    """Реальный API отдаёт number/name/state и asset.data.links."""
    from normai.ingest import fcs

    data = {
        "data": [
            {
                "id": "82643b4c-17ae-463c-ace6-5d6c4ffb5eb5",
                "number": "СП 22.13330.2016",
                "name": "Основания зданий и сооружений",
                "state": {"name": "active", "title": "Действует"},
                "asset": {
                    "data": {
                        "links": {
                            "open": "https://api.faufcc.ru/api/assets/cbd422f6",
                            "download": "https://api.faufcc.ru/api/assets/cbd422f6/download",
                        }
                    }
                },
            },
            {
                "id": "bbbb",
                "number": "СП 122.13330.2012",
                "name": "Тоннели железнодорожные",
                "state": {"name": "cancelled", "title": "Отменен"},
                "asset": {"data": {"links": {"open": "https://api.faufcc.ru/api/assets/x"}}},
            },
        ],
        "meta": {"pagination": {"total": 2, "currentPage": 1}},
    }

    class _Resp:
        def json(self):
            return data

        def raise_for_status(self):
            pass

    monkeypatch.setattr(fetch, "allowed", lambda url: True)
    monkeypatch.setattr(fetch.httpx, "Client", lambda **kw: _ClientReturning(_Resp()))
    result = fcs.search("22.13330")
    assert [i["code"] for i in result["items"]] == ["СП 22.13330.2016", "СП 122.13330.2012"]
    assert result["items"][0]["status"] == "active"
    assert result["items"][0]["pdf_url"] == "https://api.faufcc.ru/api/assets/cbd422f6"
    assert result["items"][1]["status"] == "cancelled"


class _ClientReturning:
    def __init__(self, resp):
        self._resp = resp

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url):
        return self._resp


def test_meganorm_list_and_import(monkeypatch, tmp_path):
    """Каталог с реальными ссылками /mega_doc/... и страница документа."""
    from normai.db import connect
    from normai.ingest import meganorm

    catalog = """
    <html><body>
      <a href="/mega_doc/norm/pravila/0/sp_477_1325800_2020_x.html">
        "СП 477.1325800.2020. Свод правил. Здания и комплексы высотные"</a>
      <a href="/mega_doc/norm/norm.html">2026</a>
      <a href="/mega_doc/norm/sp_svod-pravil/sp_svod-pravil_1.html">2</a>
    </body></html>
    """
    page = """
    <html><head><title>"СП 477.1325800.2020. Свод правил. Здания и комплексы высотные"</title></head>
    <body><div id="content">
      <h1>1 Область применения</h1>
      <p>1.1 Настоящий свод правил устанавливает требования.</p>
      <p>1.2 Требования распространяются на здания.</p>
    </div></body></html>
    """

    class _Resp:
        def __init__(self, text):
            self.text = text

        def raise_for_status(self):
            pass

    def fake_get(url, **kwargs):
        return _Resp(page if "sp_477" in url else catalog)

    monkeypatch.setattr(fetch, "get", fake_get)
    urls = meganorm.list_document_urls("sp")
    assert urls == [
        "https://meganorm.ru/mega_doc/norm/pravila/0/sp_477_1325800_2020_x.html"
    ]
    conn = connect(tmp_path / "t.db")
    result = meganorm.import_document_url(conn, urls[0])
    assert result["code"] == "СП 477.1325800.2020"
    assert result["clauses"] == 2


def test_pack_import_fill(monkeypatch, tmp_path):
    """--fill дозагружает только документы без текста."""
    import normai.cli as cli
    import normai.config as config
    import normai.db as dbmod
    import normai.ingest.cntd as cntd
    import normai.ingest.meganorm as meganorm

    db_path = tmp_path / "normai.db"
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(dbmod, "DB_PATH", db_path)

    # Локальный корпус (corpus/tepl_seti) даёт текст СП 124 и СНиП 2.04.07-86*.
    assert cli.main(["pack-import", "tepl_seti"]) == 0

    calls: list[str] = []

    def fake_import(conn, url):
        calls.append(url)
        return {"code": "X", "clauses": 3}

    monkeypatch.setattr(meganorm, "import_document_url", fake_import)
    monkeypatch.setattr(cntd, "import_document_url", fake_import)

    rc = cli.main(["pack-import", "tepl_seti", "--fill"])
    assert rc == 0
    # 8 документов пакета, у двух текст уже есть в корпусе
    assert len(calls) == 6
    assert sum("meganorm.ru" in u for u in calls) == 2
    assert sum("docs.cntd.ru" in u for u in calls) == 4


def test_plain_split_clauses_trailing_dot():
    """Номер вида «5.1.» с точкой на конце — это тоже начало пункта."""
    from normai.ingest.plain import split_clauses

    text = (
        "5.1. Общие положения\n"
        "5.1.1. Первое требование.\n"
        "5.1.2. Второе требование.\n"
    )
    clauses = split_clauses(text)
    assert [c["path"] for c in clauses] == ["5.1.1", "5.1.2"]
    assert clauses[0]["heading"] == "5.1 Общие положения"
    assert clauses[0]["text"].startswith("Первое")

    text2 = (
        "5.1. Высота ограждения котлована должна быть не менее 1,1 м.\n"
        "5.2. Расстояние от бровки следует принимать не менее 1,0 м.\n"
    )
    clauses2 = split_clauses(text2)
    assert [c["path"] for c in clauses2] == ["5.1", "5.2"]
    assert clauses2[0]["text"].startswith("Высота ограждения")


def test_markdown_trailing_dot_clauses():
    """Номер вида «1.1.» с точкой — тоже начало пункта (как в ГОСТ)."""
    from normai.ingest.markdown_doc import parse_body

    body = (
        "## 1. Общие положения\n\n"
        "1.1. Первое требование.\n\n"
        "1.2. Второе требование.\n\n"
        "**1.3.** Третье требование.\n"
    )
    clauses = parse_body(body)
    assert [c["path"] for c in clauses] == ["1.1", "1.2", "1.3"]
    assert clauses[0]["heading"] == "1 Общие положения"
    assert clauses[0]["text"].startswith("Первое")
    assert clauses[2]["text"].startswith("Третье")


def test_energo_pack_registry():
    """Пакет «Энергетика» — проверенные обозначения, статусы и ссылки."""
    from normai.packs import PACKS

    energo = PACKS["energo"]
    codes = [d["code"] for d in energo["docs"]]
    assert "СП 76.13330.2016" in codes
    assert "СП 90.13330.2012" in codes
    assert "ГОСТ 12.1.030-81" in codes
    assert "РД 34.21.122-87" in codes
    # СП 368 — «Здания жилые. Капитальный ремонт», к энергетике не относится
    assert "СП 368.1325800.2017" not in codes
    assert len(codes) == len(set(codes))
    sp256 = next(d for d in energo["docs"] if d["code"] == "СП 256.1325800.2016")
    assert "жилых и общественных зданий" in sp256["title"]
    for pack in PACKS.values():
        for d in pack["docs"]:
            assert d.get("status") in ("active", "cancelled", "unknown")
            url = d.get("url") or ""
            assert url == "" or url.startswith(("https://", "http://")), url


def test_energo_corpus_gost_12_1_030(tmp_path):
    """Корпус energo: ГОСТ 12.1.030-81 разбирается на пункты."""
    from pathlib import Path

    from normai.db import connect
    from normai.ingest.markdown_doc import import_markdown_file

    md = Path(__file__).resolve().parent.parent / "corpus" / "energo" / "gost_12_1_030_81.md"
    conn = connect(tmp_path / "t.db")
    res = import_markdown_file(conn, md, source="pack:energo")
    assert res["code"] == "ГОСТ 12.1.030-81"
    assert res["clauses"] >= 25
