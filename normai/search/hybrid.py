"""Гибридный поиск: BM25 (FTS5) + опционально векторы, слияние RRF.

Дополнительно: расширение запроса синонимами (профиль тепловых сетей)
и тематический буст по пакету документов.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from ..packs import pack_codes
from .bm25 import SearchHit, search as bm25_search
from .expand import expand_query
from .vectors import VectorIndex, cosine, rrf_fuse

_vector_index: Optional[VectorIndex] = None


def get_vector_index() -> VectorIndex:
    global _vector_index
    if _vector_index is None:
        _vector_index = VectorIndex()
    return _vector_index


def search(
    conn: sqlite3.Connection,
    query: str,
    limit: int = 10,
    kind: Optional[str] = None,
    active_only: bool = False,
    use_vectors: bool = True,
    topic: Optional[str] = None,
) -> list[SearchHit]:
    """Основная точка входа.

    topic — имя пакета (напр. «tepl_seti»): к результатам добавляются
    совпадения по синонимам темы, документы пакета выдвигаются вперёд (буст).

    Ранжирование: сначала точный запрос (его порядок не меняется), затем
    совпадения, найденные только благодаря синонимам.
    """
    hits = bm25_search(
        conn, query, limit=limit * 2, kind=kind, active_only=active_only
    )
    seen = {h.clause_id for h in hits}

    expanded = expand_query(query)
    if expanded != query:
        extra = bm25_search(
            conn, expanded, limit=limit * 2, kind=kind, active_only=active_only
        )
        hits.extend(h for h in extra if h.clause_id not in seen)
    if not hits:
        return []

    if topic:
        hits = _boost_topic(hits, topic)

    vindex = get_vector_index()
    if use_vectors and vindex.available:
        try:
            hits = _rerank_with_vectors(conn, query, hits, vindex, limit)
        except Exception:  # noqa: BLE001 — векторный сбой не должен ломать поиск
            pass
    return hits[:limit]


def _boost_topic(hits: list[SearchHit], topic: str) -> list[SearchHit]:
    """Стабильная сортировка: документы тематического пакета вперёд."""
    codes = {c.upper() for c in pack_codes(topic)}
    if not codes:
        return hits
    in_topic = [h for h in hits if h.doc_code.upper() in codes]
    rest = [h for h in hits if h.doc_code.upper() not in codes]
    return in_topic + rest


def _rerank_with_vectors(
    conn: sqlite3.Connection,
    query: str,
    hits: list[SearchHit],
    vindex: VectorIndex,
    limit: int,
) -> list[SearchHit]:
    by_id = {h.clause_id: h for h in hits}
    bm25_order = [h.clause_id for h in hits]

    # эмбеддинги по коротким фрагментам (первые ~600 символов — дешевле)
    ids = list(by_id.keys())
    texts = [by_id[i].text[:600] for i in ids]
    vecs = vindex.embed(texts + [query])
    if not vecs:
        return hits
    qvec = vecs[-1]
    doc_vecs = vecs[:-1]
    vec_order = sorted(
        (cid for cid, v in zip(ids, doc_vecs)),
        key=lambda cid: -cosine(qvec, doc_vecs[ids.index(cid)]),
    )
    fused = rrf_fuse([bm25_order, vec_order])
    return [by_id[cid] for cid, _ in fused if cid in by_id][:limit]
