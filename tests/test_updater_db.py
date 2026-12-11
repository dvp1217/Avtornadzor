"""Обновление normai.db из релиза: заголовок SQLite, офлайн-отказ, нет файла."""

import os

from normai.updater import _is_sqlite, check_db_update


def test_is_sqlite(tmp_path):
    good = tmp_path / "x.db"
    good.write_bytes(b"SQLite format 3\x00" + b"\x00" * 100)
    assert _is_sqlite(good)

    bad = tmp_path / "y.db"
    bad.write_bytes(b"<html>not a db</html>")
    assert not _is_sqlite(bad)

    assert not _is_sqlite(tmp_path / "missing.db")


def test_check_db_update_offline(tmp_path, monkeypatch):
    monkeypatch.setenv("NORMAI_DATA", str(tmp_path))
    import importlib

    import normai.config as cfg

    importlib.reload(cfg)
    db = tmp_path / "normai.db"
    db.write_bytes(b"SQLite format 3\x00" + b"\x00" * 32)
    # включаем оффлайн — check_db_update должен тихо отказаться до сети
    cfg.save_settings({**cfg.load_settings(), "offline_mode": True})
    result = check_db_update(db_path=db)
    assert result["update_available"] is False
    assert result["error"] == "оффлайн-режим"


def test_check_db_update_no_local_file(tmp_path, monkeypatch):
    monkeypatch.setenv("NORMAI_DATA", str(tmp_path))
    import importlib

    import normai.config as cfg

    importlib.reload(cfg)
    cfg.save_settings({**cfg.load_settings(), "offline_mode": False})
    # локальной базы нет — сравнивать нечего, сетевых вызовов не будет
    result = check_db_update(db_path=tmp_path / "absent.db")
    assert result["update_available"] is False
    assert result["error"] is None
