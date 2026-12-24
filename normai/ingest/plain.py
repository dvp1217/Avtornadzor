"""Универсальный разбор «сырого» текста/HTML на пункты.

Используется для: локальных файлов (.txt/.html), страниц megаnorm/cntd
(после извлечения текста), а также простых самодельных выгрузок.
"""

from __future__ import annotations

import re
from typing import Optional

from ..search.tokenizer import normalize

_CLAUSE_RE = re.compile(r"^(\d+(?:\.\d+)+(?:[а-яa-z])?)\.?\s+(\S.*)$")
_NUM_LINE_RE = re.compile(r"^(\d+(?:\.\d+)*(?:[а-яa-z])?)\.?\s+(\S.*)$")
_SECTION_RE = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+([А-ЯЁA-Z][^.!?]{2,100})$")
_APP_RE = re.compile(r"^(Приложение\s+[А-ЯA-Z]|Прил\.\s*[А-ЯA-Z])\b", re.I)


def split_clauses(text: str) -> list[dict]:
    """Делит текст на пункты по нумерации вида «5.1.1 ...».

    Эвристика для «сырого» текста (в markdown-формате разделы — это ``##``):
      * номер из 3+ составляющих (5.1.1) — всегда пункт;
      * номер из 1-2 составляющих (5.1) — заголовок раздела, если строка
        похожа на заголовок (короткая, без знака конца предложения);
        иначе — пункт.
    """
    clauses: list[dict] = []
    heading: Optional[str] = None
    current: Optional[dict] = None
    buf: list[str] = []

    def flush() -> None:
        nonlocal current, buf
        if current is not None and buf:
            joined = " ".join(x for x in buf if x).strip()
            if joined:
                current["text"] = (current.get("text", "") + " " + joined).strip()
        buf = []

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush()
            continue
        if _APP_RE.match(line) and len(line) < 120:
            flush()
            heading = line.rstrip(".")
            current = None
            continue

        m_num = _NUM_LINE_RE.match(line)
        if m_num:
            parts = m_num.group(1).split(".")
            m_sec = _SECTION_RE.match(line)
            is_section = (
                len(parts) <= 2
                and m_sec is not None
                and len(line) < 120
                and not line.endswith((".", ";", ",", ":"))
            )
            if is_section:
                flush()
                heading = f"{m_sec.group(1)} {m_sec.group(2).strip()}"
                current = None
                continue
            flush()
            current = {
                "path": m_num.group(1),
                "heading": heading,
                "text": m_num.group(2),
            }
            clauses.append(current)
            continue

        if current is None:
            continue
        if line.startswith(("- ", "• ", "* ")):
            buf.append(line[2:].strip())
        else:
            buf.append(line)
    flush()

    # если нумерации не было — режем по абзацам
    if not clauses:
        paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        for i, p in enumerate(paras, 1):
            if len(p) < 4000:
                clauses.append({"path": f"§{i}", "heading": heading, "text": p})
    return clauses


def extract_title(html_or_text: str, fallback: str = "") -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", html_or_text, re.I | re.S)
    if m:
        return re.sub(r"\s+", " ", m.group(1)).strip()
    first = normalize(html_or_text.splitlines()[0]) if html_or_text else ""
    return first[:120] or fallback
