"""Автообновление: проверка новой версии приложения и обновление базы.

* Версия приложения сверяется с GitHub API (релизы/теги репозитория).
  Работает офлайн-дружелюбно: при ошибке сети — тихий отказ.
* Обновление базы: перепроверка статусов документов по официальным
  реестрам (protect.gost.ru, api.faufcc.ru).
"""

from __future__ import annotations

import re
import time
from typing import Callable, Optional

import httpx

from . import __version__, config

Progress = Optional[Callable[[str], None]]


def _version_tuple(v: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", v or "")
    return tuple(int(p) for p in parts[:4]) or (0,)


def _is_sqlite(path) -> bool:
    """Файл похож на SQLite-базу (заголовок «SQLite format 3\0»)."""
    try:
        from pathlib import Path

        with Path(path).open("rb") as f:
            return f.read(16).startswith(b"SQLite format 3")
    except OSError:
        return False


def check_db_update(
    repo: Optional[str] = None, timeout: float = 10.0, db_path=None
) -> dict:
    """Если в последнем релизе есть asset normai.db новее локального — обновление есть.

    Сравнивает дату ассета с mtime локального файла. Нет локальной базы
    или нет ассета — тихий отказ (обновление приходит с полным пакетом).
    """
    from datetime import datetime, timezone

    from pathlib import Path

    repo = repo or config.load_settings().get("update_repo") or "dvp1217/Avtornadzor"
    db_path = Path(db_path or (config.DATA_DIR / "normai.db"))
    result = {
        "update_available": False,
        "url": None,
        "updated_at": None,
        "error": None,
    }
    if config.load_settings().get("offline_mode"):
        result["error"] = "оффлайн-режим"
        return result
    if not db_path.is_file():
        return result
    local_mtime = datetime.fromtimestamp(db_path.stat().st_mtime, tz=timezone.utc)
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "iinzhener"}
    import ssl

    try:
        ssl_ctx = ssl.create_default_context()
    except Exception:  # noqa: BLE001
        ssl_ctx = True
    try:
        with httpx.Client(
            timeout=timeout, headers=headers, follow_redirects=True, verify=ssl_ctx
        ) as client:
            resp = client.get(f"https://api.github.com/repos/{repo}/releases/latest")
            if resp.status_code != 200:
                result["error"] = f"HTTP {resp.status_code}"
                return result
            data = resp.json()
            asset = next(
                (a for a in data.get("assets", []) if a.get("name") == "normai.db"),
                None,
            )
            if not asset or not asset.get("updated_at"):
                return result
            updated = datetime.fromisoformat(
                asset["updated_at"].replace("Z", "+00:00")
            )
            # запас 60 секунд — чтобы не гоняться за часами сборки
            if updated > local_mtime.replace(tzinfo=timezone.utc) + __import__(
                "datetime"
            ).timedelta(seconds=60):
                result["update_available"] = True
                result["url"] = asset.get("browser_download_url")
                result["updated_at"] = asset["updated_at"]
    except (httpx.HTTPError, ValueError) as exc:
        result["error"] = str(exc)
    return result


def download_db_update(url: str, db_path=None, timeout: float = 120.0):
    """Скачивает normai.db во временный файл .db.new (подмену делает вызывающий)."""
    from pathlib import Path

    db_path = Path(db_path or (config.DATA_DIR / "normai.db"))
    tmp = db_path.with_name(db_path.name + ".new")
    import ssl

    try:
        ssl_ctx = ssl.create_default_context()
    except Exception:  # noqa: BLE001
        ssl_ctx = True
    with httpx.Client(
        timeout=timeout, follow_redirects=True, verify=ssl_ctx
    ) as client:
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in resp.iter_bytes():
                    f.write(chunk)
    if not _is_sqlite(tmp):
        tmp.unlink(missing_ok=True)
        raise ValueError("скачанный файл не является SQLite-базой")
    return tmp


