"""Smoke-тест UI: прогоняет построение интерфейса и все обработчики
на поддельной странице (MagicMock), ловя несовместимости с API Flet."""

from unittest.mock import MagicMock

import pytest

from normai.rag import RagResult
from tests.conftest import FIXTURES


@pytest.fixture()
def app(tmp_path, monkeypatch):
    import os

    monkeypatch.setenv("NORMAI_DATA", str(tmp_path))
    # перечитываем конфиг под тестовым каталогом
    import importlib

    import normai.config as cfg

    importlib.reload(cfg)

    from app import main as app_main

    importlib.reload(app_main)
    page = MagicMock()
    application = app_main.App(page)
    application.page = page
    return application, page


def test_build_page(app):
    application, page = app
    assert page.add.called
    assert application.stats_line.value.startswith("В базе")


def test_search_flow_without_llm(app):
    from normai.ingest.markdown_doc import import_markdown_file

    application, page = app
    import_markdown_file(application.conn, FIXTURES / "sample_norm.md")
    application.search_field.value = "расстояние от ЛЭП до жилого здания"

    import asyncio

    asyncio.run(application.on_search())
    assert application.results_col.controls, "результаты не отрисованы"
    # карточка результата строится без исключений
    hit = application.results[0] if application.results else None
    assert hit is not None or application.results_col.controls


def test_hit_card_and_dialog(app):
    from normai.ingest.markdown_doc import import_markdown_file
    from normai.search.hybrid import search

    application, page = app
    import_markdown_file(application.conn, FIXTURES / "sample_norm.md")
    hits = search(application.conn, "расстояние")
    assert hits
    card = application._hit_card(hits[0], "расстояние")
    assert card is not None
    application.on_open_hit(hits[0])  # открывает AlertDialog
    # канонический путь flet 1.x (show_dialog), overlay — запасной
    assert page.show_dialog.called


def test_answer_render(app):
    application, page = app
    result = RagResult(query="тест", hits=[], answer="Ответ: 3 м (СП 99, п. 2.1)", llm_used=True)
    application.render_answer(result)
    assert application.answer_card.visible


def test_answer_render_fallback(app):
    """ИИ завис → мягкая карточка с фолбэк-ответом и кнопкой «Повторить»."""
    application, page = app
    result = RagResult(
        query="тест",
        hits=[],
        answer="**ИИ сейчас не отвечает.** Ниже — найденные положения НТД.",
        fallback=True,
    )
    application.render_answer(result)
    assert application.answer_card.visible
    assert application.answer_card.content is not None


def test_answer_render_stopped(app):
    """Кнопка «Стоп» → карточка «Остановлено», а не зависшая генерация."""
    application, page = app
    result = RagResult(query="тест", hits=[], aborted=True, error="остановлен")
    application.render_answer(result)
    assert application.answer_card.visible


def test_stop_button_handler(app):
    application, page = app

    class _Stub:
        cancelled = False

        def cancel(self):
            self.cancelled = True

    stub = _Stub()
    application._llm_client = stub
    import asyncio

    asyncio.run(application.on_stop_answer())
    assert stub.cancelled
    assert application._user_stopped


def test_update_dialog_and_offline_install(app):
    """Диалог новой версии рисуется; в оффлайне установка блокируется."""
    application, page = app
    v = {
        "latest": "9.9.9",
        "current": "1.0.10",
        "url": "https://github.com/x/y/releases/tag/v9.9.9",
        "asset_name": "iinzhener-v9.9.9-windows-x64.zip",
        "update_available": True,
    }
    application._show_update_dialog(v)
    assert page.show_dialog.called

    application.offline_switch.value = True
    import asyncio

    asyncio.run(application.on_install_update())
    assert application.progress.visible is False


def test_settings_dialog(app):
    application, page = app
    application.on_settings(None)
    assert page.show_dialog.called


def test_dialog_fallback_overlay(app):
    """Если show_dialog недоступен — диалог идёт через overlay + open."""
    application, page = app
    page.show_dialog.side_effect = AttributeError("no show_dialog")
    application.on_settings(None)
    assert page.overlay.append.called
    import app.main as app_main

    dlg = page.overlay.append.call_args[0][0]
    app_main._close_dialog(page, dlg)  # закрытие не должно бросать


def test_audit_picker_is_service_not_overlay():
    """v1.6.1: FilePicker — Service; в overlay ему не место (Unknown control)."""
    import inspect

    from app import main as app_main

    src = inspect.getsource(app_main.App._build_page)
    assert "overlay.append(self.audit_picker)" not in src
    assert "register_service" in src
    # в flet 1.x pick_files — async: обработчик обязан его awaited-ить
    assert inspect.iscoroutinefunction(app_main.App._pick_audit_file)
    pick_src = inspect.getsource(app_main.App._pick_audit_file)
    assert "await self.audit_picker.pick_files" in pick_src


def test_pick_audit_file_loads_content_and_runs_audit(app):
    """Файл из диалога попадает в поле и запускает проверку."""
    import asyncio

    application, page = app
    application.on_inspector()
    assert application._audit_text_field is not None
    called = []
    application._audit_after_load = lambda: called.append(1)

    class FakeFile:
        bytes = "СП 124.13330.2012, п. 9.6: расстояние до здания".encode("utf-8")
        path = None  # Android: путь может быть недоступен
        name = "checklist.txt"

    async def fake_pick_files(**kwargs):
        assert kwargs.get("with_data") is True
        return [FakeFile()]

    application.audit_picker = MagicMock()
    application.audit_picker.pick_files = fake_pick_files

    asyncio.run(application._pick_audit_file())
    assert "СП 124.13330.2012" in application._audit_text_field.value
    assert application._audit_last_name == "checklist.txt"
    assert called, "автопроверка после загрузки файла не запустилась"


def test_pick_audit_file_cancelled(app):
    """Отмена диалога не трогает поле и не запускает проверку."""
    import asyncio

    application, page = app
    application.on_inspector()
    called = []
    application._audit_after_load = lambda: called.append(1)

    async def fake_pick_files(**kwargs):
        return []

    application.audit_picker = MagicMock()
    application.audit_picker.pick_files = fake_pick_files

    asyncio.run(application._pick_audit_file())
    assert not called
    assert application._audit_last_name == "документ"
