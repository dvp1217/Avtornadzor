"""Поиск по FTS5 (BM25) со стеммингом — работает полностью офлайн."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Optional

from .tokenizer import extract_codes, stem_text, tokenize


@dataclass
class SearchHit:
    clause_id: int
    doc_id: int
    doc_code: str
    doc_title: str
    doc_status: str
    doc_kind: str
    path: str
    heading: Optional[str]
    text: str
    score: float
    source_url: Optional[str] = None


def _escape_term(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


def build_match_query(query: str) -> Optional[str]:
    """Собирает выражение MATCH: стеммы через OR + обозначения документов."""
    stems = stem_text(query)
    terms = [t for t in stems.split() if t]
    if not terms:
        return None
    # FTS5: ищем и по стеммам текста, и по обозначению документа, и по пути пункта
    or_expr = " OR ".join(_escape_term(t) for t in terms)
    return f"({or_expr})"


def search(
    conn: sqlite3.Connection,
    query: str,
    limit: int = 10,
    kind: Optional[str] = None,
    active_only: bool = False,
) -> list[SearchHit]:
    match = build_match_query(query)
    codes = extract_codes(query)

    rows: list[sqlite3.Row] = []
    if match:
        sql = """
            SELECT f.clause_id AS clause_id,
                   bm25(clauses_fts, 0.0, 5.0, 4.0, 1.0) AS rank,
                   c.doc_id, c.path, c.heading, c.text,
                   d.code, d.title, d.status, d.kind, d.source_url
            FROM clauses_fts f
            JOIN clauses c ON c.id = f.clause_id
            JOIN documents d ON d.id = c.doc_id
            WHERE clauses_fts MATCH ?
        """
        params: list = [match]
        if active_only:
            sql += " AND d.status != 'cancelled'"
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit * 3)
        try:
            rows = list(conn.execute(sql, params))
        except sqlite3.OperationalError:
            rows = []

    # Точное/частичное совпадение обозначения документа — отдельный приоритет
    if codes:
        code_rows = _search_by_code(conn, codes, limit)
        seen = {r["clause_id"] for r in code_rows}
        rows = code_rows + [r for r in rows if r["clause_id"] not in seen]

    hits: list[SearchHit] = []
    seen_ids: set[int] = set()
    for r in rows:
        cid = r["clause_id"]
        if cid in seen_ids:
            continue
        if kind and r["kind"] != kind:
            continue
        if active_only and r["status"] == "cancelled":
            continue
        seen_ids.add(cid)
        hits.append(
            SearchHit(
                clause_id=cid,
                doc_id=r["doc_id"],
                doc_code=r["code"],
                doc_title=r["title"],
                doc_status=r["status"],
                doc_kind=r["kind"],
                path=r["path"],
                heading=r["heading"],
                text=r["text"],
                score=float(r["rank"] if r["rank"] is not None else 0.0),
                source_url=r["source_url"],
            )
        )
        if len(hits) >= limit:
            break
    return hits


def _search_by_code(conn: sqlite3.Connection, codes: list[str], limit: int) -> list:
    out: list[sqlite3.Row] = []
    for code in codes:
        like = "%" + code.lower().split()[0] + "%"  # например "сп"
        # сначала точное обозначение, затем по номеру
        rows = conn.execute(
            """SELECT c.id AS clause_id, 0.0 AS rank, c.doc_id, c.path, c.heading,
                      c.text, d.code, d.title, d.status, d.kind, d.source_url
               FROM clauses c JOIN documents d ON d.id = c.doc_id
               WHERE lower(d.code) = lower(?) LIMIT ?""",
            (code, 5),
        ).fetchall()
        if not rows:
            number = " ".join(code.split()[1:])
            rows = conn.execute(
                """SELECT c.id AS clause_id, 1.0 AS rank, c.doc_id, c.path, c.heading,
                          c.text, d.code, d.title, d.status, d.kind, d.source_url
                   FROM clauses c JOIN documents d ON d.id = c.doc_id
                   WHERE d.code_key LIKE ? LIMIT ?""",
                (f"%{number}%", 5),
            ).fetchall()
        out.extend(rows[:limit])
    return out
