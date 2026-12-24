"""Онлайн-проверка актуальности документов по бесплатным официальным источникам.

1. protect.gost.ru — Федеральный информационный фонд стандартов
   (публичный каталог Росстандарта: статусы ГОСТ/СП).
2. api.faufcc.ru — реестр сводов правил ФАУ «ФЦС» (официальные СП, PDF).

Работает без ключей и регистрации; при офлайне возвращает ошибку —
приложение продолжает работать на локальной базе.
"""

from __future__ import annotations

import re
import time
from typing import Optional

from bs4 import BeautifulSoup

from .. import config
from ..ingest import fetch

PROTECT_ORIGIN = "https://protect.gost.ru"
_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_CARD_RE = re.compile(rf"^/(sp|gost)/(details|changesdetails)/{_UUID}/?$", re.I)


def _status_from_label(label: str) -> str:
    """Нормализует статус в active/cancelled/unknown."""
    raw = re.sub(r"^[^А-Яа-яЁё]+", "", label or "").strip()
    low = raw.casefold().replace("ё", "е")
    if "истек" in low or "отмен" in low or "не действует" in low or "утрат" in low:
        return "cancelled"
    if "действ" in low:
        return "active"
    return "unknown"


def check_protect_gost(
    code: str, timeout: float = 15.0
) -> list[dict]:
    """Ищет обозначение в каталоге protect.gost.ru, возвращает карточки со статусами."""
    from urllib.parse import urlencode

    results = []
    errors: list[str] = []
    for category in ("sp", "gost"):
        url = f"{PROTECT_ORIGIN}/{category}?" + urlencode({"search": code, "page": 1})
        try:
            resp = fetch.get(url, timeout=timeout, pause=1.0)
        except fetch.FetchError as exc:
            errors.append(f"{category}: {exc}")
            continue
        soup = BeautifulSoup(resp.text, "html.parser")
        # table tr, а не table tbody tr: реальный protect.gost.ru отдаёт
        # таблицу без явного <tbody> (html.parser его не добавляет).
        for row in soup.select("table tr"):
            cells = row.find_all("td", recursive=False)
            if len(cells) < 4:
                continue
            link = cells[0].find("a", href=True)
            if not link:
                continue
            href = link["href"].strip()
            if not _CARD_RE.match(href if href.startswith("/") else ""):
                # ссылка может быть абсолютной
                path = re.sub(r"^https?://protect\.gost\.ru", "", href)
                if not _CARD_RE.match(path):
                    continue
            found_code = link.get_text(" ", strip=True)
            title = cells[1].get_text(" ", strip=True) if len(cells) > 1 else ""
            status_label = cells[-1].get_text(" ", strip=True)
            if not _code_matches(found_code, code):
                continue
            results.append(
                {
                    "code": found_code,
                    "title": title,
                    "status": _status_from_label(status_label),
                    "status_label": status_label,
                    "url": href if href.startswith("http") else PROTECT_ORIGIN + href,
                    "source": "protect.gost.ru",
                }
            )
    if errors and not results:
        # Не молчим о недоступности реестра: иначе «не найдено» выглядит
        # как результат поиска, а запрос до сайта не дошёл.
        raise fetch.FetchError("; ".join(errors))
    return _exact_first(results, code)


def _key(s: str) -> str:
    s = s.casefold().replace("ё", "е")
    return re.sub(r"\s+", "", s)


def _key_no_year(s: str) -> str:
    """Ключ без года редакции: «СП 22.13330.2016» -> «сп22.13330»."""
    k = _key(s)
    return re.sub(r"[.-]\d{4}$", "", k)


def _code_matches(found: str, query: str) -> bool:
    fq, ff = _key(query), _key(found)
    if fq == ff or fq in ff or ff in fq:
        return True
    # те же редакции одного документа (разный год) — тоже показываем
    return _key_no_year(found) == _key_no_year(query)


def _exact_first(results: list[dict], query: str) -> list[dict]:
    """Точное совпадение обозначения — выше редакций других годов."""
    fq = _key(query)
    exact = [r for r in results if _key(r.get("code", "")) == fq]
    rest = [r for r in results if _key(r.get("code", "")) != fq]
    return exact + rest


def check_fcs(code: str, timeout: float = 15.0) -> list[dict]:
    """Статусы СП через реестр ФАУ «ФЦС» (вхождение в официальный реестр)."""
    from ..ingest.fcs import search

    result = search(code, timeout=timeout)
    out = []
    for item in result["items"]:
        if not item["code"] or not _code_matches(item["code"], code):
            continue
        out.append(
            {
                "code": item["code"],
                "title": item["title"],
                "status": item.get("status") or "unknown",
                "status_label": item.get("status_label")
                or ("в реестре ФЦС" if item.get("status") == "active" else ""),
                "url": item["pdf_url"] or "https://faufcc.ru/",
                "source": "faufcc.ru",
            }
        )
    return out


def check_status(code: str, timeout: float = 15.0) -> dict:
    """Сводная проверка: {'results': [...], 'checked_at': ..., 'error': str|None}."""
    checked_at = time.strftime("%Y-%m-%d %H:%M:%S")
    results: list[dict] = []
    error: Optional[str] = None
    settings = config.load_settings()
    if settings.get("offline_mode"):
        return {"results": [], "checked_at": checked_at, "error": "оффлайн-режим"}
    if not settings.get("status_check_enabled", True):
        return {"results": [], "checked_at": checked_at, "error": "проверка отключена"}
    try:
        results.extend(check_protect_gost(code, timeout=timeout))
    except Exception as exc:  # noqa: BLE001
        error = f"protect.gost.ru: {exc}"
    try:
        results.extend(check_fcs(code, timeout=timeout))
    except Exception as exc:  # noqa: BLE001
        error = f"{error + '; ' if error else ''}faufcc.ru: {exc}"
    return {"results": results, "checked_at": checked_at, "error": error}
