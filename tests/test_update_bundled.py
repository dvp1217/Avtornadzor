"""Проверка «собранной программы» для автообновления.

``sys.frozen`` ставит только PyInstaller; сборка Flet (serious_python)
его НЕ ставит, но указывает ``sys.executable`` на iinzhener.exe.
Раньше проверка смотрела только на ``sys.frozen`` — и собранное
приложение отказывалось обновляться кнопкой «Обновить» (v1.1/v1.2).
"""

from __future__ import annotations

import sys
import zipfile

import pytest

from normai.updater import (
    UpdaterError,
    _is_bundled_app,
    prepare_windows_update,
)


def _make_zip_with_exe(path):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("iinzhener.exe", b"MZ fake build")
        zf.writestr("flutter_windows.dll", b"fake dll")


def test_bundled_flet_build_without_sys_frozen(monkeypatch, tmp_path):
    """Flet-сборка: exe приложения, sys.frozen отсутствует → обновление работает."""
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "iinzhener.exe"))
    zip_path = tmp_path / "updates" / "win.zip"
    zip_path.parent.mkdir(parents=True)
    _make_zip_with_exe(zip_path)

    cmd = prepare_windows_update(zip_path)
    assert cmd.name == "_update.cmd"
    script = cmd.read_text("utf-8")
    # в скрипте подменяется каталог программы (рядом с iinzhener.exe)
    assert str(tmp_path) in script
    assert "xcopy" in script


def test_update_script_restarts_with_app_cwd(monkeypatch, tmp_path):
    """Приложение перезапускается с cwd каталога программы (белый экран после
    обновления возникал, когда cmd стартовал из data/updates)."""
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "iinzhener.exe"))
    zip_path = tmp_path / "win.zip"
    _make_zip_with_exe(zip_path)

    script = prepare_windows_update(zip_path).read_text("utf-8")
    assert 'cd /d "%APP%"' in script
    assert 'start "" /D "%APP%" "%EXE%"' in script


def test_update_script_self_delete_without_cmd_error(monkeypatch, tmp_path):
    """Самоудаление трюком (goto) 2>nul — без «The batch file cannot be found»."""
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "iinzhener.exe"))
    zip_path = tmp_path / "win.zip"
    _make_zip_with_exe(zip_path)

    script = prepare_windows_update(zip_path).read_text("utf-8")
    assert '(goto) 2>nul & del "%~f0"' in script
    assert 'del "%~f0"' not in script.replace('(goto) 2>nul & del "%~f0"', "")


def test_update_script_writes_log(monkeypatch, tmp_path):
    """Ход обновления пишется в data/update.log — диагностика после факта."""
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "iinzhener.exe"))
    zip_path = tmp_path / "win.zip"
    _make_zip_with_exe(zip_path)

    script = prepare_windows_update(zip_path).read_text("utf-8")
    assert "update.log" in script
    assert "XCOPY FAILED" in script  # ошибка копирования не теряется молча


def test_pyinstaller_frozen_still_works(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "app.exe"))
    zip_path = tmp_path / "win.zip"
    _make_zip_with_exe(zip_path)
    cmd = prepare_windows_update(zip_path)
    assert cmd.exists()


def test_dev_python_run_is_refused(monkeypatch, tmp_path):
    """Запуск из исходников (python) — обновление недоступно."""
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python.exe"))
    assert _is_bundled_app() is False
    zip_path = tmp_path / "win.zip"
    _make_zip_with_exe(zip_path)
    with pytest.raises(UpdaterError, match="собранной программе"):
        prepare_windows_update(zip_path)


def test_dev_python_script_is_refused(monkeypatch):
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(sys, "executable", "C:/x/main.py")
    assert _is_bundled_app() is False


def test_bundled_python_embedded_detected(monkeypatch):
    """Погружённый Python (Flet на Windows) — exe не python*."""
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(sys, "executable", "C:/app/iinzhener.exe")
    assert _is_bundled_app() is True


def test_user_db_stripped_from_staging(monkeypatch, tmp_path):
    """База/настройки из архива обновления не должны затирать данные."""
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "iinzhener.exe"))
    zip_path = tmp_path / "win.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("iinzhener.exe", b"MZ")
        zf.writestr("data/normai.db", b"old db from build")
        zf.writestr("data/settings.json", b"{}")
    prepare_windows_update(zip_path)
    staging = zip_path.parent / "staging"
    assert (staging / "iinzhener.exe").exists()
    assert not (staging / "data" / "normai.db").exists()
    assert not (staging / "data" / "settings.json").exists()
