"""Общий HTTP-клиент для загрузчиков: таймауты, UA, robots.txt, паузы."""

from __future__ import annotations

import time
import urllib.robotparser
from typing import Optional

import httpx

# Заголовки HTTP должны быть ASCII: кириллица здесь ломала httpx
# (UnicodeEncodeError до отправки запроса) и из-за этого не работали
# проверка статусов и импорт с meganorm/cntd/fcs.
USER_AGENT = "iinzhener/1.0 (+https://github.com/dvp1217/Avtornadzor)"

_robots_cache: dict[str, urllib.robotparser.RobotFileParser] = {}
_last_fetch: dict[str, float] = {}


class FetchError(RuntimeError):
    pass


def _robots(base: str) -> urllib.robotparser.RobotFileParser:
    if base not in _robots_cache:
        rp = urllib.robotparser.RobotFileParser()
        try:
            rp.set_url(base.rstrip("/") + "/robots.txt")
            rp.read()
        except Exception:  # noqa: BLE001 — нет robots.txt = разрешено
            rp.allow_all = True
        _robots_cache[base] = rp
    return _robots_cache[base]


def allowed(url: str) -> bool:
    parts = url.split("/")
    base = "/".join(parts[:3])
    try:
        return _robots(base).can_fetch(USER_AGENT, url)
    except Exception:  # noqa: BLE001
        return True


def get(url: str, timeout: float = 20.0, pause: float = 1.0) -> httpx.Response:
    """GET с соблюдением паузы между запросами к одному хосту и robots.txt."""
    from .. import config

    if config.load_settings().get("offline_mode"):
        raise FetchError(
            f"оффлайн-режим включён — сетевые запросы отключены: {url}"
        )
    if not allowed(url):
        raise FetchError(f"robots.txt запрещает загрузку: {url}")
    host = "/".join(url.split("/")[:3])
    now = time.monotonic()
    delta = now - _last_fetch.get(host, 0.0)
    if delta < pause:
        time.sleep(pause - delta)
    _last_fetch[host] = time.monotonic()
    try:
        with httpx.Client(
            headers={"User-Agent": USER_AGENT, "Accept-Language": "ru"},
            timeout=timeout,
            follow_redirects=True,
        ) as client:
            resp = client.get(url)
            resp.raise_for_status()
            return resp
    except httpx.HTTPError as exc:
        raise FetchError(f"ошибка загрузки {url}: {exc}") from exc
