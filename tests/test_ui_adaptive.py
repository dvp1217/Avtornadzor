"""Адаптивная вёрстка: пороги компактного режима и ширина диалогов.

На телефоне/узком окне (<620 px) интерфейс перестраивается: заголовок
усекается многоточием (без разрыва слова посреди слова), статус-текст ИИ
уходит на отдельную строку, диалоги не шире экрана.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.main import _compact, _dialog_width, _page_width


def _p(w):
    return SimpleNamespace(width=w)


def test_page_width_safe_on_none():
    assert _page_width(None) == 0.0
    assert _page_width(SimpleNamespace()) == 0.0  # атрибута нет
    assert _page_width(_p(500)) == 500.0


def test_compact_threshold():
    assert _compact(_p(360)) is True   # телефон-портрет
    assert _compact(_p(619)) is True   # граница
    assert _compact(_p(620)) is False  # начиная отсюда — обычная вёрстка
    assert _compact(_p(1100)) is False
    assert _compact(None) is False     # ширина неизвестна → обычная вёрстка
    assert _compact(_p(0)) is False


def test_dialog_width_clamps_to_screen():
    assert _dialog_width(_p(1200), 560) == 560      # экран шире — как задумано
    assert _dialog_width(_p(400), 560) == 376       # 400 - 24
    assert _dialog_width(_p(300), 680) == 276       # минимум 260, экран 300-24
    assert _dialog_width(_p(700), 680) == 676       # 700 - 24


def test_dialog_width_min_floor():
    assert _dialog_width(_p(280), 560) == 260       # не уже 260
    assert _dialog_width(None, 680) == 680          # ширина неизвестна → desired
