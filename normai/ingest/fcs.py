"""Реестр сводов правил ФАУ «ФЦС» — официальный бесплатный JSON API.

Эндпоинт (публичный, без ключа):
    https://api.faufcc.ru/api/registries/entries
        ?page=1
        &filters={"registry":"<uuid реестра>","search":"<номер СП>"}
        &include=asset

Реестр сводов правил: c5020d9a-a239-4806-a793-ac66cb36c71a
Страница реестра: https://faufcc.ru/deiatelnost/normirovanie-i-standartizatsiia/reestr-svodov-pravil
"""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Optional
from urllib.parse import urlencode

from ..db import upsert_document
from ..search.tokenizer import detect_kind, normalize_code
from . import fetch

HOST = "https://api.faufcc.ru"
REGISTRY_ID = "c5020d9a-a239-4806-a793-ac66cb36c71a"
ENTRIES = "/api/registries/entries"


def search_url(query: str, page: int = 1) -> str:
    filters = {"registry": REGISTRY_ID}
    if query:
        filters["search"] = query.removeprefix("СП ").removeprefix("сп ")
    return (
        f"{HOST}{ENTRIES}?"
        + urlencode(
            {
                "page": page,
                "filters": json.dumps(filters, ensure_ascii=False),
                "include": "asset",
            }
        )
    )


def search(query: str, page: int = 1, timeout: float = 15.0) -> dict:
    """Возвращает {items: [{id, code, title, pdf_url, ...}], total}."""
    resp = fetch.get(search_url(query, page), timeout=timeout, pause=0.5)
    try:
        data = resp.json()
    except ValueError as exc:
        raise fetch.FetchError(f"ФЦС не вернул JSON: {exc}") from exc
    rows = data.get("data") or []
    meta = (data.get("meta") or {}).get("pagination") or {}
    items = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        attrs = row.get("attributes") or row
        code, title = _extract(attrs)
        pdf = _pdf_url(row)
        items.append(
            {
                "id": row.get("id"),
                "code": code,
                "title": title,
                "pdf_url": pdf,
                "raw": attrs,
            }
        )
    return {"items": items, "total": meta.get("total"), "page": meta.get("currentPage")}


def _extract(attrs: dict) -> tuple[str, str]:
    code = title = ""
    # ищем привычные поля: обозначение/наименование
    for key, value in attrs.items():
        if not isinstance(value, str):
            continue
        kl = key.lower()
        if not code and any(w in kl for w in ("designation", "code", "number", "обознач")):
            code = value.strip()
        if not title and any(w in kl for w in ("name", "title", "наимен")):
            title = value.strip()
    # глубокий проход по вложенным структурам полей
    if not code or not title:
        for key, value in attrs.items():
            if isinstance(value, dict):
                c2, t2 = _deep_find(value)
                code = code or c2
                title = title or t2
    return code, title


def _deep_find(obj: dict) -> tuple[str, str]:
    code = title = ""
    for key, value in obj.items():
        kl = str(key).lower()
        if isinstance(value, str):
            if not code and any(w in kl for w in ("designation", "code", "обознач")):
                code = value
            if not title and any(w in kl for w in ("name", "title", "наимен")):
                title = value
        elif isinstance(value, dict):
            c2, t2 = _deep_find(value)
            code = code or c2
            title = title or t2
    return code, title


def _pdf_url(row: dict) -> Optional[str]:
    asset = row.get("asset")
    if isinstance(asset, dict):
        links = asset.get("links") or {}
        url = links.get("open") or links.get("self")
        if isinstance(url, str) and url.startswith("https://"):
            return url
    return None


def register_found(conn: sqlite3.Connection, query: str) -> list[dict]:
    """Ищет в реестре и регистрирует найденные СП в БД (без текстов)."""
    result = search(query)
    registered = []
    for item in result["items"]:
        if not item["code"]:
            continue
        doc = {
            "code": item["code"],
            "code_key": normalize_code(item["code"]),
            "title": item["title"] or item["code"],
            "kind": detect_kind(item["code"]),
            "status": "unknown",
            "source": "fcs",
            "source_url": item["pdf_url"] or "https://faufcc.ru/",
        }
        doc_id = upsert_document(conn, doc)
        registered.append({"doc_id": doc_id, **item})
    conn.commit()
    return registered
