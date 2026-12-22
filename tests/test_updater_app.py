"""Автообновление приложения: GitHub API (ETag/лимиты), выбор ассета,
скачивание и подготовка установки. Всё герметично — без интернета."""

from __future__ import annotations

import importlib
import zipfile

import httpx
import pytest

from normai import updater
from normai.updater import (
    UpdaterError,
    _fetch_latest_release,
    _safe_extract,
    download_app_update,
    prepare_windows_update,
    select_app_asset,
    write_update_script,
)


def _reload_cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("NORMAI_DATA", str(tmp_path))
    import normai.config as cfg

    importlib.reload(cfg)
    return cfg


ASSETS = [
    {"name": "iinzhener-v1.0.10-windows-x64.zip", "browser_download_url": "https://gh/win.zip", "size": 111},
    {"name": "iinzhener-v1.0.10.apk", "browser_download_url": "https://gh/app.apk", "size": 222},
    {"name": "iinzhener-v1.0.10-unsigned.apk", "browser_download_url": "https://gh/u.apk", "size": 333},
    {"name": "normai.db", "browser_download_url": "https://gh/db", "size": 444},
]


# --------------------------------------------------------------- выбор ассета
def test_select_app_asset_windows():
    a = select_app_asset(ASSETS, platform="win32")
    assert a["name"] == "iinzhener-v1.0.10-windows-x64.zip"


def test_select_app_asset_android_skips_unsigned():
    a = select_app_asset(ASSETS, platform="linux")
    assert a["name"] == "iinzhener-v1.0.10.apk"


def test_select_app_asset_none_when_no_match():
    assert select_app_asset([{"name": "normai.db"}], platform="win32") is None
    assert select_app_asset([], platform="linux") is None


# --------------------------------------------------------------- GitHub API
RELEASE = {
    "tag_name": "v9.9.9",
    "name": "v9.9.9",
    "html_url": "https://github.com/x/y/releases/tag/v9.9.9",
    "assets": ASSETS,
}


def test_fetch_latest_release_caches_and_revalidates(tmp_path, monkeypatch):
    """200 сохраняет ETag; повторный вызов идёт с If-None-Match и берёт кэш."""
    _reload_cfg(tmp_path, monkeypatch)
    seen = []

    def handler(request):
        seen.append(request.headers.get("if-none-match"))
        if request.headers.get("if-none-match") == '"etag-1"':
            return httpx.Response(304)
        return httpx.Response(200, json=RELEASE, headers={"etag": '"etag-1"'})

    transport = httpx.MockTransport(handler)
    data = _fetch_latest_release("x/y", transport=transport)
    assert data["tag_name"] == "v9.9.9"
    assert seen == [None]

    data2 = _fetch_latest_release("x/y", transport=transport)
    assert data2["tag_name"] == "v9.9.9"
    assert seen == [None, '"etag-1"']  # вторая попытка — условная, без траты лимита


def test_fetch_rate_limit_message(tmp_path, monkeypatch):
    _reload_cfg(tmp_path, monkeypatch)

    def handler(request):
        return httpx.Response(
            403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1700000000"}
        )

    with pytest.raises(UpdaterError, match="лимит запросов"):
        _fetch_latest_release("x/y", transport=httpx.MockTransport(handler))


def test_fetch_stale_cache_on_network_error(tmp_path, monkeypatch):
    """Обрыв сети → устаревший кэш лучше ошибки на экране."""
    _reload_cfg(tmp_path, monkeypatch)

    def ok(request):
        return httpx.Response(200, json=RELEASE, headers={"etag": '"e"'})

    _fetch_latest_release("x/y", transport=httpx.MockTransport(ok))

    def dead(request):
        raise httpx.ConnectError("нет сети")

    data = _fetch_latest_release("x/y", transport=httpx.MockTransport(dead))
    assert data["tag_name"] == "v9.9.9"


def test_fetch_error_without_cache(tmp_path, monkeypatch):
    _reload_cfg(tmp_path, monkeypatch)

    def handler(request):
        return httpx.Response(404)

    with pytest.raises(UpdaterError, match="HTTP 404"):
        _fetch_latest_release("x/y", transport=httpx.MockTransport(handler))


