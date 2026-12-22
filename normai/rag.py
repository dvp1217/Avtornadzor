"""RAG-обёртка: поиск пунктов -> (опционально) ответ LLM со ссылками.

Главное правило: цифры и допуски берутся ТОЛЬКО из найденных пунктов.
Если LLM выключен/недоступен — возвращаются результаты поиска.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Optional

from .llm.client import LlmClient, LlmError
from .search.hybrid import search as hybrid_search
from .search.tokenizer import make_snippet

SYSTEM_PROMPT = (
    "Ты — инженер-нормоконтрольщик на строительной площадке. "
    "Отвечай СТРОГО по приведённым фрагментам нормативных документов. "
    "В каждом ответе обязательно указывай обозначение документа и номер пункта "
    "(например: СП 22.13330.2016, п. 5.1.1; приложение: СП 124.13330.2012, прил. А, табл. А.3). "
    "Не выдумывай цифры и допуски, которых нет в фрагментах. "
    "Если фрагменты содержат ответ — дай его кратко, с конкретными числами. "
    "Если фрагменты только указывают нужный раздел (например: «принимать по приложению А»), "
    "а самого раздела среди фрагментов нет — так и напиши: какой пункт к нему отсылает, "
    "что установлено найденными пунктами, и что полного текста раздела в фрагментах нет. "
    "Если ответа нет совсем — напиши «В локальной базе нет ответа на этот вопрос» "
    "и укажи, какой раздел или приложение документа следует добавить в базу. "
    "Отвечай по-русски."
)


@dataclass
class RagResult:
    query: str
    hits: list = field(default_factory=list)
    answer: Optional[str] = None
    llm_used: bool = False
    error: Optional[str] = None

    @property
    def mode(self) -> str:
        if self.answer and self.llm_used:
            return "llm"
        if self.answer:
            return "no_llm"
        return "search" if self.hits else "empty"


def _context_block(hits) -> str:
    parts = []
    for i, h in enumerate(hits, 1):
        parts.append(
            f"[{i}] {h.doc_code} «{h.doc_title}», п. {h.path}"
            + (f" ({h.heading})" if h.heading else "")
            + f"\n{h.text}"
        )
    return "\n\n".join(parts)


def ask(
    conn: sqlite3.Connection,
    query: str,
    limit: int = 8,
    use_llm: Optional[bool] = None,
    client: Optional[LlmClient] = None,
    topic: Optional[str] = None,
) -> RagResult:
    """Ищет релевантные пункты; при включённом LLM формирует ответ со ссылками."""
    hits = hybrid_search(conn, query, limit=limit, topic=topic)
    result = RagResult(query=query, hits=hits)
    if not hits:
        return result

    want_llm = use_llm
    if want_llm is None:
        from . import config

        want_llm = bool(config.load_settings().get("llm_enabled"))
    if not want_llm:
        return result

    client = client or LlmClient()
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Вопрос с площадки: {query}\n\n"
                f"Фрагменты нормативных документов:\n{_context_block(hits)}"
            ),
        },
    ]
    try:
        result.answer = client.chat(messages)
        result.llm_used = True
    except LlmError as exc:
        result.error = str(exc)
    except Exception as exc:  # noqa: BLE001 — пункты уже найдены: не теряем их
        result.error = f"ИИ недоступен: {type(exc).__name__}: {exc}"
    return result


def search_only(
    conn: sqlite3.Connection,
    query: str,
    limit: int = 10,
    topic: Optional[str] = None,
) -> list:
    return hybrid_search(conn, query, limit=limit, topic=topic)


def snippet_of(hit) -> str:
    return make_snippet(hit.text, "")[0]
