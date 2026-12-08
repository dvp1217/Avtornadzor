"""Минимальный парсер YAML-подобного формата (подмножество) для frontmatter.

Поддерживает: вложенные карты по отступам, списки (блочные и ``[]``),
скалярные значения в кавычках/без, числа, bool, null, комментарии.

Зачем: не тащим PyYAML (проблемы с сборкой под Android в Flet),
а frontmatter в формате norm-md-db укладывается в это подмножество.
"""

from __future__ import annotations

from typing import Any


def _scalar(raw: str) -> Any:
    s = raw.strip()
    if s == "" or s in ("~", "null", "Null", "NULL"):
        return None
    if s in ("[]",):
        return []
    if s in ("{}",):
        return {}
    if (s.startswith('"') and s.endswith('"') and len(s) >= 2) or (
        s.startswith("'") and s.endswith("'") and len(s) >= 2
    ):
        return s[1:-1]
    if s in ("true", "True", "yes"):
        return True
    if s in ("false", "False", "no"):
        return False
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    return s


def loads(text: str) -> dict:
    lines = [
        ln.rstrip()
        for ln in text.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    value, idx = _parse_block(lines, 0, 0)
    if idx < len(lines):
        # возможны хвостовые строки — игнорируем
        pass
    return value if isinstance(value, dict) else {}


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _parse_block(lines: list[str], idx: int, indent: int) -> tuple[Any, int]:
    if idx >= len(lines):
        return {}, idx
    if lines[idx].lstrip().startswith("- "):
        return _parse_list(lines, idx, indent)
    return _parse_map(lines, idx, indent)


def _parse_map(lines: list[str], idx: int, indent: int) -> tuple[dict, int]:
    result: dict[str, Any] = {}
    while idx < len(lines):
        line = lines[idx]
        ind = _indent(line)
        if ind < indent:
            break
        if ind > indent:
            # вложенные строки, не привязанные к ключу — пропускаем
            idx += 1
            continue
        stripped = line.strip()
        if stripped.startswith("- "):
            break
        if ":" not in stripped:
            idx += 1
            continue
        key, _, rest = stripped.partition(":")
        key = key.strip().strip('"').strip("'")
        rest = rest.strip()
        if rest:
            result[key] = _scalar(rest)
            idx += 1
        else:
            # блок: карта или список глубже
            if idx + 1 < len(lines) and _indent(lines[idx + 1]) > ind:
                child, idx = _parse_block(lines, idx + 1, _indent(lines[idx + 1]))
                result[key] = child
            else:
                result[key] = None
                idx += 1
    return result, idx


def _parse_list(lines: list[str], idx: int, indent: int) -> tuple[list, int]:
    result: list[Any] = []
    while idx < len(lines):
        line = lines[idx]
        ind = _indent(line)
        if ind != indent or not line.strip().startswith("- "):
            if ind <= indent and not line.strip().startswith("- "):
                break
            idx += 1
            continue
        body = line.strip()[2:]
        if not body:
            # пустой элемент — вложенный блок ниже
            if idx + 1 < len(lines) and _indent(lines[idx + 1]) > indent:
                child, idx = _parse_block(lines, idx + 1, _indent(lines[idx + 1]))
                result.append(child)
            else:
                result.append(None)
                idx += 1
            continue
        if ":" in body and not (body.startswith('"') or body.startswith("'")):
            # элемент-карта вида "- key: value" (+ возможные продолжения ниже)
            item: dict[str, Any] = {}
            key, _, rest = body.partition(":")
            item[key.strip()] = _scalar(rest)
            idx += 1
            # продолжения карты с большим отступом
            while idx < len(lines):
                nxt = lines[idx]
                nind = _indent(nxt)
                if nind <= indent or nxt.strip().startswith("- "):
                    break
                ns = nxt.strip()
                if ":" in ns:
                    k2, _, r2 = ns.partition(":")
                    item[k2.strip()] = _scalar(r2)
                idx += 1
            result.append(item)
        else:
            result.append(_scalar(body))
            idx += 1
    return result, idx


def loads_frontmatter(text: str) -> tuple[dict, str]:
    """Разделяет frontmatter (``--- ... ---``) и тело markdown."""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    for i in range(1, len(lines)):
        if lines[i].strip() in ("---", "..."):
            meta = loads("\n".join(lines[1:i]))
            body = "\n".join(lines[i + 1 :])
            return meta, body
    return {}, text
