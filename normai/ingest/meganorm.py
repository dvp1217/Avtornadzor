"""Загрузка документов с meganorm.ru (бесплатная полнотекстовая база).

Каталоги:
    СП   https://meganorm.ru/mega_doc/norm/sp_svod-pravil/sp_svod-pravil_0.html
    ГОСТ https://meganorm.ru/mega_doc/norm/gost_gosudarstvennyj-standart/gost_gosudarstvennyj-standart_0.html
    СНиП https://meganorm.ru/mega_doc/norm/snip_stroitelnye-normy-i-pravila/snip_stroitelnye-normy-i-pravila_0.html

Страница документа: /mega_doc/<раздел>/<рубрика>/0/<slug>.html
(например /mega_doc/norm/pravila/0/sp_477_1325800_2020_….html).
Раньше здесь ожидался формат /Index2/1/<id>/<id><n>.htm — по нему в
каталоге не находилось ни одной ссылки, и импорт был пустым.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..db import insert_clauses, upsert_document
from ..search.tokenizer import detect_kind, normalize_code
from . import fetch
from .html_doc import designation_from_title, soup_text, title_from_html
from .plain import split_clauses

CATALOGS = {
    "sp": "https://meganorm.ru/mega_doc/norm/sp_svod-pravil/sp_svod-pravil_0.html",
    "gost": "https://meganorm.ru/mega_doc/norm/gost_gosudarstvennyj-standart/gost_gosudarstvennyj-standart_0.html",
    "snip": "https://meganorm.ru/mega_doc/norm/snip_stroitelnye-normy-i-pravila/snip_stroitelnye-normy-i-pravila_0.html",
}

_DOC_LINK_RE = re.compile(r"^/mega_doc/.+\.html?$", re.I)


def _code_from_title(title: str) -> str:
    """Обозначение из заголовка, если designation_from_title не распознал.

    Берём первые два слова («СП 22.13330.2016 Основания…»), не падая
    на заголовке из одного слова.
    """
    words = (title or "").split()
    return " ".join(words[:2])


def _is_document_link(a) -> bool:
    """Отличить ссылку на документ от ссылок меню и каталогов."""
    href = (a.get("href") or "").strip()
    if not href or "#" in href or not _DOC_LINK_RE.match(href):
        return False
    text = a.get_text(" ", strip=True)
    # в названии документа всегда есть номер; «СП», «ПУЭ», «2026» из меню — нет
    if not re.search(r"\d", text):
        return False
    return bool(designation_from_title(text))


def list_document_urls(catalog: str = "sp", pages: int = 1) -> list[str]:
    """Собирает ссылки на страницы документов из каталога."""
    base = CATALOGS[catalog]
    urls: list[str] = []
    for page in range(pages):
        page_url = base if page == 0 else base.replace("_0.html", f"_{page}.html")
        resp = fetch.get(page_url)
        soup = BeautifulSoup(resp.text, "html.parser")
        seen: set[str] = set()
        for a in soup.find_all("a", href=True):
            if not _is_document_link(a):
                continue
            full = urljoin(page_url, a["href"].strip())
            if full not in seen:
                seen.add(full)
                urls.append(full)
    return urls


def import_document_url(conn: sqlite3.Connection, url: str) -> dict:
    """Загружает страницу документа и импортирует её пункты в БД."""
    resp = fetch.get(url)
    html = resp.text
    title = title_from_html(html)
    code = designation_from_title(title) or _code_from_title(title)
    if not code:
        raise ValueError(f"не удалось определить обозначение: {url}")

    text = soup_text(html)
    clauses = split_clauses(text)
    doc = {
        "code": code,
        "code_key": normalize_code(code),
        "title": title or code,
        "kind": detect_kind(code),
        "status": "unknown",
        "source": "meganorm",
        "source_url": url,
    }
    doc_id = upsert_document(conn, doc)
    n = insert_clauses(conn, doc_id, code, clauses)
    conn.commit()
    return {"doc_id": doc_id, "code": code, "clauses": n, "url": url}


def import_catalog(
    conn: sqlite3.Connection,
    catalog: str = "sp",
    limit: int = 20,
    pages: int = 1,
    progress=None,
) -> list[dict]:
    urls = list_document_urls(catalog, pages=pages)[:limit]
    results = []
    for i, url in enumerate(urls, 1):
        if progress:
            progress(f"[{i}/{len(urls)}] {url}")
        try:
            results.append(import_document_url(conn, url))
        except Exception as exc:  # noqa: BLE001
            results.append({"url": url, "error": str(exc)})
    return results
