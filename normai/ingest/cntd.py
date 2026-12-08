"""Импорт страниц docs.cntd.ru («Кодекс» — электронный фонд НТД).

Использование:
    python -m normai.cli import-cntd https://docs.cntd.ru/document/1200088314
"""

from __future__ import annotations

import re
import sqlite3

from ..db import insert_clauses, upsert_document
from ..search.tokenizer import detect_kind, normalize_code
from . import fetch
from .html_doc import designation_from_title, soup_text, title_from_html
from .plain import split_clauses


def import_document_url(conn: sqlite3.Connection, url: str) -> dict:
    resp = fetch.get(url)
    html = resp.text
    title = title_from_html(html)
    code = designation_from_title(title)
    if not code:
        m = re.search(r"([А-ЯЁ][а-яё]+\s+[\d./]+[-–]\d{2,4})", title)
        code = m.group(1) if m else title[:40]
    text = soup_text(html)
    clauses = split_clauses(text)
    doc = {
        "code": code,
        "code_key": normalize_code(code),
        "title": title or code,
        "kind": detect_kind(code),
        "status": "unknown",
        "source": "cntd",
        "source_url": url,
    }
    doc_id = upsert_document(conn, doc)
    n = insert_clauses(conn, doc_id, code, clauses)
    conn.commit()
    return {"doc_id": doc_id, "code": code, "clauses": n, "url": url}
