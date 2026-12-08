"""Токенизация, стемминг, распознавание обозначений документов."""

from __future__ import annotations

import re
import unicodedata
from typing import Optional

# Обозначения НТД: СП, СНиП, ГОСТ Р, ГОСТ, СанПиН, ПУЭ, РД, ВСН, ТСН, ФЗ, ПБ...
_CODE_PREFIX = (
    r"ГОСТ\s*Р|ГОСТ|СНиП|СП|СанПиН|СанПиН|ПУЭ|ПТЭЭ?С?|РД|ВСН|ТСН|МДС|ГЭСН|СО|НПБ|ПБ|ФЗ"
)
CODE_RE = re.compile(
    rf"(?<![А-Яа-яA-Za-z])({_CODE_PREFIX})\s*([\d]+(?:[\./]\d+)*)\s*[-–—]?\s*(\d{{2,4}})?",
    re.IGNORECASE,
)

# Номер пункта вида 5.1.1 / 5.1.1а / 7.2
CLAUSE_RE = re.compile(r"^(\d+(?:\.\d+)+(?:[а-яa-z])?)\s+(\S.*)$")
# Заголовок раздела вида "5.1 Общие указания"
SECTION_RE = re.compile(r"^(\d+(?:\.\d+)*)\s+([А-ЯЁA-Z][^.!?]{2,80})$")

_STOPWORDS = {
    "и", "в", "во", "на", "по", "с", "со", "для", "от", "до", "не", "что",
    "как", "при", "это", "же", "ли", "бы", "а", "или", "но", "из", "у", "о",
    "об", "к", "ко", "за", "же", "бы", "их", "ее", "его", "их", "так", "также",
    "the", "of", "in", "and",
}

_stemmer = None


def get_stemmer():
    """Ленивая инициализация snowball-стеммера (pure Python)."""
    global _stemmer
    if _stemmer is None:
        import snowballstemmer

        _stemmer = snowballstemmer.stemmer("russian")
    return _stemmer


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = text.lower().replace("ё", "е")
    return text


def tokenize(text: str) -> list[str]:
    """Токены: слова/цифры (latin + кириллица); шум отбрасывается."""
    text = normalize(text)
    return re.findall(r"[0-9a-zа-я]+", text)


def stem_tokens(tokens: list[str]) -> list[str]:
    stemmer = get_stemmer()
    out = []
    for t in tokens:
        if t in _STOPWORDS:
            continue
        if t.isdigit():
            out.append(t)
        else:
            out.append(stemmer.stemWord(t))
    return out


def stem_text(text: str, stemmer=None) -> str:
    """Стемм-представление текста для FTS-индекса/запроса."""
    tokens = tokenize(text)
    if not tokens:
        return ""
    if stemmer is None:
        stemmer = get_stemmer()
    parts = []
    for t in tokens:
        if t in _STOPWORDS:
            continue
        parts.append(t if t.isdigit() else stemmer.stemWord(t))
    return " ".join(parts)


def normalize_code(code: str) -> str:
    """Нормализация обозначения для сопоставления: "СП 22.13330.2016" -> "сп 22.13330 2016"."""
    c = normalize(code)
    c = re.sub(r"[–—]", "-", c)
    c = re.sub(r"\s+", " ", c)
    c = c.replace("гост р", "гост р")
    return c.strip()


def detect_kind(code: str) -> str:
    c = normalize(code)
    if c.startswith("гост"):
        return "gost"
    if c.startswith("сп"):
        return "sp"
    if c.startswith("снип"):
        return "snip"
    if c.startswith("санпин"):
        return "sanpin"
    if re.match(r"^\d+-фз", c) or " федеральный закон " in f" {c} ":
        return "fz"
    if c.startswith("рд") or c.startswith("всн"):
        return "rd"
    if c.startswith("пуэ"):
        return "pue"
    return "other"


# Канонические написания обозначений для вывода
_CANON_PREFIX = {
    "СП": "СП",
    "СНИП": "СНиП",
    "ГОСТ": "ГОСТ",
    "ГОСТ Р": "ГОСТ Р",
    "САНПИН": "СанПиН",
    "ПУЭ": "ПУЭ",
    "ПТЭ": "ПТЭ",
    "ПТЭЭС": "ПТЭЭС",
    "РД": "РД",
    "ВСН": "ВСН",
    "ТСН": "ТСН",
    "МДС": "МДС",
    "ГЭСН": "ГЭСН",
    "СО": "СО",
    "НПБ": "НПБ",
    "ПБ": "ПБ",
    "ФЗ": "ФЗ",
}


def extract_codes(query: str) -> list[str]:
    """Достаёт обозначения НТД из запроса: «по СП 22.13330 и ГОСТ 27751»."""
    found = []
    for m in CODE_RE.finditer(query):
        prefix_raw = re.sub(r"\s+", " ", m.group(1)).upper()
        prefix = _CANON_PREFIX.get(prefix_raw, prefix_raw)
        number = m.group(2)
        year = m.group(3)
        code = f"{prefix} {number}"
        if year:
            code += f"-{year}"
        if code.upper() not in {f.upper() for f in found}:
            found.append(code)
    return found


def make_snippet(text: str, query: str, max_len: int = 320) -> tuple[str, int]:
    """Возвращает (фрагмент текста, позиция начала) — вырезает окно вокруг лучшего совпадения."""
    norm_text = normalize(text)
    best_pos = -1
    for tok in tokenize(query):
        pos = norm_text.find(tok)
        if pos >= 0 and (best_pos < 0 or pos < best_pos):
            best_pos = pos
    if best_pos < 0:
        snippet = text[:max_len] + ("…" if len(text) > max_len else "")
        return snippet, 0
    start = max(0, best_pos - max_len // 3)
    end = min(len(text), start + max_len)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return prefix + text[start:end] + suffix, start
