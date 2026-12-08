"""SQLite-хранилище: документы, пункты, FTS5-индекс со стеммингом."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Iterable, Optional

from .config import DB_PATH, ensure_dirs

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id            INTEGER PRIMARY KEY,
    code          TEXT NOT NULL,          -- обозначение: "СП 22.13330.2016"
    code_key      TEXT NOT NULL,          -- нормализованное: "сп 22.13330 2016"
    title         TEXT NOT NULL,
    kind          TEXT NOT NULL DEFAULT 'other',  -- sp/gost/snip/fz/rd/sanpin/other
    status        TEXT NOT NULL DEFAULT 'unknown',-- active/cancelled/unknown
    status_source TEXT,
    status_checked TEXT,
    edition       TEXT,
    in_force_since TEXT,
    source        TEXT,                   -- norm-md-db / meganorm / cntd / fcs / local
    source_url    TEXT,
    sha256        TEXT,
    imported_at   TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_code ON documents(code);
CREATE INDEX IF NOT EXISTS idx_documents_kind ON documents(kind);

CREATE TABLE IF NOT EXISTS clauses (
    id       INTEGER PRIMARY KEY,
    doc_id   INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    path     TEXT NOT NULL,               -- "5.1.1", "Прил. А"
    heading  TEXT,                        -- раздел: "5.1 Общие указания"
    seq      INTEGER NOT NULL,
    text     TEXT NOT NULL,
    UNIQUE(doc_id, path, seq)
);
CREATE INDEX IF NOT EXISTS idx_clauses_doc ON clauses(doc_id);

CREATE VIRTUAL TABLE IF NOT EXISTS clauses_fts USING fts5(
    clause_id UNINDEXED,
    doc_code,
    path,
    stem,
    tokenize = 'unicode61'
);
"""


def connect(path: Optional[Path] = None) -> sqlite3.Connection:
    path = path or DB_PATH
    ensure_dirs()
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def upsert_document(conn: sqlite3.Connection, doc: dict) -> int:
    """Вставляет/обновляет документ по обозначению (code). Возвращает id."""
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    existing = conn.execute(
        "SELECT id FROM documents WHERE code = ?", (doc["code"],)
    ).fetchone()
    fields = {
        "code": doc["code"],
        "code_key": doc.get("code_key") or doc["code"].lower(),
        "title": doc.get("title") or doc["code"],
        "kind": doc.get("kind") or "other",
        "status": doc.get("status") or "unknown",
        "status_source": doc.get("status_source"),
        "status_checked": doc.get("status_checked"),
        "edition": doc.get("edition"),
        "in_force_since": doc.get("in_force_since"),
        "source": doc.get("source"),
        "source_url": doc.get("source_url"),
        "sha256": doc.get("sha256"),
        "imported_at": now,
    }
    if existing:
        doc_id = existing["id"]
        sets = ", ".join(f"{k} = COALESCE(?, {k})" for k in fields if k != "code")
        conn.execute(
            f"UPDATE documents SET {sets} WHERE id = ?",
            [fields[k] for k in fields if k != "code"] + [doc_id],
        )
        # при повторном импорте перечитываем пункт(ы) этого документа
        _drop_clauses(conn, doc_id)
    else:
        cur = conn.execute(
            """INSERT INTO documents
               (code, code_key, title, kind, status, status_source, status_checked,
                edition, in_force_since, source, source_url, sha256, imported_at)
               VALUES (:code, :code_key, :title, :kind, :status, :status_source,
                       :status_checked, :edition, :in_force_since, :source,
                       :source_url, :sha256, :imported_at)""",
            fields,
        )
        doc_id = int(cur.lastrowid)
    return doc_id


def _drop_clauses(conn: sqlite3.Connection, doc_id: int) -> None:
    rows = conn.execute(
        "SELECT id FROM clauses WHERE doc_id = ?", (doc_id,)
    ).fetchall()
    ids = [r["id"] for r in rows]
    for chunk_start in range(0, len(ids), 500):
        chunk = ids[chunk_start : chunk_start + 500]
        placeholders = ",".join("?" * len(chunk))
        conn.execute(
            f"DELETE FROM clauses_fts WHERE clause_id IN ({placeholders})", chunk
        )
    conn.execute("DELETE FROM clauses WHERE doc_id = ?", (doc_id,))


def insert_clauses(
    conn: sqlite3.Connection,
    doc_id: int,
    doc_code: str,
    clauses: Iterable[dict],
    stemmer=None,
) -> int:
    """Вставляет пункты документа и их стемм-представление в FTS."""
    from .search.tokenizer import stem_text  # локальный импорт — избегаем циклов

    count = 0
    for seq, cl in enumerate(clauses):
        text = (cl.get("text") or "").strip()
        if not text:
            continue
        path = (cl.get("path") or "").strip() or f"#{seq}"
        heading = cl.get("heading")
        cur = conn.execute(
            "INSERT OR REPLACE INTO clauses (doc_id, path, heading, seq, text)"
            " VALUES (?, ?, ?, ?, ?)",
            (doc_id, path, heading, seq, text),
        )
        clause_id = cur.lastrowid
        if clause_id is None:
            row = conn.execute(
                "SELECT id FROM clauses WHERE doc_id=? AND path=? AND seq=?",
                (doc_id, path, seq),
            ).fetchone()
            clause_id = row["id"] if row else None
        if clause_id is None:
            continue
        stem = stem_text(text, stemmer=stemmer)
        conn.execute(
            "INSERT INTO clauses_fts (clause_id, doc_code, path, stem)"
            " VALUES (?, ?, ?, ?)",
            (clause_id, doc_code.lower(), path.lower(), stem),
        )
        count += 1
    return count


def stats(conn: sqlite3.Connection) -> dict:
    docs = conn.execute("SELECT COUNT(*) c FROM documents").fetchone()["c"]
    clauses = conn.execute("SELECT COUNT(*) c FROM clauses").fetchone()["c"]
    active = conn.execute(
        "SELECT COUNT(*) c FROM documents WHERE status='active'"
    ).fetchone()["c"]
    return {"documents": docs, "clauses": clauses, "active": active}


def get_document(conn: sqlite3.Connection, doc_id: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM documents WHERE id = ?", (doc_id,)
    ).fetchone()


def set_document_status(
    conn: sqlite3.Connection,
    doc_id: int,
    status: str,
    source: str,
    checked_at: str,
) -> None:
    conn.execute(
        "UPDATE documents SET status = ?, status_source = ?, status_checked = ?"
        " WHERE id = ?",
        (status, source, checked_at, doc_id),
    )
    conn.commit()
