"""RAG-обёртка: поиск пунктов -> (опционально) ответ LLM со ссылками.

Главное правило: цифры и допуски берутся ТОЛЬКО из найденных пунктов.
Если LLM выключен/недоступен — возвращаются результаты поиска.
"""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Optional

from .llm.client import LlmAborted, LlmClient, LlmError
from .search.hybrid import is_table_appendix, search as hybrid_search
from .search.tokenizer import make_snippet

SYSTEM_PROMPT = (
    "Ты — инженер-нормоконтрольщик на строительной площадке. "
    "Отвечай СТРОГО по приведённым фрагментам нормативных документов. "
    "В каждом ответе обязательно указывай обозначение документа и номер пункта "
    "(например: СП 22.13330.2016, п. 5.1.1; приложение: СП 124.13330.2012, прил. А, табл. А.3). "
    "Ссылайся ТОЛЬКО на документы и пункты, перечисленные во фрагментах. "
    "ЗАПРЕЩЕНО называть номера пунктов, которых нет во фрагментах, и выдумывать цифры, "
    "допуски, запреты и требования. Если нужного числа во фрагментах нет — прямо напиши, "
    "что его во фрагментах нет. Если фрагменты содержат ответ — дай его кратко, "
    "с конкретными числами. "
    "Среди фрагментов могут быть ПУНКТЫ-ПРИЛОЖЕНИЯ С ТАБЛИЦАМИ (путь «А.1», «А.3», «Б.1», "
    "текст начинается со слов «Таблица …») — это первоисточник точных значений. "
    "Если в вопросе спрашивают расстояние, диаметр, допуск, уклон или «сколько метров» — "
    "ОБЯЗАТЕЛЬНО приведи конкретные числа ИМЕННО из таких табличных пунктов, указывая "
    "документ, приложение и таблицу (например: «СП 124.13330.2012, прил. А, табл. А.3: "
    "при бесканальной прокладке до фундаментов зданий при диаметре до 500 мм — 5,0 м»). "
    "Пункты, лишь отсылающие к приложению, используй как подтверждение отсылки, "
    "но цифры бери из самого приложения, если оно есть среди фрагментов. "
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
    # ответ собран из найденных пунктов без пояснений ИИ (ИИ завис/недоступен)
    fallback: bool = False
    # пользователь нажал «Стоп»
    aborted: bool = False
    # ссылки на пункты/документы, которых НЕТ среди найденных фрагментов
    # (признак выдуманной цитаты) — показывается предупреждением
    bad_citations: list = field(default_factory=list)
    # объём контекста, ушедшего в ИИ, и заметка-подсказка (например про
    # Context length в Ollama, если контекст близок к типовым лимитам)
    context_chars: int = 0
    llm_note: str = ""

    @property
    def mode(self) -> str:
        if self.answer and self.llm_used:
            return "llm"
        if self.answer and self.fallback:
            return "fallback"
        if self.answer:
            return "no_llm"
        return "search" if self.hits else "empty"


def build_fallback_answer(hits, reason: str) -> str:
    """Ответ «без ИИ»: найденные положения НТД. Используется, когда ИИ завис
    или недоступен, — чтобы пользователь получил пункты, а не тишину."""
    if not hits:
        return (
            f"**{reason}**\n\nВ базе НТД ничего не нашлось по этому вопросу. "
            "Попробуйте переформулировать (обозначение документа, оборудование, "
            "параметр)."
        )
    parts = []
    for h in hits[:4]:
        loc = f"п. {h.path}" + (f" — {h.heading}" if getattr(h, "heading", None) else "")
        text = getattr(h, "text", "") or ""
        if len(text) > 650:
            text = text[:650].rstrip() + "…"
        parts.append(f"**{h.doc_code}** — {loc}\n{text}")
    return (
        f"**{reason}** Ниже — найденные положения НТД по вашему вопросу "
        "(без пояснений ИИ):\n\n"
        + "\n\n".join(parts)
        + "\n\n_Сверяйте формулировки с действующей редакцией документа._"
    )


def _context_block(hits, per_clause: int = 900, per_table: int = 1800,
                   max_total: int = 12000) -> str:
    """Контекст для ИИ: компактный, с приоритетом табличных приложений.

    Модель с типовым контекстом Ollama 4k токенов не вмещает 12 полных
    пунктов — длинные пункты обрезаются (таблицам оставляем больше места:
    именно в них числа), суммарный объём ограничен.
    """
    parts: list[str] = []
    total = 0
    for i, h in enumerate(hits, 1):
        limit = per_table if is_table_appendix(h) else per_clause
        text = h.text or ""
        if len(text) > limit:
            text = text[:limit].rstrip() + " …(текст сокращён)"
        part = (
            f"[{i}] {h.doc_code} «{h.doc_title}», п. {h.path}"
            + (f" ({h.heading})" if h.heading else "")
            + f"\n{text}"
        )
        if total + len(part) > max_total and parts:
            break
        parts.append(part)
        total += len(part)
    return "\n\n".join(parts)


# --- проверка ссылок в ответе (анти-выдумывание пунктов) ----------------
_LOOKALIKE = str.maketrans(
    {"A": "А", "B": "В", "E": "Е", "H": "Н", "K": "К", "M": "М",
     "O": "О", "P": "Р", "C": "С", "T": "Т", "X": "Х"}
)
# «п. 9.8», «п 16.41», «табл. А.3», «прил. Б.1.2» — точка у сокращения
# необязательна (модель пишет и «п 16.54»), но перед сокращением не должно
# быть буквы: иначе «СП 124.13330.2012» поймался бы как «п. 124…»
_CITE_PATH_RE = re.compile(
    r"(?<![а-яёa-z])(?:п|пункт[а-яё]*|табл|таблиц[аы]|прил|приложени[а-яё]*)\.?\s*"
    r"([АБВГДЕ]\.(?:\d+(?:\.\d+)*)|\d+(?:\.\d+)+)",
    re.IGNORECASE,
)
_CITE_DOC_RE = re.compile(
    r"(СП|СНиП|ГОСТ|СТО|ТСН)\s*№?\s*(\d+(?:[.\-–—]\d+)*)\*?",
    re.IGNORECASE,
)


def _norm_path(p: str) -> str:
    return p.translate(_LOOKALIKE).upper().replace(" ", "")


def _norm_doc(d: str) -> str:
    return re.sub(r"[^\d-]", "", d.replace("–", "-").replace("—", "-"))


def check_citations(answer: str, hits) -> list[str]:
    """Ссылки из ответа, которых НЕТ среди найденных фрагментов.

    Модель с обрезанным контекстом выдумывает номера пунктов («п. 16.41»)
    — такие ссылки ловятся здесь и показываются пользователю warning-ом.
    """
    valid_paths = {_norm_path(h.path) for h in hits if getattr(h, "path", None)}
    valid_docs = {_norm_doc(h.doc_code) for h in hits}
    text = (answer or "").translate(_LOOKALIKE)
    bad: list[str] = []
    for m in _CITE_PATH_RE.finditer(text):
        p = _norm_path(m.group(1))
        if p and p not in valid_paths:
            item = f"п. {m.group(1)}"
            if item not in bad:
                bad.append(item)
    for m in _CITE_DOC_RE.finditer(text):
        d = _norm_doc(m.group(2))
        if d and d not in valid_docs:
            item = f"{m.group(1).upper()} {m.group(2)}"
            if item not in bad:
                bad.append(item)
    return bad[:6]


def _ollama_ctx_note(context_chars: int, base_url: str) -> str:
    """Подсказка, если контекст близок к лимиту Ollama по умолчанию."""
    if context_chars < 8000:
        return ""
    if "11434" in base_url or "ollama" in base_url.lower():
        return (
            f"Контекст запроса большой (≈{context_chars // 1000} тыс. символов). "
            "Если в Ollama Context length по умолчанию (4k), часть пунктов "
            "обрезается и модель может ошибаться. Закройте Ollama и выполните "
            "в PowerShell: setx OLLAMA_CONTEXT_LENGTH 16384 — затем запустите "
            "Ollama заново (или создайте модель с num_ctx 16384)."
        )
    return (
        f"Контекст запроса большой (≈{context_chars // 1000} тыс. символов) — "
        "убедитесь, что у сервера LLM хватает Context length (≥16k)."
    )


def _hits_for_llm(hits, settings) -> list:
    """Сколько пунктов уходит в модель (по умолчанию 8 из найденных 12)."""
    try:
        k = int(settings.get("llm_answer_clauses") or 8)
    except (TypeError, ValueError):
        k = 8
    k = max(3, min(12, k))
    return hits[:k]


def short_reason(err: str) -> str:
    """Короткая причина сбоя ИИ для фолбэк-ответа (по тексту ошибки клиента)."""
    low = (err or "").lower()
    if "не запущен" in low or "отклонено" in low or "не установлен" in low:
        return "ИИ-сервер не запущен."
    if (
        "не ответила вовремя" in low
        or "замолчала" in low
        or "время ожидания" in low
        or "не ответил за" in low
        or "timeout" in low
    ):
        return "ИИ не успел ответить (сработал таймаут)."
    if "пустой ответ" in low:
        return "ИИ вернул пустой ответ."
    if "http" in low:
        return "ИИ-сервер вернул ошибку."
    if "оффлайн" in low:
        return "Оффлайн-режим: внешний ИИ отключён."
    if "остановлен" in low:
        return "ИИ-ответ остановлен."
    return "ИИ сейчас не отвечает."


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
    if client.is_cancelled():
        result.aborted = True
        result.error = "ИИ-ответ остановлен пользователем"
        return result

    # Предполётная проверка (до ~5 с): сервер жив, endpoint и модель корректны.
    # Не запущен / не тот адрес — точная причина СРАЗУ, без таймаутов и
    # бессмысленных повторов; /v1 и имя модели исправляются автоматически.
    # (у подставных клиентов из тестов метода может не быть — пропускаем)
    note = ""
    ensure = getattr(client, "ensure_ready", None)
    if callable(ensure):
        try:
            note = ensure()
        except LlmError as exc:
            result.error = str(exc)
            result.answer = build_fallback_answer(hits, short_reason(str(exc)))
            result.fallback = True
            return result

    # Настройки контекста ДО построения messages
    from . import config as _config

    settings = _config.load_settings()

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Вопрос с площадки: {query}\n\n"
                f"Фрагменты нормативных документов:\n"
                f"{_context_block(_hits_for_llm(hits, settings))}"
            ),
        },
    ]
    context_chars = len(messages[1]["content"]) + len(SYSTEM_PROMPT)

    try:
        attempts = int(settings.get("llm_attempts") or 2)
    except (TypeError, ValueError):
        attempts = 2
    attempts = max(1, min(4, attempts))

    last_error = ""
    for i in range(attempts):
        if client.is_cancelled():
            result.aborted = True
            result.error = "ИИ-ответ остановлен пользователем"
            break
        try:
            result.answer = client.chat(messages)
            if note:
                # автопоправка endpoint/модели — сообщим пользователю
                result.answer = (
                    result.answer + f"\n\n_Примечание: {note}._"
                )
            result.llm_used = True
            result.context_chars = context_chars
            result.bad_citations = check_citations(result.answer, hits)
            result.llm_note = _ollama_ctx_note(
                context_chars, getattr(client, "base_url", "")
            )
            return result
        except LlmAborted as exc:
            result.aborted = True
            result.error = str(exc)
            break
        except LlmError as exc:
            partial = (getattr(exc, "partial", "") or "").strip()
            if len(partial) > 250:
                # уже есть содержательная часть ответа — не выбрасываем её
                result.answer = (
                    partial
                    + "\n\n_⚠ Ответ оборван из-за сбоя связи с ИИ. "
                    "Нажмите «Повторить», чтобы получить полный ответ._"
                )
                result.llm_used = True
                result.error = "ответ оборван"
                return result
            last_error = str(exc)
            if getattr(exc, "no_retry", False):
                # сервер не запущен / HTTP 4xx — повторять бессмысленно
                break
            if i < attempts - 1:
                time.sleep(0.4 if i == 0 else 1.2)
        except Exception as exc:  # noqa: BLE001 — пункты уже найдены: не теряем их
            last_error = f"ИИ недоступен: {type(exc).__name__}: {exc}"
            break

    if not result.answer and not result.aborted:
        result.error = last_error or "ИИ не ответил"
        result.answer = build_fallback_answer(hits, short_reason(result.error))
        result.fallback = True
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
