"""Извлечение читаемого текста из HTML-страниц НТД (bs4 + html.parser).

Работает для megаnorm.ru, docs.cntd.ru и похожих: берём самый «плотный»
контейнер, вычишаем скрипты/навигацию, нормализуем пробелы.
"""

from __future__ import annotations

import re
from typing import Optional

from bs4 import BeautifulSoup

_BAD_TAGS = ("script", "style", "noscript", "nav", "header", "footer", "form")
_BLOCK_TAGS = ("p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6")


def soup_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(list(_BAD_TAGS)):
        tag.decompose()
    # таблицы: склеиваем ячейки строки через пробел
    for tr in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
        if cells:
            tr.clear()
            tr.append(" ".join(cells))
    main = _pick_container(soup)
    text = main.get_text("\n", strip=True) if main else soup.get_text("\n", strip=True)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _pick_container(soup: BeautifulSoup):
    """Выбирает контейнер с наибольшим объёмом текста (игнорируем меню)."""
    best = None
    best_len = 0
    for sel in (
        {"id": re.compile(r"content|document|text|main", re.I)},
        {"class": re.compile(r"content|document|text|body|main", re.I)},
        {"role": "main"},
        {"name": re.compile(r"^body$", re.I)},
        {"name": re.compile(r"^html$", re.I)},
    ):
        node = soup.find(attrs=sel) if "name" not in sel else soup.find(sel["name"])
        if node:
            n = len(node.get_text(" ", strip=True))
            if n > best_len:
                best, best_len = node, n
    return best or soup.body or soup


def title_from_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    if soup.title and soup.title.string:
        t = soup.title.string
        # megаnorm: "СП 22.13330.2016 ... :: МЕГАНОРМ"
        t = re.split(r"\s+::\s+|\s+\|\s+", t)[0]
        return re.sub(r"\s+", " ", t).strip()
    return ""


def designation_from_title(title: str) -> Optional[str]:
    m = re.search(
        r"(ГОСТ\s*Р\s*[\d.]+[-–]\d{2,4}|СП\s*[\d.]+|СНиП\s*[\d.]+[-–]\d{2,4}"
        r"|СанПиН\s*[\d./]+[-–]\d{2,4}|ПУЭ|ВСН\s*[\d.-]+|РД\s*[\d.]+[-–]\d{2,4})",
        title,
        re.I,
    )
    if not m:
        return None
    # в заголовках meganorm после обозначения стоит точка: «СП 477.1325800.2020.»
    code = re.sub(r"\s+", " ", m.group(1)).strip().rstrip(".")
    return code.upper() if code.upper().startswith("ГОСТ") else code
