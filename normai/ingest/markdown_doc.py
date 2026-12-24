"""Импорт документов в формате norm-md-db (frontmatter + markdown-тело).

Формат (см. github.com/ivan-in-sky/norm-md-db):
    ---
    designation: СП 22.13330.2016
    kind: sp
    title: ОСНОВАНИЯ ЗДАНИЙ И СООРУЖЕНИЙ
    status: active
    ...
    ---
    ## 5.1 Общие указания
    5.1.1 Текст пункта... ^c5-1-1
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Optional

from ..db import insert_clauses, upsert_document
from ..search.tokenizer import detect_kind, normalize_code
from .miniyaml import loads_frontmatter

_ANCHOR_RE = re.compile(r"\s*\^[a-z0-9\-]+$", re.I)
_WIKI_RE = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]")
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_CLAUSE_START_RE = re.compile(
    r"^((?:\d+(?:\.\d+)+(?:[а-яa-z])?|[А-ЯA-Z]\.\d+))\.?\s+(\S.*)$"
)
# В части документов корпуса номера пунктов и заголовки набраны жирным:
#   **3.2** **термин:** Определение…   — пункт
#   **7.3 Проверка устойчивости…**      — заголовок подраздела
# Без обработки такие строки пропускались целиком (ГОСТ 31937-2024 и
# СП 56.13330.2021 приходили с нулём пунктов).
_BOLD_CLAUSE_RE = re.compile(
    r"^\*\*(\d+(?:\.\d+)+(?:[а-яa-z])?|[А-ЯA-Z]\.\d+)\.?\*\*\s*(\S.*)$"
)
_BOLD_HEAD_RE = re.compile(r"^\*\*(\d+(?:\.\d+)*[а-я]?)\s+(.+?)\*\*\s*$")
_SECTION_RE = re.compile(r"^##\s+(\d+(?:\.\d+)*)\.?\s+(.+)$")
_APPENDIX_RE = re.compile(
    r"^(Приложение\s+[А-ЯA-Z]|Прил\.\s*[А-ЯA-Z])\.?\s*(.*)$", re.I
)


def _clean_md(text: str) -> str:
    text = _WIKI_RE.sub(r"\1", text)
    text = _MD_LINK_RE.sub(r"\1", text)
    text = _ANCHOR_RE.sub("", text)
    text = text.replace("**", "").replace("__", "")
    return text.strip()


def parse_body(body: str) -> list[dict]:
    """Разбирает тело markdown на пункты: [{path, heading, text}]."""
    clauses: list[dict] = []
    heading: Optional[str] = None
    current: Optional[dict] = None
    para_buf: list[str] = []

    def flush() -> None:
        nonlocal current, para_buf
        if current is not None and para_buf:
            text = _clean_md(" ".join(para_buf))
            if text:
                current["text"] = (current.get("text", "") + " " + text).strip()
        para_buf = []

    for raw in body.splitlines():
        line = raw.rstrip()
        if not line.strip():
            flush()
            continue
        m_sec = _SECTION_RE.match(line.strip())
        if m_sec:
            flush()
            heading = f"{m_sec.group(1)} {m_sec.group(2).strip()}"
            current = None
            continue
        m_app = _APPENDIX_RE.match(line.strip()) if not line.startswith(" ") else None
        if m_app and len(line.strip()) < 120:
            flush()
            heading = line.strip().rstrip(".")
            current = None
            continue
        if line.startswith("#"):
            flush()
            heading = line.lstrip("#").strip()
            current = None
            continue

        stripped = line.strip()
        m_bold_head = _BOLD_HEAD_RE.match(stripped)
        if m_bold_head:
            flush()
            heading = f"{m_bold_head.group(1)} {_clean_md(m_bold_head.group(2))}"
            current = None
            continue
        m_bold_clause = _BOLD_CLAUSE_RE.match(stripped)
        if m_bold_clause:
            flush()
            current = {
                "path": m_bold_clause.group(1),
                "heading": heading,
                "text": _clean_md(m_bold_clause.group(2)),
            }
            clauses.append(current)
            continue
        m_cl = _CLAUSE_START_RE.match(stripped)
        if m_cl:
            flush()
            current = {
                "path": m_cl.group(1),
                "heading": heading,
                "text": _clean_md(m_cl.group(2)),
            }
            clauses.append(current)
            continue
        if current is None:
            # текст до первого пункта (оглавление/пояснения) — пропускаем
            continue
        # маркеры списков и продолжения пункта
        para_buf.append(stripped.lstrip("-* ").strip() if stripped.startswith(("- ", "* ")) else stripped)
    flush()

    # склеиваем одинаковые path (напр. приложения) — оставляем seq
    return clauses


def _meta_to_doc(meta: dict, source: str, source_url: Optional[str]) -> dict:
    code = str(meta.get("designation") or meta.get("note_name") or "").strip()
    title = str(meta.get("title") or "").strip()
    kind = str(meta.get("kind") or "").strip() or detect_kind(code)
    status = str(meta.get("status") or "unknown").strip() or "unknown"
    return {
        "code": code,
        "code_key": normalize_code(code),
        "title": title or code,
        "kind": kind,
        "status": status,
        "status_source": "norm-md-db" if status != "unknown" else None,
        "status_checked": str(meta.get("status_checked") or "") or None,
        "edition": str(meta.get("issued") or "") or None,
        "in_force_since": str(meta.get("in_force_since") or "") or None,
        "source": source,
        "source_url": source_url
        or str((meta.get("source") or {}).get("uri") if isinstance(meta.get("source"), dict) else "")
        or None,
        "sha256": None,
    }


def import_markdown_file(
    conn: sqlite3.Connection, path: Path, source: str = "norm-md-db"
) -> dict:
    """Импортирует один .md-файл. Возвращает {doc_id, code, clauses}."""
    text = path.read_text("utf-8")
    meta, body = loads_frontmatter(text)
    code = str(meta.get("designation") or "").strip()
    if not code:
        # fallback: имя файла/папки, например "СП 22.13330.2016.md"
        code = path.stem.strip()
    if not code:
        raise ValueError(f"нет обозначения документа: {path}")

    doc = _meta_to_doc(meta, source=source, source_url=None)
    doc["code"] = code
    doc["code_key"] = normalize_code(code)
    if not doc["kind"] or doc["kind"] == "other":
        doc["kind"] = detect_kind(code)

    doc_id = upsert_document(conn, doc)
    clauses = parse_body(body)
    n = insert_clauses(conn, doc_id, code, clauses)
    conn.commit()
    return {"doc_id": doc_id, "code": code, "clauses": n}


def import_markdown_tree(
    conn: sqlite3.Connection, root: Path, source: str = "norm-md-db"
) -> list[dict]:
    """Импортирует все .md под каталогом (кроме README и служебных)."""
    results = []
    for md in sorted(root.rglob("*.md")):
        if md.name.upper().startswith("README"):
            continue
        try:
            results.append(import_markdown_file(conn, md, source=source))
        except Exception as exc:  # noqa: BLE001 — не рвём пакетный импорт
            results.append({"file": str(md), "error": str(exc)})
    return results