def check_app_version(
    repo: Optional[str] = None, timeout: float = 10.0
) -> dict:
    """Проверяет последнюю версию на GitHub.

    Возвращает {current, latest, url, update_available, error}.
    """
    repo = repo or config.load_settings().get("update_repo") or "dvp1217/Avtornadzor"
    result = {
        "current": __version__,
        "latest": None,
        "url": f"https://github.com/{repo}/releases",
        "update_available": False,
        "error": None,
    }
    if config.load_settings().get("offline_mode"):
        result["error"] = "оффлайн-режим"
        return result
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "iinzhener"}
    import ssl

    # системное хранилище сертификатов (работает за корпоративными прокси)
    try:
        ssl_ctx = ssl.create_default_context()
    except Exception:  # noqa: BLE001
        ssl_ctx = True
    try:
        with httpx.Client(
            timeout=timeout, headers=headers, follow_redirects=True, verify=ssl_ctx
        ) as client:
            latest = None
            url = result["url"]
            resp = client.get(f"https://api.github.com/repos/{repo}/releases/latest")
            if resp.status_code == 200:
                data = resp.json()
                latest = data.get("tag_name") or data.get("name")
                url = data.get("html_url") or url
            else:
                # релизов нет — смотрим теги
                resp = client.get(f"https://api.github.com/repos/{repo}/tags")
                if resp.status_code == 200:
                    tags = resp.json()
                    if tags:
                        latest = tags[0].get("name")
                        url = f"https://github.com/{repo}/releases/tag/{latest}"
        if latest:
            result["latest"] = latest.lstrip("vV")
            result["url"] = url
            result["update_available"] = _version_tuple(result["latest"]) > _version_tuple(
                __version__
            )
    except httpx.HTTPError as exc:
        result["error"] = str(exc)
    return result


def docs_needing_status_check(conn, max_docs: int = 30) -> list[dict]:
    """Документы без статуса или с устаревшей проверкой (> 30 дней)."""
    cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))
    rows = conn.execute(
        """SELECT id, code, status, status_checked FROM documents
           WHERE status = 'unknown'
              OR status_checked IS NULL
              OR status_checked < ?
           ORDER BY (status = 'unknown') DESC, imported_at
           LIMIT ?""",
        (cutoff, max_docs),
    ).fetchall()
    return [dict(r) for r in rows]


def refresh_statuses(conn, max_docs: int = 30, progress: Progress = None) -> dict:
    """Перепроверяет статусы документов по официальным реестрам."""
    from .db import set_document_status
    from .status import check_status

    settings = config.load_settings()
    if settings.get("offline_mode"):
        return {"checked": 0, "updated": 0, "skipped": 0, "error": "оффлайн-режим"}
    if not settings.get("status_check_enabled", True):
        return {"checked": 0, "updated": 0, "skipped": 0, "error": "проверка статусов отключена"}

    docs = docs_needing_status_check(conn, max_docs=max_docs)
    checked = updated = skipped = 0
    for doc in docs:
        if progress:
            progress(f"Статус {doc['code']}…")
        try:
            result = check_status(doc["code"], timeout=settings.get("http_timeout_sec", 15))
        except Exception as exc:  # noqa: BLE001
            if progress:
                progress(f"  ошибка: {exc}")
            skipped += 1
            continue
        checked += 1
        if result["results"]:
            first = result["results"][0]
            if first["status"] != "unknown":
                set_document_status(
                    conn, doc["id"], first["status"], first["source"], result["checked_at"]
                )
                updated += 1
        time.sleep(0.5)
    return {"checked": checked, "updated": updated, "skipped": skipped, "error": None}


def update_data(conn, progress: Progress = None) -> dict:
    """Полное обновление: версия приложения + статусы документов."""
    if progress:
        progress("Проверка версии приложения…")
    version = check_app_version()
    if progress:
        if version["update_available"]:
            progress(f"Доступна новая версия {version['latest']} (установлена {version['current']})")
        elif version["error"]:
            progress(f"Версию проверить не удалось: {version['error']}")
        else:
            progress(f"Версия актуальна ({version['current']})")
    statuses = refresh_statuses(conn, progress=progress)
    if progress:
        progress(
            f"Статусы: проверено {statuses['checked']}, обновлено {statuses['updated']}"
        )
    return {"version": version, "statuses": statuses}