def test_check_app_version_exposes_asset(tmp_path, monkeypatch):
    _reload_cfg(tmp_path, monkeypatch)
    monkeypatch.setattr(
        updater, "_fetch_latest_release", lambda *a, **k: RELEASE
    )
    monkeypatch.setattr("sys.platform", "win32")
    v = updater.check_app_version(repo="x/y")
    assert v["latest"] == "9.9.9"
    assert v["update_available"] is True  # 9.9.9 новее текущей версии
    assert v["asset_name"] == "iinzhener-v1.0.10-windows-x64.zip"
    assert v["asset_url"] == "https://gh/win.zip"
    assert v["asset_size"] == 111


# --------------------------------------------------------------- скачивание
def test_download_app_update_writes_file(tmp_path, monkeypatch):
    _reload_cfg(tmp_path, monkeypatch)
    body = b"x" * 1000

    def handler(request):
        return httpx.Response(200, content=body)

    progress: list = []
    dest = download_app_update(
        "https://gh/files/iinzhener-v1.0.10-windows-x64.zip",
        size=1000,
        dest_dir=tmp_path / "updates",
        transport=httpx.MockTransport(handler),
        progress=progress.append,
    )
    assert dest.name == "iinzhener-v1.0.10-windows-x64.zip"
    assert dest.read_bytes() == body


def test_download_app_update_size_mismatch(tmp_path, monkeypatch):
    _reload_cfg(tmp_path, monkeypatch)

    def handler(request):
        return httpx.Response(200, content=b"short")

    with pytest.raises(UpdaterError, match="не полностью"):
        download_app_update(
            "https://gh/files/x.zip",
            size=1000,
            dest_dir=tmp_path / "updates",
            transport=httpx.MockTransport(handler),
        )


# --------------------------------------------------------------- установка
def test_write_update_script_shape():
    s = write_update_script(12345, r"C:\App", r"C:\App\data\updates\staging", "iinzhener.exe")
    for token in (
        'set "PID=12345"',
        'set "APP=C:\\App"',
        'set "EXE=iinzhener.exe"',
        "xcopy",
        'start ""',
        'del "%~f0"',
    ):
        assert token in s


def test_prepare_windows_update_keeps_user_data(tmp_path, monkeypatch):
    """База и настройки пользователя не перезаписываются, exe ставится."""
    _reload_cfg(tmp_path, monkeypatch)
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "data").mkdir()
    (app_dir / "data" / "normai.db").write_bytes(b"SQLite format 3\x00 user")

    zpath = tmp_path / "iinzhener-v9.9.9-windows-x64.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("iinzhener.exe", b"MZ")
        zf.writestr("data/normai.db", b"SQLite format 3\x00 fresh")
        zf.writestr("data/settings.json", b"{}")
        zf.writestr("data\\lib\\x.txt", b"ok")  # бэкслэши от Compress-Archive

    cmd = prepare_windows_update(zpath, app_dir=app_dir, pid=12345)
    assert cmd.name == "_update.cmd"
    text = cmd.read_text("utf-8")
    assert 'set "PID=12345"' in text and "iinzhener.exe" in text

    staging = zpath.parent / "staging"
    assert (staging / "iinzhener.exe").is_file()
    assert (staging / "data" / "lib" / "x.txt").read_bytes() == b"ok"
    # пользовательские файлы исключены из обновления
    assert not (staging / "data" / "normai.db").exists()
    assert not list(staging.rglob("settings.json"))


def test_prepare_windows_update_requires_exe(tmp_path, monkeypatch):
    _reload_cfg(tmp_path, monkeypatch)
    zpath = tmp_path / "bad.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("readme.txt", b"no exe here")
    with pytest.raises(UpdaterError, match="exe"):
        prepare_windows_update(zpath, app_dir=tmp_path)


def test_safe_extract_blocks_zip_slip(tmp_path):
    zpath = tmp_path / "evil.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("../evil.txt", b"hack")
        zf.writestr("ok.txt", b"fine")
    dest = tmp_path / "out"
    _safe_extract(zpath, dest)
    assert not (tmp_path / "evil.txt").exists()
    assert (dest / "ok.txt").read_bytes() == b"fine"
