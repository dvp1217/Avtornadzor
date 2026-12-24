"""
normai.rag
==========
Основной сценарий: поиск по пунктам -> (ответ ИИ с цитатами | результаты поиска).

КЛЮЧЕВОЙ МОМЕНТ ИСПРАВЛЕНИЯ «ИИ не ответил»:
------------------------------------------------
Раньше при любой проблеме с локальным LLM интерфейс показывал одну фразу
«ИИ не ответил» и не давал ничего полезного. Теперь `ask()` ВСЕГДА сначала
выполняет поиск по нормативным пунктам и возвращает структурированный
`RagResult`:
  * если ИИ ответил            -> answer + citations + clauses
  * если ИИ недоступен/выключен -> answer=None, fallback=True,
                                   reason=<конкретная причина>,
                                   clauses=<найденные пункты>
То есть пользователь никогда не остаётся с пустым экраном: либо ответ ИИ,
либо найденные пункты с пояснением, почему ИИ не сработал.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from .llm.client import LLMClient, LLMError, LLMNotConfigured
from .search import Clause, SearchBackend, SearchResult


@dataclass
class Citation:
    doc: str
    number: str
    status: str
    edition: str
    snippet: str


@dataclass
class RagResult:
    query: str
    answer: Optional[str] = None
    citations: List[Citation] = field(default_factory=list)
    clauses: List[Clause] = field(default_factory=list)
    fallback: bool = False
    # Конкретная, понятная причина, почему не получен ответ ИИ
    # (пусто, если ответ получен).
    reason: str = ""
    model: str = ""
    elapsed: float = 0.0

    @property
    def has_answer(self) -> bool:
        return bool(self.answer)


def _to_citations(clauses: List[Clause], query: str) -> List[Citation]:
    q = query.lower()
    cites: List[Citation] = []
    for c in clauses:
        # небольшой сниппет вокруг первого совпадения слова запроса
        snippet = c.text
        for word in q.split():
            if len(word) > 3 and word in c.text.lower():
                idx = c.text.lower().find(word)
                snippet = c.text[max(0, idx - 40): idx + 120]
                break
        cites.append(
            Citation(
                doc=c.doc, number=c.number, status=c.status,
                edition=c.edition, snippet=snippet,
            )
        )
    return cites


# Промпт: ИИ только переформулирует запрос, цифры — только из найденных пунктов.
_SYSTEM = (
    "Ты — справочный помощник по российским строительным нормам (СП/ГОСТ/СНиП). "
    "Отвечай ТОЛЬКО на основе приведённых ниже пунктов нормативных документов. "
    "Цитируй номер пункта и документ. Не придумывай цифры, которых нет в тексте. "
    "Если в пунктах нет ответа — так и скажи."
)


def ask(
    query: str,
    search: SearchBackend,
    llm: Optional[LLMClient] = None,
    llm_enabled: bool = False,
    top_k: int = 5,
) -> RagResult:
    query = (query or "").strip()
    result = RagResult(query=query)

    # 1) ВСЕГДА ищем по пунктам — это основной режим и страховка от пустого экрана.
    found: List[SearchResult] = search.search(query, top_k=top_k)
    result.clauses = [r.clause for r in found]

    if not query:
        result.fallback = True
        result.reason = "Введите вопрос по нормам (например: «уклон трубопровода тепловой сети»)."
        return result

    if not found:
        result.fallback = True
        result.reason = (
            "По запросу не найдено подходящих пунктов норм. "
            "Уточните формулировку или загрузите нужный документ в корпус."
        )
        return result

    # 2) Если ИИ не включён или не настроен — честно говорим и отдаём пункты.
    if not llm_enabled or llm is None or not llm.is_configured():
        result.fallback = True
        result.reason = (
            "ИИ-ответ отключён — показаны найденные пункты норм. "
            "Чтобы получить ответ ИИ, включите «ИИ-ответ» в настройках и "
            "укажите работающий endpoint локального LLM."
        )
        return result

    # 3) Пытаемся получить ответ ИИ. Любая ошибка -> аккуратный fallback,
    #    НИКОГДА не «ИИ не ответил» без контекста.
    try:
        context = "\n\n".join(
            f"[{c.doc}, п. {c.number} ({c.status})]\n{c.text}" for c in result.clauses
        )
        messages = [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": f"Найденные пункты:\n{context}\n\nВопрос: {query}"},
        ]
        reply = llm.chat(messages)
        result.answer = reply.text
        result.model = reply.model
        result.elapsed = reply.elapsed
        result.citations = _to_citations(result.clauses, query)
    except LLMNotConfigured as e:
        result.fallback = True
        result.reason = e.user_message
    except LLMError as e:
        result.fallback = True
        result.reason = e.user_message
    except Exception as e:  # последняя сетка безопасности
        result.fallback = True
        result.reason = (
            "Не удалось получить ответ ИИ по непредвиденной причине. "
            "Ниже — найденные пункты норм, которые отвечают на запрос."
        )
        result.reason += f" (техническая причина: {type(e).__name__})"

    return result
