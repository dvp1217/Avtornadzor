"""Автообновление: проверка новой версии приложения и обновление базы.

* Версия приложения сверяется с GitHub API (релизы/теги репозитория).
  Работает офлайн-дружелюбно: при ошибке сети — тихий отказ.
* Обновление базы: перепроверка статусов документов по официальным
  реестрам (protect.gost.ru, api.faufcc.ru).
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import Callable, Optional

import httpx

from . import __version__, config

Progress = Optional[Callable[[str], None]]


class UpdaterError(RuntimeError):
    """Ошибка обновления с понятным текстом для пользователя."""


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


# --------------------------------------------------------------- GitHub API
def _github_client(timeout: float, transport=None):
    """HTTP-клиент для GitHub API и загрузки ассетов.

    «Алгоритмы GitHub»: API требует User-Agent (без него 403); ассеты отдаются
    редиректом на objects.githubusercontent.com — нужны follow_redirects.
    """
    import ssl

    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "iinzhener-updater",
    }
    try:
        ssl_ctx = ssl.create_default_context()
    except Exception:  # noqa: BLE001
        ssl_ctx = True
    return httpx.Client(
        timeout=timeout,
        headers=headers,
        follow_redirects=True,
        verify=ssl_ctx,
        transport=transport,
    )


def _cache_path():
    from pathlib import Path

    return Path(config.DATA_DIR) / "github_latest_cache.json"


def _fetch_latest_release(repo: Optional[str] = None, timeout: float = 10.0, transport=None) -> dict:
    """Последний релиз из GitHub API с учётом его правил:

    * ETag-кэш: повторный вызов получает 304 и НЕ тратит лимит запросов;
    * лимит без токена — 60 запросов/час: при исчерпании — внятное сообщение;
    * обрыв сети → устаревший кэш, а не ошибка на экране.
    """
    repo = repo or config.load_settings().get("update_repo") or "dvp1217/Avtornadzor"
    cache_p = _cache_path()
    cache: dict = {}
    if cache_p.is_file():
        try:
            cache = json.loads(cache_p.read_text("utf-8"))
        except (ValueError, OSError):
            cache = {}
    headers = {}
    if cache.get("etag"):
        headers["If-None-Match"] = cache["etag"]
    try:
        with _github_client(timeout, transport) as client:
            resp = client.get(
                f"https://api.github.com/repos/{repo}/releases/latest",
                headers=headers,
            )
    except httpx.HTTPError as exc:
        if cache.get("data"):
            return cache["data"]  # stale-кэш: устаревшее лучше тишины
        raise UpdaterError(f"нет связи с GitHub: {exc}") from exc
    if resp.status_code == 304 and cache.get("data"):
        return cache["data"]
    if resp.status_code == 200:
        data = resp.json()
        try:
            cache_p.write_text(
                json.dumps({"etag": resp.headers.get("etag"), "data": data}),
                "utf-8",
            )
        except OSError:
            pass
        return data
    if resp.status_code in (403, 429):
        if resp.headers.get("x-ratelimit-remaining") == "0":
            reset = resp.headers.get("x-ratelimit-reset") or ""
            when = ""
            if reset.isdigit():
                from datetime import datetime as _dt

                when = _dt.fromtimestamp(int(reset)).strftime("%H:%M")
            raise UpdaterError(
                "лимит запросов GitHub исчерпан (60 в час без токена) — "
                + (f"повторите после {when}" if when else "повторите позже")
            )
        raise UpdaterError(f"GitHub API: HTTP {resp.status_code}")
    if cache.get("data"):
        return cache["data"]
    raise UpdaterError(f"GitHub API: HTTP {resp.status_code}")


def select_app_asset(assets: list, platform: Optional[str] = None) -> Optional[dict]:
    """Ассет обновления программы под ОС: Windows-архив или Android-APK."""
    platform = platform or sys.platform
    items = [a for a in (assets or []) if a.get("name")]
    if platform == "win32":
        want = [a for a in items if a["name"].endswith("windows-x64.zip")]
    else:
        want = [
            a
            for a in items
            if a["name"].endswith(".apk") and "unsigned" not in a["name"]
        ]
    preferred = [a for a in want if a["name"].startswith("iinzhener-")]
    pool = preferred or want
    return pool[0] if pool else None


def download_app_update(
    url: str,
    size: Optional[int] = None,
    dest_dir=None,
    timeout: float = 600.0,
    progress: Progress = None,
    transport=None,
):
    """Скачивает ассет обновления (zip/apk) в data/updates, сверяет размер."""
    from pathlib import Path

    dest_dir = Path(dest_dir or (config.DATA_DIR / "updates"))
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = url.rstrip("/").split("/")[-1] or "update.bin"
    dest = dest_dir / name
    tmp = dest.with_name(dest.name + ".part")
    got = 0
    last_mb = -1
    with _github_client(timeout, transport) as client:
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in resp.iter_bytes():
                    f.write(chunk)
                    got += len(chunk)
                    if progress:
                        mb = got // (1024 * 1024)
                        if mb != last_mb:
                            last_mb = mb
                            total = f" из {size // (1024 * 1024)} МБ" if size else ""
                            progress(f"Скачано {mb} МБ{total}")
    if size and got != size:
        tmp.unlink(missing_ok=True)
        raise UpdaterError(f"файл скачан не полностью ({got} из {size} байт)")
    tmp.replace(dest)
    return dest


# ---------------------------------------------------- установка (Windows)
def _safe_extract(zip_path, dest) -> None:
    """Распаковка архива с нормализацией разделителей и защитой от zip-slip."""
    import shutil
    import zipfile
    from pathlib import Path

    dest = Path(dest)
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            parts = [p for p in name.split("/") if p not in ("", ".")]
            if not parts or ".." in parts:
                continue
            target = dest.joinpath(*parts)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out)


def write_update_script(pid: int, app_dir, staging_dir, exe_name: str) -> str:
    """CMD-скрипт замены: дождаться выхода программы, скопировать, запустить.

    Особенности (по итогам эксплуатации):
      * запуск приложения выполняется после ``cd /d %APP%`` — рабочим
        каталогом становится каталог программы. Иначе (cmd мог стартовать
        из data/updates) Flet-сборка на некоторых машинах показывала
        белый экран: Python-платформа ищет payload относительно cwd;
      * самоудаление скрипта — трюком ``(goto) 2>nul & del``: обычный
        ``del "%~f0"`` в конце давал в окне ошибку «The batch file cannot
        be found» (cmd продолжал читать уже удалённый файл);
      * ход обновления пишется в data/update.log — диагностика после факта.
    """
    return (
        "\r\n".join(
            [
                "@echo off",
                "chcp 65001 >nul",
                "setlocal",
                f'set "PID={int(pid)}"',
                f'set "APP={app_dir}"',
                f'set "STG={staging_dir}"',
                f'set "EXE={exe_name}"',
                '>> "%APP%\\data\\update.log" echo [%DATE% %TIME%] update from %STG%',
                ":wait",
                'tasklist /FI "PID eq %PID%" /NH 2>nul | findstr /c:"%PID%" >nul',
                "if not errorlevel 1 (",
                "  timeout /t 1 /nobreak >nul",
                "  goto :wait",
                ")",
                '>> "%APP%\\data\\update.log" echo app exited, copying',
                'xcopy /s /e /y /q "%STG%\\*" "%APP%\\" >nul',
                'if errorlevel 1 >> "%APP%\\data\\update.log" echo XCOPY FAILED',
                'cd /d "%APP%"',
                '>> "%APP%\\data\\update.log" echo restart %EXE%',
                'start "" /D "%APP%" "%EXE%"',
                'rd /s /q "%STG%"',
                '(goto) 2>nul & del "%~f0"',
            ]
        )
        + "\r\n"
    )


def _is_bundled_app() -> bool:
    """Запущена ли собранная программа (не из исходников).

    ``sys.frozen`` ставит только PyInstaller. Сборки Flet (serious_python)
    перенаправляют ``sys.executable`` на exe приложения (iinzhener.exe),
    поэтому в dev-режиме исполняемым файлом является python — на этом и
    различаем (см. также config._exe_data_dir).
    """
    if getattr(sys, "frozen", False):
        return True
    exe = sys.executable or ""
    name = exe.replace("\\", "/").rstrip("/").split("/")[-1].lower()
    if not name or name.endswith(".py"):
        return False
    # python.exe / python3.exe / python3.11.exe / pythonw.exe → dev-запуск
    return not name.startswith("python")


def prepare_windows_update(zip_path, app_dir=None, pid: Optional[int] = None):
    """Распаковывает архив обновления и готовит скрипт замены с перезапуском.

    База (data/normai.db), настройки и журнал пользователя не перезаписываются:
    база обновляется кнопкой «Обновить базу», настройки остаются своими.
    """
    from pathlib import Path

    if app_dir is None:
        if _is_bundled_app():
            # Flet-сборка: exe приложения лежит в каталоге программы,
            # рядом же — data/ пользователя
            app_dir = Path(sys.executable).parent
        else:
            raise UpdaterError(
                "автообновление доступно в собранной программе (iinzhener.exe)"
            )
    app_dir = Path(app_dir)
    zip_path = Path(zip_path)
    staging = zip_path.parent / "staging"
    if staging.exists():
        import shutil

        shutil.rmtree(staging, ignore_errors=True)
    _safe_extract(zip_path, staging)
    exes = [p for p in staging.iterdir() if p.is_file() and p.suffix.lower() == ".exe"]
    if not exes:
        raise UpdaterError("в архиве обновления не найден exe-файл")
    for name in ("normai.db", "normai.db-wal", "normai.db-shm", "settings.json"):
        for p in staging.rglob(name):
            try:
                p.unlink()
            except OSError:
                pass
    cmd_path = zip_path.parent / "_update.cmd"
    cmd_path.write_text(
        write_update_script(pid or os.getpid(), app_dir, staging, exes[0].name),
        "utf-8",
    )
    return cmd_path


def check_db_update(
    repo: Optional[str] = None, timeout: float = 10.0, db_path=None
) -> dict:
    """Если в последнем релизе есть asset normai.db новее локального — обновление есть.

    Сравнивает дату ассета с mtime локального файла. Нет локальной базы
    или нет ассета — тихий отказ (обновление приходит с полным пакетом).
    """
    from datetime import datetime, timedelta, timezone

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
    try:
        data = _fetch_latest_release(repo, timeout)
    except UpdaterError as exc:
        result["error"] = str(exc)
        return result
    try:
        asset = next(
            (a for a in data.get("assets", []) if a.get("name") == "normai.db"),
            None,
        )
        if not asset or not asset.get("updated_at"):
            return result
        updated = datetime.fromisoformat(asset["updated_at"].replace("Z", "+00:00"))
        # запас 60 секунд — чтобы не гоняться за часами сборки
        if updated > local_mtime.replace(tzinfo=timezone.utc) + timedelta(seconds=60):
            result["update_available"] = True
            result["url"] = asset.get("browser_download_url")
            result["updated_at"] = asset["updated_at"]
    except ValueError as exc:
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
    """Проверяет последнюю версию приложения на GitHub.

    Возвращает {current, latest, url, update_available, error,
    asset_name, asset_url, asset_size}: ассет обновления подобран под текущую
    ОС (Windows-архив или Android-APK) и готов к скачиванию.
    """
    repo = repo or config.load_settings().get("update_repo") or "dvp1217/Avtornadzor"
    result = {
        "current": __version__,
        "latest": None,
        "url": f"https://github.com/{repo}/releases",
        "update_available": False,
        "error": None,
        "asset_name": None,
        "asset_url": None,
        "asset_size": None,
    }
    if config.load_settings().get("offline_mode"):
        result["error"] = "оффлайн-режим"
        return result
    latest = None
    url = result["url"]
    assets: list = []
    try:
        data = _fetch_latest_release(repo, timeout)
        latest = data.get("tag_name") or data.get("name")
        url = data.get("html_url") or url
        assets = data.get("assets", []) or []
    except UpdaterError as exc:
        # релизов нет или лимит — смотрим теги (меньше точности, но не тишина)
        try:
            with _github_client(timeout) as client:
                resp = client.get(f"https://api.github.com/repos/{repo}/tags")
                if resp.status_code == 200:
                    tags = resp.json()
                    if tags:
                        latest = tags[0].get("name")
                        url = f"https://github.com/{repo}/releases/tag/{latest}"
        except (httpx.HTTPError, ValueError):
            pass
        if not latest:
            result["error"] = str(exc)
    if latest:
        result["latest"] = latest.lstrip("vV")
        result["url"] = url
        result["update_available"] = _version_tuple(result["latest"]) > _version_tuple(
            __version__
        )
        asset = select_app_asset(assets)
        if asset:
            result["asset_name"] = asset.get("name")
            result["asset_url"] = asset.get("browser_download_url")
            result["asset_size"] = asset.get("size")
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


# -------------------------------------------------- тихая автоустановка
def auto_install_app_update(
    progress: Progress = None,
    app_dir=None,
    pid: Optional[int] = None,
    check=None,
    download=None,
    prepare=None,
) -> dict:
    """Тихая установка обновления программы (настройка «устанавливать
    обновления автоматически», выключена по умолчанию).

    Проверяет релиз, скачивает zip Windows-сборки, готовит сценарий замены
    и запускает его: после выхода программы файлы подменяются, программа
    перезапускается. Возвращаемое значение объясняет, что произошло:
    ``{"action": "not-available" | "no-asset" | "not-windows" | "installed",
       "version": str | None, "error": str | None}``

    Аргументы check/download/prepare — точки подмены для тестов.
    """
    import os
    import subprocess
    import sys

    # окно cmd при тихой установке не показываем
    create_no_window = 0x08000000 if sys.platform == "win32" else 0

    check = check or check_app_version
    download = download or download_app_update
    prepare = prepare or prepare_windows_update

    def say(msg: str) -> None:
        if progress:
            progress(msg)

    if sys.platform != "win32":
        return {"action": "not-windows", "version": None, "error": None}
    try:
        v = check()
    except Exception as exc:  # noqa: BLE001 — сеть/JSON: тихо откладываем
        return {"action": "not-available", "version": None, "error": str(exc)}
    if not v.get("update_available"):
        return {"action": "not-available", "version": None, "error": None}
    if not v.get("asset_url"):
        return {"action": "no-asset", "version": v.get("latest"), "error": None}
    try:
        say(f"Тихая установка обновления до {v['latest']}…")
        zip_path = download(
            v["asset_url"],
            v.get("asset_size"),
            None,
            600.0,
            say,
        )
        say("Готовлю замену файлов…")
        cmd = prepare(zip_path, app_dir=app_dir, pid=pid)
        subprocess.Popen(["cmd", "/c", str(cmd)], creationflags=create_no_window)
        say("Обновление будет установлено при выходе из программы.")
        return {"action": "installed", "version": v["latest"], "error": None}
    except Exception as exc:  # noqa: BLE001 — при сбое остаётся ручная установка
        return {"action": "failed", "version": v.get("latest"), "error": str(exc)}
