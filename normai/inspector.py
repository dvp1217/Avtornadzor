"""Инспектор норм: проверка документа на ссылки к недействующим НТД.

Аналог «Техэксперт: Инспектор» / «нормааудита» для локальной базы:
пользователь вставляет текст (чек-лист, письмо, раздел ПД) — программа
достаёт все ссылки на нормативные документы и по каждой показывает статус
из базы: действует / ОТМЕНЁН / статус не проверен / нет в базе.

Всё офлайн: сопоставление по нормализованным обозначениям локальной базы.
"""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Optional

from .search.tokenizer import CODE_RE, _CANON_PREFIX, normalize_code

# Заголовки статусов (синхронно с интерфейсом)
STATUS_LABELS = {
    "active": "действует",
    "cancelled": "ОТМЕНЁН",
    "unknown": "статус не проверен",
    "not_in_db": "нет в базе",
}


@dataclass
class NormRef:
    """Ссылка на НТД, найденная в документе пользователя."""

    code: str                 # каноничное обозначение: «СП 124.13330.2012»
    kind: str = "other"       # sp/gost/snip/...
    status: str = "not_in_db" # active/cancelled/unknown/not_in_db
    db_code: str = ""         # обозначение из базы (может отличаться звёздочкой)
    title: str = ""           # название из базы
    context: str = ""         # ~100 символов текста вокруг ссылки
    position: int = -1        # позиция в исходном тексте


@dataclass
class AuditReport:
    text_length: int = 0
    refs: list[NormRef] = field(default_factory=list)
    created_at: str = ""

    @property
    def counts(self) -> dict[str, int]:
        c = {s: 0 for s in STATUS_LABELS}
        for r in self.refs:
            c[r.status] = c.get(r.status, 0) + 1
        return c

    @property
    def problems(self) -> list[NormRef]:
        """Ссылки, требующие внимания: отменённые, без статуса, без базы."""
        return [
            r for r in self.refs if r.status in ("cancelled", "unknown", "not_in_db")
        ]


def _canonical(prefix_raw: str, number: str, year: Optional[str]) -> str:
    prefix = re.sub(r"\s+", " ", prefix_raw).upper()
    prefix = _CANON_PREFIX.get(prefix, prefix)
    code = f"{prefix} {number}"
    if year:
        code += f"-{year}"
    return code


def _match_key(code: str) -> str:
    """Ключ сопоставления с базой: без пунктуации и звёздочек, «сп124133302012»."""
    k = normalize_code(code.replace("*", ""))
    return re.sub(r"[.\s\u2013\u2014-]", "", k)


def extract_refs(text: str, context_chars: int = 60) -> list[NormRef]:
    """Все обозначения НТД в тексте (без дублей, с контекстом и позицией).

    Сокращённая ссылка без года («учтён в СП 124») не попадает в отчёт,
    если в тексте есть полная ссылка того же вида с номером-продолжением
    («СП 124.13330.2012») — она уже указана.
    """
    raw = list(CODE_RE.finditer(text or ""))
    refs: list[NormRef] = []
    seen_keys: set[str] = set()
    for i, m in enumerate(raw):
        code = _canonical(m.group(1), m.group(2), m.group(3))
        key = _match_key(code)
        if not key or key in seen_keys:
            continue
        if not m.group(3):  # сокращённая ссылка без года
            prefix_norm = re.sub(r"\s+", " ", m.group(1)).upper()
            num = m.group(2)
            has_full = any(
                re.sub(r"\s+", " ", o.group(1)).upper() == prefix_norm
                and o.group(2).startswith(num)
                and len(o.group(2)) > len(num)
                for j, o in enumerate(raw)
                if j != i
            )
            if has_full:
                continue
        seen_keys.add(key)
        start = m.start()
        ctx_lo = max(0, start - context_chars)
        ctx_hi = min(len(text), m.end() + context_chars)
        ctx = " ".join(text[ctx_lo:ctx_hi].split())
        prefix = "…" if ctx_lo > 0 else ""
        suffix = "…" if ctx_hi < len(text) else ""
        refs.append(
            NormRef(
                code=code,
                context=prefix + ctx + suffix,
                position=start,
            )
        )
    return refs


def _lookup(conn: sqlite3.Connection, ref: NormRef) -> None:
    """Сопоставляет ссылку с документами базы (точный ключ, затем префикс)."""
    key = _match_key(ref.code)
    row = conn.execute(
        "SELECT code, title, status, kind FROM documents WHERE code_key = ?",
        (normalize_code(ref.code.replace("*", "")),),
    ).fetchone()
    if row is None:
        # гибкий поиск по ключу без пунктуации (звёздочки, тире, точки)
        for d in conn.execute(
            "SELECT code, title, status, kind, code_key FROM documents"
        ).fetchall():
            if _match_key(d["code"]) == key:
                row = d
                break
    if row is None:
        ref.status = "not_in_db"
        return
    ref.db_code = row["code"]
    ref.title = row["title"] or ""
    ref.kind = row["kind"] or ref.kind
    ref.status = row["status"] if row["status"] in ("active", "cancelled", "unknown") else "unknown"


def audit_document(conn: sqlite3.Connection, text: str) -> AuditReport:
    """Полный прогон: извлечь ссылки, сопоставить с базой, собрать отчёт."""
    report = AuditReport(
        text_length=len(text or ""),
        created_at=time.strftime("%Y-%m-%d %H:%M:%S"),
    )
    for ref in extract_refs(text or ""):
        try:
            _lookup(conn, ref)
        except Exception:  # noqa: BLE001 — сбой сопоставления не рвёт отчёт
            ref.status = "unknown"
        report.refs.append(ref)
    return report


def build_report_text(report: AuditReport, doc_name: str = "документ") -> str:
    """Текстовый отчёт (для сохранения в data/ и отправки коллегам)."""
    lines = [
        f"# Проверка норм: {doc_name}",
        f"Дата: {report.created_at}",
        "",
        f"Найдено ссылок на НТД: {len(report.refs)}",
    ]
    c = report.counts
    lines += [
        f"- действуют: {c.get('active', 0)}",
        f"- ОТМЕНЁН: {c.get('cancelled', 0)}",
        f"- статус не проверен: {c.get('unknown', 0)}",
        f"- нет в локальной базе: {c.get('not_in_db', 0)}",
        "",
        "## Ссылки, требующие внимания",
        "",
    ]
    problems = report.problems
    if not problems:
        lines.append("Проблем не найдено: все ссылки — на действующие документы.")
    else:
        for r in problems:
            lines.append(
                f"### {r.code} — {STATUS_LABELS.get(r.status, r.status)}"
            )
            if r.db_code and r.db_code != r.code:
                lines.append(f"В базе: {r.db_code}")
            if r.title:
                lines.append(f"Название: {r.title}")
            if r.context:
                lines.append(f"Место в документе: «{r.context}»")
            lines.append("")
    lines.append("## Все ссылки")
    lines.append("")
    for r in report.refs:
        mark = {"active": "OK", "cancelled": "ОТМЕНЁН", "unknown": "?", "not_in_db": "—"}[
            r.status
        ]
        lines.append(f"- [{mark}] {r.code}")
    lines.append("")
    lines.append(
        "_Статусы — из локальной базы программы. Перед применением сверяйте "
        "с официальными реестрами (ФГИС «Стандартинформ», ФАУ «ФЦС»)._"
    )
    return "\n".join(lines)
