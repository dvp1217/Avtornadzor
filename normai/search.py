"""
normai.search
=============
Лёгкий офлайн-поиск по пунктам (BM25 + упрощлённая нормализация русского
текста). Без внешних зависимостей — чтобы путь «поиск при недоступном ИИ»
всегда работал. При наличии нормальной БД (SQLite FTS5) его можно заменить
на полноценный индекс, не меняя интерфейс `search()`.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import List

_RU_STOP = set(
    "и в во не что он на я с со как а то все она так его но да ты к у же вы за бы "
    "по только ее мне было вот от меня еще нет о из ему теперь когда даже ну вдруг "
    "ли если уже или ни быть был него до вас нибудь опять уж вам ведь там потом себя "
    "ничего ей может разве тот этого того этого какой совсем здесь этом один почти мой "
    "тем чтоб эту чтобы при на бы еще сам чтобы без июня".split()
)

_TOKEN_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)


def tokenize(text: str) -> List[str]:
    toks = []
    for m in _TOKEN_RE.findall(text.lower()):
        t = m.strip("ё")
        if not t:
            continue
        # оставляем числа и обозначения (СП 124, 5.1.1), режем длинные слова
        if len(t) <= 2 and not t.isdigit():
            continue
        if t in _RU_STOP:
            continue
        toks.append(t)
    return toks


@dataclass
class Clause:
    doc: str
    number: str
    text: str
    status: str = ""
    edition: str = ""

    @property
    def tokens(self) -> List[str]:
        return tokenize(f"{self.number} {self.text}")


@dataclass
class SearchResult:
    clause: Clause
    score: float


class SearchBackend:
    """BM25 по списку пунктов. Заменяем на FTS5 при наличии БД."""

    def __init__(self, clauses: List[Clause] | None = None):
        self.clauses: List[Clause] = clauses or []
        self._df: dict[str, int] = {}
        self._rebuild()

    def _rebuild(self) -> None:
        self._df = {}
        for c in self.clauses:
            seen = set(c.tokens)
            for t in seen:
                self._df[t] = self._df.get(t, 0) + 1
        self._N = len(self.clauses) or 1

    def add(self, clause: Clause) -> None:
        self.clauses.append(clause)
        for t in set(clause.tokens):
            self._df[t] = self._df.get(t, 0) + 1
        self._N = len(self.clauses)

    def search(self, query: str, top_k: int = 5) -> List[SearchResult]:
        if not self.clauses:
            return []
        q_tokens = tokenize(query)
        if not q_tokens:
            return []
        avg_dl = sum(len(c.tokens) for c in self.clauses) / self._N
        k1, b = 1.5, 0.75
        results: List[SearchResult] = []
        for c in self.clauses:
            tf = {}
            for t in c.tokens:
                tf[t] = tf.get(t, 0) + 1
            score = 0.0
            for qt in q_tokens:
                if qt not in tf:
                    continue
                df = self._df.get(qt, 0)
                idf = math.log(1 + (self._N - df + 0.5) / (df + 0.5))
                dl = len(c.tokens)
                denom = tf[qt] + k1 * (1 - b + b * dl / avg_dl)
                score += idf * (tf[qt] * (k1 + 1)) / denom
            if score > 0:
                results.append(SearchResult(clause=c, score=score))
        results.sort(key=lambda r: r.score, reverse=True)
        return results[:top_k]


# --------------------------------------------------------------------------
# Демонстрационный корпус (тема «Тепловые сети», СП 124) — чтобы путь
# «ИИ недоступен → показываем найденные пункты» был виден сразу.
# В реальном приложении пункты грузятся из normai.db / FTS5.
# --------------------------------------------------------------------------
def demo_clauses() -> List[Clause]:
    return [
        Clause(
            doc="СП 124.13330.2012 Тепловые сети",
            number="5.1.1",
            text=(
                "Прокладку тепловых сетей следует предусматривать, как правило, "
                "подземной (в каналах, тоннелях, бесканальной)."
            ),
            status="Действует",
            edition="2012",
        ),
        Clause(
            doc="СП 124.13330.2012 Тепловые сети",
            number="6.2",
            text=(
                "Расстояние по горизонтали в свету от наружной поверхности "
                "теплопровода до фундаментов зданий следует принимать не менее "
                "2 м при бесканальной прокладке."
            ),
            status="Действует",
            edition="2012",
        ),
        Clause(
            doc="СП 124.13330.2012 Тепловые сети",
            number="7.4",
            text=(
                "Уклон трубопроводов тепловой сети следует принимать не менее "
                "0,002 (0,2%) в сторону дренажных устройств."
            ),
            status="Действует",
            edition="2012",
        ),
        Clause(
            doc="СП 124.13330.2012 Тепловые сети",
            number="4.3",
            text=(
                "Категорию надежности тепловых сетей следует назначать в "
                "зависимости от числа и типа потребителей; для больниц "
                "предусматривается, как правило, I категория надежности."
            ),
            status="Действует",
            edition="2012",
        ),
    ]
