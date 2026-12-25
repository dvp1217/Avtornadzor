"""ИИ инженер — Flet-интерфейс локального справочника нормативов.

Запуск:
    python app/main.py            # десктопное окно
    python app/main.py --web      # веб-интерфейс (для отладки/превью)
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

import flet as ft

# чтобы импорт нормai работал и при запуске из любого каталога
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from normai import APP_TITLE, __version__, config  # noqa: E402
from normai.db import connect, stats  # noqa: E402
from normai.packs import PACKS, list_packs  # noqa: E402
from normai.rag import ask as rag_ask  # noqa: E402
from normai.search.tokenizer import extract_codes, make_snippet  # noqa: E402

STATUS_TITLES = {
    "active": ("действует", ft.Colors.GREEN),
    "cancelled": ("ОТМЕНЁН", ft.Colors.RED),
    "unknown": ("статус не проверен", ft.Colors.GREY_400),
}


def _page_width(page) -> float:
    """Ширина окна/экрана (0, если неизвестна — веб/мобайл до первого кадра)."""
    try:
        return float(getattr(page, "width", 0) or 0)
    except Exception:  # noqa: BLE001
        return 0.0


def _compact(page) -> bool:
    """Узкий экран (телефон-портрет или узкое окно): компактная вёрстка."""
    return 0 < _page_width(page) < 620


def _dialog_width(page, desired: float = 560.0) -> float:
    """Ширина диалога: желаемая, но не шире экрана минус поля."""
    w = _page_width(page)
    if w <= 0:
        return desired
    return max(260.0, min(desired, w - 24.0))

# Чипы тем (акцент — тепловые сети)
TOPIC_CHIPS: list[tuple[str | None, str]] = [
    (None, "Все нормы"),
    ("tepl_seti", "🔥 Тепловые сети"),
    ("energo", "Энергетика"),
    ("pozh", "Пожарная безопасность"),
    ("stroit", "Строительство"),
]


def _snack(page: ft.Page, text: str, ok: bool = True) -> None:
    sb = ft.SnackBar(
        content=ft.Text(text, color=ft.Colors.WHITE),
        bgcolor=ft.Colors.GREEN if ok else ft.Colors.RED_400,
    )
    try:
        page.overlay.append(sb)
        sb.open = True
        page.update()
    except Exception:  # noqa: BLE001 — запасной путь flet 1.x
        try:
            page.open(sb)
        except Exception:  # noqa: BLE001
            pass


def _contains_text(ctrl, needle: str) -> bool:
    """Рекурсивно ищет подстроку в value/content/controls дерева контролов."""
    try:
        v = getattr(ctrl, "value", None)
        if isinstance(v, str) and needle in v:
            return True
        for attr in ("content", "controls", "text", "title", "actions", "hint_text"):
            child = getattr(ctrl, attr, None)
            if child is None:
                continue
            if isinstance(child, str):
                if needle in child:
                    return True
            elif isinstance(child, (list, tuple)):
                if any(_contains_text(x, needle) for x in child):
                    return True
            elif isinstance(child, object):
                if _contains_text(child, needle):
                    return True
    except Exception:  # noqa: BLE001
        return False
    return False


def _log_note(where: str, text: str = "") -> None:
    """Информационная пометка в app_errors.log — «дошел ли обработчик вообще»."""
    try:
        import time
        from pathlib import Path

        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} NOTE {where}: {text}\n"
        for path in (config.DATA_DIR / "app_errors.log", Path.cwd() / "app_errors.log"):
            try:
                with path.open("a", encoding="utf-8") as f:
                    f.write(line)
                return
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass


def _log_error(where: str, exc: BaseException) -> None:
    """Пишет traceback в data/app_errors.log — диагностика без доступа к консоли.

    Если каталог данных недоступен — фолбэк в текущий каталог; в крайнем
    случае молчит (не должен ронять обработчик).
    """
    try:
        import time
        import traceback
        from pathlib import Path

        text = (
            f"{time.strftime('%Y-%m-%d %H:%M:%S')} {where}: {exc!r}\n"
            f"{traceback.format_exc()}\n"
        )
        for path in (config.DATA_DIR / "app_errors.log", Path.cwd() / "app_errors.log"):
            try:
                with path.open("a", encoding="utf-8") as f:
                    f.write(text)
                return
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass


def _dialog(page: ft.Page, dialog: ft.Control) -> None:
    """Показать диалог.

    Канонический путь flet 1.x — show_dialog (стек Dialogs): именно он
    корректно маршрутизирует события кнопок на desktop. Старый путь
    (overlay + open) оставлен запасным — на desktop-сборке он может
    отрисовать диалог, но не закрываться и не реагировать на клики.
    """
    try:
        page.show_dialog(dialog)
        _log_note("dialog/open", "show_dialog ok")
        return
    except Exception as exc:  # noqa: BLE001
        _log_error("dialog/open_show", exc)
    try:
        page.overlay.append(dialog)
        dialog.open = True
        dialog._in_overlay = True
        page.update()
    except Exception:  # noqa: BLE001
        pass


def _close_dialog(page: ft.Page, dialog: ft.Control) -> None:
    """Закрыть диалог: pop_dialog + страховки (никогда не бросаем)."""
    try:
        page.pop_dialog()
        _log_note("dialog/close", "pop_dialog ok")
    except Exception as exc:  # noqa: BLE001
        _log_error("dialog/close_pop", exc)
    try:
        dialog.open = False
        page.update()
    except Exception as exc:  # noqa: BLE001
        _log_error("dialog/close_open_flag", exc)
    if getattr(dialog, "_in_overlay", False):
        try:
            page.overlay.remove(dialog)
        except Exception as exc:  # noqa: BLE001
            _log_error("dialog/close_overlay_remove", exc)


class App:
    def __init__(self, page: ft.Page):
        self.page = page
        self.conn = connect()
        self.results: list = []
        self.last_query = ""
        # FilePicker «Инспектора»: регистрируется в _build_page ДО page.add.
        # Ленивое добавление в overlay из открытого диалога не синхронизируется
        # с клиентом — пользователь получал «Unknown control; FilePicker».
        self.audit_picker = None
        self._audit_text_field = None
        self._audit_after_load = None  # колбэк do_audit при открытом диалоге
        self._audit_last_report = None
        self._audit_last_name = "документ"

        # ---- виджеты ----
        self.search_field = ft.TextField(
            label="Запрос с площадки",
            hint_text=(
                "напр.: расстояние от тепловой сети до здания, глубина заложения, "
                "уклон трубопровода…"
            ),
            expand=True,
            on_submit=self.on_search,
            autofocus=True,
        )
        self.btn_search = ft.Button(
            content="Найти", icon=ft.Icons.SEARCH, on_click=self.on_search
        )
        self.ai_switch = ft.Switch(label="ИИ-ответ", value=False, on_change=self.on_toggle_ai)
        self.ai_state = ft.Text(
            "LLM выключен — режим поиска",
            size=12,
            color=ft.Colors.GREY_600,
            expand=True,
        )
        settings = config.load_settings()
        self.topic: str | None = settings.get("active_topic")
        self.offline_switch = ft.Switch(
            label="Оффлайн",
            value=bool(settings.get("offline_mode")),
            on_change=self.on_toggle_offline,
        )
        self.offline_state = ft.Text("", size=12, color=ft.Colors.GREY_600)
        self.progress = ft.ProgressBar(visible=False, height=4)
        self.results_col = ft.Column(
            spacing=10,
            expand=True,
            controls=[
                ft.Container(
                    padding=20,
                    content=ft.Column(
                        [
                            ft.Text(
                                "Здесь появятся найденные пункты норм.",
                                size=14,
                                color=ft.Colors.GREY_600,
                            ),
                            ft.Text(
                                "Введите запрос с площадки и нажмите «Найти» — "
                                "например: расстояние от тепловой сети до здания, "
                                "уклон трубопровода.",
                                size=13,
                                color=ft.Colors.GREY_500,
                            ),
                        ],
                        spacing=6,
                    ),
                )
            ],
        )
        self.stats_line = ft.Text("", size=12, color=ft.Colors.GREY_600)
        self.answer_card = ft.Container(visible=False)
        self.stop_btn = ft.Button(
            content="Стоп",
            icon=ft.Icons.STOP_CIRCLE,
            visible=False,
            on_click=self.on_stop_answer,
        )
        self._llm_client = None
        self._ai_task = None
        self._user_stopped = False
        self.update_banner = ft.Container(visible=False)
        self.topic_buttons: dict = {}

        self._build_page()

    # ------------------------------------------------------------------ UI
    def _build_page(self) -> None:
        page = self.page
        page.title = f"{APP_TITLE} — нормы на площадке"
        page.padding = 0
        page.theme_mode = ft.ThemeMode.LIGHT
        page.bgcolor = ft.Colors.WHITE
        try:
            page.window.width = 1100
            page.window.height = 780
            page.window.min_width = 380
            page.window.min_height = 600
        except Exception:  # noqa: BLE001 — веб/мобайл
            pass

        top = ft.Container(
            bgcolor=ft.Colors.BLUE_700,
            padding=ft.Padding.symmetric(vertical=14, horizontal=18),
            content=ft.Row(
                [
                    ft.Icon(ft.Icons.GAVEL, color=ft.Colors.WHITE, size=26),
                    ft.Text(
                        APP_TITLE,
                        size=13 if _compact(page) else 20,
                        weight=ft.FontWeight.BOLD,
                        color=ft.Colors.WHITE,
                        # многоточие вместо разрыва слова на узких экранах
                        overflow=ft.TextOverflow.ELLIPSIS,
                        tooltip=APP_TITLE,
                        expand=True,
                    ),
                    ft.Text(
                        f"v{__version__}",
                        size=12,
                        color=ft.Colors.BLUE_100,
                        # на телефоне версия видна в диалоге настроек
                        visible=not _compact(page),
                    ),
                    ft.IconButton(
                        icon=ft.Icons.SYNC,
                        icon_color=ft.Colors.WHITE,
                        tooltip="Автообновление: версия + статусы базы",
                        on_click=self.on_update_data,
                    ),
                    ft.IconButton(
                        icon=ft.Icons.FACT_CHECK,
                        icon_color=ft.Colors.WHITE,
                        tooltip="Проверить документ на недействующие нормы",
                        on_click=self.on_inspector,
                    ),
                    ft.IconButton(
                        icon=ft.Icons.SETTINGS,
                        icon_color=ft.Colors.WHITE,
                        tooltip="Настройки",
                        on_click=self.on_settings,
                    ),
                ],
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        search_row = ft.Row(
            [self.search_field, self.btn_search],
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        # ВАЖНО: без wrap=True и без Container(expand=True) — Expanded внутри
        # Wrap недопустим в Flutter: на desktop раскладка падала и серый
        # «ошибочный» блок закрывал всё ниже (чипы, область результатов).
        # Узкий экран: переключатели в одну строку, статус-текст — своей
        # строкой на всю ширину (иначе зажимался в колонку 4 строки).
        if _compact(page):
            controls_row = ft.Column(
                [
                    ft.Row(
                        [self.ai_switch, self.offline_switch],
                        spacing=28,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    self.ai_state,
                    self.offline_state,
                ],
                spacing=4,
            )
        else:
            controls_row = ft.Row(
                [
                    self.ai_switch,
                    self.ai_state,
                    self.offline_switch,
                    self.offline_state,
                ],
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )

        # чипы тематических пакетов (акцент — тепловые сети)
        chips = []
        for name, label in TOPIC_CHIPS:
            btn = ft.Button(
                content=label,
                on_click=lambda e, n=name: self.on_topic(n),
                style=ft.ButtonStyle(
                    bgcolor=ft.Colors.BLUE_50,
                    color=ft.Colors.BLUE_700,
                    padding=ft.Padding.symmetric(vertical=6, horizontal=12),
                ),
            )
            self.topic_buttons[name] = btn
            chips.append(btn)
        topics_row = ft.Row(chips, wrap=True, spacing=8)

        self.banner = ft.Container(
            visible=False,
            bgcolor=ft.Colors.AMBER_100,
            padding=12,
            border_radius=8,
            content=ft.Text("", size=13, color=ft.Colors.AMBER_900),
        )

        self.update_banner = ft.Container(
            visible=False,
            bgcolor=ft.Colors.BLUE_50,
            padding=12,
            border_radius=8,
            content=ft.Row(
                [
                    ft.Icon(ft.Icons.SYSTEM_UPDATE, color=ft.Colors.BLUE_800),
                    ft.Text("", size=13, color=ft.Colors.BLUE_900, expand=True),
                ],
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        body = ft.Column(
            [
                ft.Container(
                    padding=ft.Padding.symmetric(vertical=16, horizontal=18),
                    content=ft.Column(
                        [
                            search_row,
                            controls_row,
                            topics_row,
                            self.progress,
                            self.stop_btn,
                            self.update_banner,
                            self.banner,
                            self.answer_card,
                        ],
                        spacing=10,
                    ),
                ),
                ft.Divider(height=1),
                ft.Container(
                    content=self.results_col,
                    expand=True,
                    bgcolor=ft.Colors.WHITE,
                    padding=ft.Padding.symmetric(vertical=4, horizontal=14),
                ),
            ],
            expand=True,
            spacing=0,
        )

        footer = ft.Container(
            padding=ft.Padding.symmetric(vertical=10, horizontal=18),
            bgcolor=ft.Colors.GREY_100,
            content=ft.Column(
                [
                    self.stats_line,
                    ft.Text(
                        "Справочный характер: перед применением сверьтесь "
                        "с официальной действующей редакцией документа.",
                        size=11,
                        color=ft.Colors.GREY_600,
                    ),
                ],
                spacing=2,
            ),
        )

        # FilePicker — Service (flet 1.x): при создании в контексте страницы
        # он САМ регистрируется (page._services.register_service) и уходит
        # клиенту вместе с первой страницей. В page.overlay его класть НЕЛЬЗЯ:
        # клиент пытается смонтировать сервис как виджет и показывает красный
        # баннер «Unknown control; FilePicker».
        self.audit_picker = ft.FilePicker(on_result=self._audit_pick_result)
        try:
            registered = any(
                s is self.audit_picker for s in page._services._services
            )
        except Exception:  # noqa: BLE001 — тестовый/stub-каталог страницы
            registered = True
        if not registered:
            page._services.register_service(self.audit_picker)
        page.add(
            ft.Column(
                [top, body, footer],
                expand=True,
                spacing=0,
            )
        )
        # Всё после page.add — под защитой: исключение здесь молча ломало
        # страницу (клиент переставал рисовать и реагировать на клики).
        try:
            self._apply_topic_style()
            self._update_offline_state()
            self.refresh_stats()
            self.show_hint()
            _log_note(
                "startup",
                f"v{__version__} data_dir={config.DATA_DIR} "
                f"placeholder_ok={_contains_text(self.results_col, 'Здесь появятся')} "
                f"results_controls={len(self.results_col.controls)}",
            )
            # автообновление: фоновая проверка новой версии при запуске
            if config.load_settings().get("auto_update_check", True):
                import threading

                threading.Thread(target=self._version_check_bg, daemon=True).start()
        except Exception as exc:  # noqa: BLE001
            _log_error("build_post_add", exc)

    # ------------------------------------------------------------- helpers
    def refresh_stats(self) -> None:
        s = stats(self.conn)
        self.stats_line.value = (
            f"В базе: {s['documents']} док., {s['clauses']:,} пунктов "
            f"(проверено статусов: {s['active']})"
        ).replace(",", " ")
        self.page.update()

    def show_hint(self) -> None:
        s = stats(self.conn)
        if s["documents"] == 0:
            self.banner.visible = True
            self.banner.bgcolor = ft.Colors.AMBER_100
            self.banner.content.color = ft.Colors.AMBER_900
            self.banner.content.value = (
                "База пуста. Загрузите пакет тепловых сетей:\n"
                "python -m normai.cli pack-import tepl_seti\n"
                "или корпус: python -m normai.cli import-md data/corpus/norm-md-db/data"
            )
            self.page.update()

    def render_hits(self, hits: list, query: str) -> None:
        self.results_col.controls.clear()
        if not hits:
            self.results_col.controls.append(
                ft.Container(
                    padding=20,
                    content=ft.Row(
                        [
                            ft.Icon(ft.Icons.SEARCH_OFF, color=ft.Colors.GREY_400),
                            ft.Text(
                                "Ничего не найдено. Проверьте запрос или загрузите корпус.",
                                color=ft.Colors.GREY_600,
                            ),
                        ]
                    ),
                )
            )
            self.page.update()
            return
        for h in hits:
            self.results_col.controls.append(self._hit_card(h, query))
        self.page.update()

    def _hit_card(self, h, query: str) -> ft.Control:
        status_text, status_color = STATUS_TITLES.get(
            h.doc_status, STATUS_TITLES["unknown"]
        )
        snippet, _ = make_snippet(h.text, query)
        card = ft.Card(
            elevation=1,
            content=ft.Container(
                padding=14,
                on_click=lambda e, hit=h: self.on_open_hit(hit),
                content=ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Container(
                                    padding=ft.Padding.symmetric(vertical=2, horizontal=8),
                                    border_radius=12,
                                    bgcolor=ft.Colors.BLUE_50,
                                    content=ft.Text(
                                        h.doc_code,
                                        size=13,
                                        weight=ft.FontWeight.BOLD,
                                        color=ft.Colors.BLUE_700,
                                    ),
                                ),
                                ft.Container(
                                    padding=ft.Padding.symmetric(vertical=2, horizontal=8),
                                    border_radius=12,
                                    bgcolor=ft.Colors.GREY_100,
                                    content=ft.Text(
                                        status_text,
                                        size=12,
                                        color=status_color,
                                        weight=ft.FontWeight.W_600,
                                    ),
                                ),
                                ft.Container(expand=True),
                                ft.Text(
                                    f"п. {h.path}",
                                    size=13,
                                    weight=ft.FontWeight.BOLD,
                                    color=ft.Colors.BLUE_800,
                                ),
                            ],
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        ft.Text(
                            h.doc_title,
                            size=13,
                            color=ft.Colors.GREY_800,
                            max_lines=2,
                            overflow=ft.TextOverflow.ELLIPSIS,
                        ),
                        ft.Text(snippet, size=13.5, color=ft.Colors.BLACK),
                    ],
                    spacing=8,
                ),
            ),
        )
        return card

    # ------------------------------------------------------------ actions
    async def on_search(self, _e=None) -> None:
        # Enter присылает текст запроса в event.data; клик — читаем поле
        # (Dart синхронизирует .value на каждой клавише; на всякий случай — оба).
        raw = getattr(_e, "data", None) if _e is not None else None
        query = str(raw or self.search_field.value or "").strip()
        if not query:
            _snack(
                self.page,
                "Введите запрос — например: расстояние от тепловой сети до здания",
                ok=False,
            )
            return
        self.last_query = query
        topic = self.topic
        _log_note("search", f"query={query[:80]!r} ai={bool(self.ai_switch.value)}")
        # ---- 1) локальный FTS: миллисекунды, карточки сразу на экране ----
        try:
            self.progress.visible = True
            self.stats_line.value = "Ищу…"
            self.page.update()
            result = rag_ask(self.conn, query, 12, False, topic=topic)
            _log_note("search/local", f"hits={len(result.hits)}")
            self.render_hits(result.hits, query)
            _log_note("search/render_hits", "ok")
            _snack(self.page, f"Найдено пунктов: {len(result.hits)}", ok=True)
        except Exception as exc:  # noqa: BLE001
            _log_error("on_search/local", exc)
            _snack(self.page, f"Ошибка поиска: {exc}", ok=False)
            try:
                self._show_answer_error(
                    f"Ошибка поиска: {exc} — подробности в data/app_errors.log"
                )
            except Exception:  # noqa: BLE001
                pass
            self.progress.visible = False
            try:
                self.refresh_stats()
            except Exception:  # noqa: BLE001
                pass
            return
        # ---- 2) ответ ИИ (если включён): карточки уже видны, ждём отдельно ----
        if bool(self.ai_switch.value):
            from normai.llm.client import LlmClient

            self._user_stopped = False
            client = LlmClient()
            self._llm_client = client
            # потолок ожидания — чуть больше суммарных лимитов всех попыток
            s = config.load_settings()
            try:
                total = float(s.get("llm_timeout_sec") or 120)
                attempts = max(1, min(4, int(s.get("llm_attempts") or 2)))
            except (TypeError, ValueError):
                total, attempts = 120.0, 2
            outer = attempts * total + 30
            self.stop_btn.visible = True
            self.stats_line.value = "Готовлю ответ ИИ…"
            self.page.update()
            task = asyncio.ensure_future(
                asyncio.to_thread(
                    lambda: rag_ask(
                        self.conn, query, 12, True, topic=topic, client=client
                    )
                )
            )
            self._ai_task = task
            task.add_done_callback(self._ai_task_done)
            try:
                llm = await asyncio.wait_for(asyncio.shield(task), timeout=outer)
            except asyncio.TimeoutError:
                client.cancel()
                _log_error("on_search/llm", TimeoutError(f"LLM timeout {outer:.0f}s"))
                llm = result
                llm.error = (
                    f"ИИ не ответил за {outer:.0f} с — показан результат поиска "
                    "без ответа ИИ"
                )
            except asyncio.CancelledError:
                client.cancel()
                llm = result
                if self._user_stopped:
                    llm.aborted = True
                    llm.error = "ИИ-ответ остановлен — показаны найденные пункты"
                else:
                    # Задача обработчика отменена (закрытие сессии и т.п.):
                    # карточки уже на экране — фиксируем в лог и выходим.
                    _log_error("on_search/llm", asyncio.CancelledError())
                    llm.error = "поиск прерван — показан результат без ответа ИИ"
            except Exception as exc:  # noqa: BLE001
                _log_error("on_search/llm", exc)
                llm = result
                llm.error = f"ИИ недоступен: {exc}"
            finally:
                self.stop_btn.visible = False
                self._ai_task = None
            _log_note(
                "search/llm",
                f"answer={bool(getattr(llm, 'answer', None))} "
                f"error={bool(getattr(llm, 'error', None))} "
                f"mode={getattr(llm, 'mode', '?')}",
            )
            try:
                self.render_answer(llm)
                _log_note("search/render_answer", "ok")
            except Exception as exc:  # noqa: BLE001
                _log_error("on_search/render", exc)
        else:
            try:
                self.render_answer(result)
            except Exception as exc:  # noqa: BLE001
                _log_error("on_search/render", exc)
        self.progress.visible = False
        try:
            self.refresh_stats()
        except Exception:  # noqa: BLE001
            try:
                self.page.update()
            except Exception:  # noqa: BLE001
                pass

    def _show_answer_error(self, text: str) -> None:
        """Постоянная карточка ошибки (снекбар живёт 4 секунды — мало)."""
        self.answer_card.visible = True
        self.answer_card.bgcolor = ft.Colors.RED_50
        self.answer_card.border_radius = 10
        self.answer_card.padding = 14
        self.answer_card.content = ft.Row(
            [
                ft.Icon(ft.Icons.ERROR, color=ft.Colors.RED_700),
                ft.Text(text, size=13, color=ft.Colors.RED_900, expand=True),
            ],
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self.page.update()

    @staticmethod
    def _soft_title(error: str) -> str:
        """Заголовок карточки деградации — по конкретной причине,
        а не общее «ИИ не ответил»."""
        low = (error or "").lower()
        if "не запущен" in low or "отклонено" in low or "не установлен" in low:
            return "ИИ-сервер не запущен"
        if (
            "не ответила вовремя" in low
            or "замолчала" in low
            or "время ожидания" in low
            or "не ответил за" in low
        ):
            return "ИИ не успел ответить (таймаут)"
        if "пустой ответ" in low:
            return "ИИ вернул пустой ответ"
        if "http" in low:
            return "ИИ-сервер вернул ошибку"
        if "оффлайн" in low:
            return "Оффлайн-режим"
        if "остановлен" in low:
            return "Остановлено"
        return "ИИ не ответил"

    def _show_answer_soft(self, text: str, title: str = "ИИ не ответил") -> None:
        """Мягкая карточка-деградация: ИИ не ответил/остановлен — это не ошибка."""
        self.answer_card.visible = True
        self.answer_card.bgcolor = ft.Colors.AMBER_50
        self.answer_card.border_radius = 10
        self.answer_card.padding = 14
        self.answer_card.content = ft.Column(
            [
                ft.Row(
                    [
                        ft.Icon(
                            ft.Icons.WARNING_AMBER_ROUNDED,
                            color=ft.Colors.AMBER_800,
                        ),
                        ft.Text(
                            title,
                            weight=ft.FontWeight.BOLD,
                            color=ft.Colors.AMBER_900,
                        ),
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Text(text, size=13, color=ft.Colors.BROWN_900),
                ft.Row([self._retry_button()], spacing=8),
            ],
            spacing=10,
        )
        self.page.update()

    def _retry_button(self) -> ft.Button:
        return ft.Button(
            content="Повторить",
            icon=ft.Icons.REFRESH,
            on_click=self.on_retry_ai,
        )

    def _ai_task_done(self, task) -> None:
        """Поглощаем результат/ошибку фоновой задачи ИИ (без шума GC)."""
        try:
            if not task.cancelled():
                task.exception()
        except Exception:  # noqa: BLE001
            pass

    async def on_stop_answer(self, _e=None) -> None:
        """«Стоп»: прерываем генерацию ответа ИИ; пункты поиска уже на экране."""
        self._user_stopped = True
        client = self._llm_client
        if client is not None:
            client.cancel()
        task = self._ai_task
        if task is not None and not task.done():
            task.cancel()
        self.stop_btn.visible = False
        self.stats_line.value = "Останавливаю…"
        try:
            self.page.update()
        except Exception:  # noqa: BLE001
            pass

    async def on_retry_ai(self, _e=None) -> None:
        """«Повторить»: заново ищем и запрашиваем ответ ИИ по последнему запросу."""
        query = getattr(self, "last_query", "") or ""
        if not query:
            return
        self.search_field.value = query
        await self.on_search()

    def render_answer(self, result) -> None:
        if getattr(result, "aborted", False) and not result.answer:
            self._show_answer_soft(
                "Остановлено — ниже показаны найденные пункты без ответа ИИ.",
                title="Остановлено",
            )
            return
        if not result.answer:
            if result.error:
                # ИИ-ответ включён, но не пришёл — пункты найдены, покажем
                # причину ПОСТОЯННО, а не снекбаром на 4 секунды.
                self._show_answer_soft(
                    f"{result.error} "
                    "— ниже показаны найденные пункты без ответа ИИ.",
                    title=self._soft_title(result.error),
                )
            else:
                self.answer_card.visible = False
                self.page.update()
            return
        if getattr(result, "fallback", False):
            # ИИ завис/недоступен: собраны найденные положения НТД без ИИ
            self._show_answer_soft(
                result.answer, title=self._soft_title(result.error or "")
            )
            return
        chips = ft.Row(
            [
                ft.Container(
                    padding=ft.Padding.symmetric(vertical=2, horizontal=8),
                    border_radius=12,
                    bgcolor=ft.Colors.GREEN_50,
                    content=ft.Text(
                        f"{h.doc_code}, п. {h.path}",
                        size=12,
                        color=ft.Colors.GREEN_900,
                    ),
                )
                for h in result.hits[:5]
            ],
            wrap=True,
            spacing=6,
        )
        self.answer_card.visible = True
        self.answer_card.bgcolor = ft.Colors.GREEN_50
        self.answer_card.border_radius = 10
        self.answer_card.padding = 14
        self.answer_card.content = ft.Column(
            [
                ft.Row(
                    [
                        ft.Icon(ft.Icons.SMART_TOY, color=ft.Colors.GREEN_800),
                        ft.Text(
                            "Ответ ИИ (только по найденным пунктам)",
                            weight=ft.FontWeight.BOLD,
                            color=ft.Colors.GREEN_900,
                        ),
                    ]
                ),
                ft.Text(result.answer, size=14),
                chips,
            ],
            spacing=10,
        )
        # анти-выдумывание: ссылки на пункты, которых нет во фрагментах
        bad_cites = getattr(result, "bad_citations", None)
        if bad_cites:
            self.answer_card.content.controls.append(
                ft.Container(
                    content=ft.Row(
                        [
                            ft.Icon(
                                ft.Icons.WARNING_AMBER_ROUNDED,
                                color=ft.Colors.AMBER_800,
                            ),
                            ft.Text(
                                "В ответе есть ссылки на пункты, которых нет "
                                "среди найденных фрагментов: "
                                + ", ".join(bad_cites)
                                + ". Возможная ошибка модели — сверяйте с "
                                "текстами пунктов ниже или нажмите «Повторить».",
                                size=12,
                                color=ft.Colors.AMBER_900,
                                expand=True,
                            ),
                        ],
                        wrap=True,
                    ),
                    padding=8,
                    border_radius=8,
                    bgcolor=ft.Colors.AMBER_50,
                    border=ft.border.all(1, ft.Colors.AMBER),
                )
            )
        llm_note = getattr(result, "llm_note", "")
        if llm_note:
            self.answer_card.content.controls.append(
                ft.Text(llm_note, size=12, color=ft.Colors.GREY_700, selectable=True)
            )
        if result.error:
            self.answer_card.content.controls.append(
                ft.Text(f"⚠ {result.error}", size=12, color=ft.Colors.RED_700)
            )
            self.answer_card.content.controls.append(
                ft.Row([self._retry_button()], spacing=8)
            )
        self.page.update()

    def on_open_hit(self, h) -> None:
        status_text, status_color = STATUS_TITLES.get(
            h.doc_status, STATUS_TITLES["unknown"]
        )
        dlg = ft.AlertDialog(
            title=ft.Row(
                [
                    ft.Text(h.doc_code, weight=ft.FontWeight.BOLD),
                    ft.Container(
                        padding=ft.Padding.symmetric(vertical=2, horizontal=8),
                        border_radius=12,
                        bgcolor=ft.Colors.GREY_100,
                        content=ft.Text(status_text, size=12, color=status_color),
                    ),
                ]
            ),
            content=ft.Container(
                width=_dialog_width(self.page, 640),
                content=ft.Column(
                    [
                        ft.Text(h.doc_title, size=13, color=ft.Colors.GREY_700),
                        ft.Text(
                            f"Пункт {h.path}"
                            + (f" — {h.heading}" if h.heading else ""),
                            size=13,
                            weight=ft.FontWeight.W_600,
                            color=ft.Colors.BLUE_800,
                        ),
                        ft.Text(h.text, size=14),
                    ],
                    spacing=10,
                    scroll=ft.ScrollMode.AUTO,
                ),
            ),
        )
        dlg.actions = [
            ft.Button(
                content="Проверить статус",
                icon=ft.Icons.REFRESH,
                on_click=lambda e, c=h.doc_code: self.on_check_status(c, dlg),
            ),
            ft.Button(
                content="Закрыть",
                on_click=lambda e: _close_dialog(self.page, dlg),
            ),
        ]
        _dialog(self.page, dlg)

    async def on_check_status(self, code: str, dlg) -> None:
        _close_dialog(self.page, dlg)
        self.progress.visible = True
        _snack(self.page, f"Проверяем статус {code} в реестрах…")
        try:
            from normai.status import check_status

            try:
                result = await asyncio.wait_for(
                    asyncio.to_thread(check_status, code), timeout=60
                )
            except asyncio.TimeoutError:
                _log_error("on_check_status", TimeoutError("status timeout 60s"))
                _snack(self.page, "Проверка статуса зависла — попробуйте позже", ok=False)
                return
            if not result["results"]:
                msg = f"{code}: в реестрах не найдено"
                if result.get("error"):
                    msg += f" ({result['error']})"
                _snack(self.page, msg, ok=False)
                return
            # сохраняем первый статус в локальную базу
            from normai.db import set_document_status

            row = self.conn.execute(
                "SELECT id FROM documents WHERE code = ?", (code,)
            ).fetchone()
            first = result["results"][0]
            if row:
                set_document_status(
                    self.conn, row["id"], first["status"], first["source"],
                    result["checked_at"],
                )
            marks = ", ".join(
                f"{r['code']}: {r['status_label']} ({r['source']})"
                for r in result["results"][:3]
            )
            _snack(self.page, marks)
            self.refresh_stats()
            if self.last_query:
                await self.on_search()
        except Exception as exc:  # noqa: BLE001
            _snack(self.page, f"Ошибка проверки: {exc}", ok=False)
        finally:
            self.progress.visible = False
            self.page.update()

    def on_toggle_ai(self, _e) -> None:
        settings = config.load_settings()
        settings["llm_enabled"] = bool(self.ai_switch.value)
        config.save_settings(settings)
        if self.ai_switch.value:
            self.ai_state.value = f"LLM: {settings['llm_base_url']} ({settings['llm_model']})"
            self.ai_state.color = ft.Colors.GREEN_800
        else:
            self.ai_state.value = "LLM выключен — режим поиска"
            self.ai_state.color = ft.Colors.GREY_600
        self.page.update()

    # ------------------------------------------------------------ оффлайн
    def on_toggle_offline(self, _e) -> None:
        settings = config.load_settings()
        settings["offline_mode"] = bool(self.offline_switch.value)
        config.save_settings(settings)
        self._update_offline_state()
        if settings["offline_mode"]:
            self.banner.visible = True
            self.banner.bgcolor = ft.Colors.BLUE_50
            self.banner.content.value = (
                "Оффлайн-режим: работаем на локальной базе. Отключены загрузка "
                "документов, проверка статусов и внешний LLM "
                "(локальный 127.0.0.1 продолжает работать)."
            )
            self.banner.content.color = ft.Colors.BLUE_900
        else:
            self.banner.visible = False
            self.show_hint()
        self.page.update()

    def _update_offline_state(self) -> None:
        if self.offline_switch.value:
            self.offline_state.value = "🌐 оффлайн — локальная база"
            self.offline_state.color = ft.Colors.BLUE_800
        else:
            self.offline_state.value = ""
            self.offline_state.color = ft.Colors.GREY_600

    # --------------------------------------------------------------- темы
    async def on_topic(self, name: str | None) -> None:
        self.topic = name
        settings = config.load_settings()
        settings["active_topic"] = name
        config.save_settings(settings)
        self._apply_topic_style()
        self.page.update()
        if (self.search_field.value or "").strip():
            await self.on_search()

    def _apply_topic_style(self) -> None:
        for key, btn in self.topic_buttons.items():
            active = key == self.topic
            btn.style = ft.ButtonStyle(
                bgcolor=ft.Colors.BLUE_700 if active else ft.Colors.BLUE_50,
                color=ft.Colors.WHITE if active else ft.Colors.BLUE_700,
                padding=ft.Padding.symmetric(vertical=6, horizontal=12),
            )

    # ------------------------------------------------------- автообновление
    def _swap_db(self, tmp) -> None:
        """Подменяет normai.db скачанным файлом: бэкап, чистка WAL, reconnect."""
        import os
        import shutil

        db_path = config.DATA_DIR / "normai.db"
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001
            pass
        backup = db_path.with_name(db_path.name + ".bak")
        try:
            shutil.copy2(db_path, backup)
        except OSError:  # noqa: BLE001
            pass
        for suffix in ("-wal", "-shm"):
            try:
                db_path.with_name(db_path.name + suffix).unlink(missing_ok=True)
            except OSError:  # noqa: BLE001
                pass
        os.replace(tmp, db_path)
        self.conn = connect()

    def _version_check_bg(self) -> None:
        """Фоновая проверка при запуске: новая версия ИЛИ новая база данных."""
        from normai.updater import check_app_version, check_db_update

        msg = None
        url = None
        can_install = False
        try:
            v = check_app_version()
        except Exception:  # noqa: BLE001
            v = {"update_available": False}
        if v.get("update_available"):
            msg = f"Доступна новая версия {v['latest']} (установлена {v['current']})"
            url = v.get("url")
            can_install = bool(v.get("asset_url"))
        else:
            # содержимое (БД) обновляется без замены программы — кнопкой ниже
            try:
                db = check_db_update()
            except Exception:  # noqa: BLE001
                db = {}
            if db.get("update_available"):
                msg = (
                    "Доступна новая база данных — нажмите «Обновить базу» "
                    "(в настройках или в шапке)"
                )
                repo = config.load_settings().get("update_repo") or "dvp1217/Avtornadzor"
                url = f"https://github.com/{repo}/releases"
        if not msg:
            return
        # Тихая установка обновления (настройка «устанавливать обновления
        # автоматически», выключена по умолчанию): Windows, есть ассет.
        if (
            can_install
            and config.load_settings().get("auto_install_updates", False)
            and not config.load_settings().get("offline_mode", False)
        ):
            self._auto_install_bg()
            return
        try:
            row = self.update_banner.content
            row.controls = [
                ft.Icon(ft.Icons.SYSTEM_UPDATE, color=ft.Colors.BLUE_800),
                ft.Text(msg, size=13, color=ft.Colors.BLUE_900, expand=True),
            ]
            if can_install:
                row.controls.append(
                    ft.Button(
                        content="Обновить",
                        icon=ft.Icons.SYSTEM_UPDATE_ALT,
                        on_click=self.on_install_update,
                    )
                )
            if url:
                row.controls.append(
                    ft.Button(
                        content="Открыть",
                        icon=ft.Icons.LINK,
                        url=url,
                        on_click=None,
                    )
                )
            self.update_banner.visible = True
            self.page.update()
        except Exception:  # noqa: BLE001
            pass

    async def on_install_update(self, _e=None) -> None:
        """Скачать и установить новую версию программы из релиза GitHub.

        Windows: скачивается архив, программа закрывается, скрипт подменяет
        файлы и перезапускает её. Android: скачивается APK, установку
        подтверждает пользователь.
        """
        import sys

        if self.offline_switch.value:
            _snack(self.page, "Оффлайн-режим: обновление недоступно", ok=False)
            return
        self.progress.visible = True
        self.stats_line.value = "Проверяю обновление…"
        self.page.update()
        try:
            from normai.updater import (
                check_app_version,
                download_app_update,
                prepare_windows_update,
            )

            v = await asyncio.to_thread(check_app_version)
            if not v.get("update_available") or not v.get("asset_url"):
                _snack(self.page, "Обновление не требуется или ассет недоступен", ok=False)
                return
            if sys.platform != "win32":
                # Android: скачать APK и открыть его для установки
                self.page.launch_url(v["asset_url"])
                _snack(
                    self.page,
                    f"Скачивается {v.get('asset_name') or 'APK'} — откройте "
                    "файл и подтвердите установку. Настройки сохранятся.",
                    ok=True,
                )
                return
            self.stats_line.value = "Скачиваю обновление…"
            self.page.update()
            zip_path = await asyncio.to_thread(
                download_app_update,
                v["asset_url"],
                v.get("asset_size"),
                None,
                600.0,
                lambda m: self._set_status(m),
            )
            self.stats_line.value = "Устанавливаю…"
            self.page.update()
            cmd = await asyncio.to_thread(prepare_windows_update, zip_path)
            import subprocess

            # CREATE_NO_WINDOW: чёрное окно cmd при обновлении не показываем
            subprocess.Popen(
                ["cmd", "/c", str(cmd)], creationflags=0x08000000
            )
            _snack(self.page, "Обновление устанавливается — программа перезапустится")
            await asyncio.sleep(1.5)
            self.stats_line.value = ""
            os._exit(0)  # noqa: PLW1509 — скрипт обновления ждёт завершения
        except Exception as exc:  # noqa: BLE001
            _log_error("on_install_update", exc)
            _snack(self.page, f"Обновление не удалось: {exc}", ok=False)
        finally:
            self.progress.visible = False
            try:
                self.page.update()
            except Exception:  # noqa: BLE001
                pass

    def _set_status(self, text: str) -> None:
        """Строка состояния из фонового потока (скачивание обновления)."""
        try:
            self.stats_line.value = text
            self.page.update()
        except Exception:  # noqa: BLE001
            pass

    def _auto_install_bg(self) -> None:
        """Тихая установка обновления (вызывается из фонового потока проверки).

        Скачивает сборку, готовит сценарий замены и запускает его; показывает
        баннер и завершает программу — сценарий подменяет файлы и
        перезапускает. При любом сбое остаётся обычный баннер с кнопкой
        «Обновить» (выполняется до его показа).
        """
        import os as _os
        import time as _time

        try:
            from normai.updater import auto_install_app_update

            res = auto_install_app_update(
                progress=lambda m: self._set_status(m),
            )
        except Exception as exc:  # noqa: BLE001
            _log_error("auto_install", exc)
            return
        if res.get("action") != "installed":
            if res.get("error"):
                _log_error("auto_install", RuntimeError(res["error"]))
            return
        try:
            row = self.update_banner.content
            row.controls = [
                ft.Icon(ft.Icons.SYSTEM_UPDATE, color=ft.Colors.BLUE_800),
                ft.Text(
                    f"Обновление до {res['version']} устанавливается — "
                    "программа сейчас перезапустится. Настройки сохранятся.",
                    size=13,
                    color=ft.Colors.BLUE_900,
                    expand=True,
                ),
            ]
            self.update_banner.visible = True
            self.page.update()
        except Exception:  # noqa: BLE001
            pass
        _time.sleep(4)
        _os._exit(0)  # noqa: PLW1509 — сценарий обновления ждёт завершения

    async def _update_from_settings(self, dlg) -> None:
        try:
            _close_dialog(self.page, dlg)
        except Exception:  # noqa: BLE001
            pass
        await self.on_update_data()

    async def on_update_data(self, _e=None) -> None:
        """Автообновление базы: версия + перепроверка статусов документов."""
        if self.offline_switch.value:
            _snack(self.page, "Оффлайн-режим: обновление недоступно", ok=False)
            return
        self.progress.visible = True
        _snack(self.page, "Обновление базы запущено…")
        messages: list[str] = []
        try:
            from normai.updater import (
                check_db_update,
                download_db_update,
                update_data,
            )

            # 1) содержимое: свежая normai.db из последнего релиза —
            #    обновление без перекачки всей программы
            info = await asyncio.to_thread(check_db_update)
            if info.get("update_available") and info.get("url"):
                tmp = await asyncio.to_thread(download_db_update, info["url"])
                self._swap_db(tmp)
                _snack(
                    self.page,
                    "База данных обновлена из релиза "
                    f"({(info.get('updated_at') or '')[:10]}) — программа не менялась",
                )
                self.refresh_stats()
                if self.last_query:
                    await self.on_search()
                return

            # 2) привычный поток: версия приложения + статусы документов
            try:
                report = await asyncio.wait_for(
                    asyncio.to_thread(update_data, self.conn, messages.append),
                    timeout=300,
                )
            except asyncio.TimeoutError:
                _log_error("on_update_data", TimeoutError("update timeout 300s"))
                _snack(self.page, "Обновление базы зависло — попробуйте позже", ok=False)
                return
            v = report["version"]
            st = report["statuses"]
            if v.get("update_available"):
                _snack(
                    self.page,
                    f"Новая версия {v['latest']}! Статусы: "
                    f"обновлено {st['updated']} из {st['checked']}",
                )
                self._version_check_bg()
            elif st.get("error"):
                _snack(self.page, f"Статусы не обновлены: {st['error']}", ok=False)
            else:
                _snack(
                    self.page,
                    f"База обновлена: проверено {st['checked']}, "
                    f"обновлено {st['updated']}. Версия {v['current']} — актуальна.",
                )
            self.refresh_stats()
            if self.last_query:
                await self.on_search()
        except Exception as exc:  # noqa: BLE001
            _snack(self.page, f"Ошибка обновления: {exc}", ok=False)
        finally:
            self.progress.visible = False
            self.page.update()

    def on_clear(self, _e=None) -> None:
        self.search_field.value = ""
        self.results_col.controls.clear()
        self.answer_card.visible = False
        self.show_hint()
        self.page.update()

    # ------------------------------------------------------- инспектор норм
    @staticmethod
    def _audit_row(ref, on_online_check) -> ft.Control:
        """Строка отчёта: точка-статус, обозначение, название/контекст, кнопка."""
        label, color = {
            "active": ("действует", ft.Colors.GREEN_600),
            "cancelled": ("ОТМЕНЁН", ft.Colors.RED_600),
            "unknown": ("статус не проверен", ft.Colors.GREY_600),
            "not_in_db": ("нет в базе", ft.Colors.AMBER_700),
        }[ref.status]
        need_check = ref.status in ("unknown", "not_in_db")
        col = ft.Column(
            [
                ft.Row(
                    [
                        ft.Text(ref.code, weight=ft.FontWeight.BOLD),
                        ft.Text(label, size=12, color=color, weight=ft.FontWeight.BOLD),
                    ],
                    spacing=8,
                ),
                ft.Text(
                    ref.title or ref.context or "—",
                    size=12,
                    color=ft.Colors.GREY_700,
                    max_lines=2,
                ),
            ],
            spacing=2,
            expand=True,
        )
        row_controls: list = [
            ft.Container(width=9, height=9, bgcolor=color, border_radius=5),
            col,
        ]
        if need_check:
            row_controls.append(
                ft.TextButton(
                    content="Проверить в реестрах",
                    on_click=lambda e, code=ref.code: on_online_check(code),
                )
            )
        return ft.Row(row_controls, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    async def _pick_audit_file(self, _e=None) -> None:
        """«Загрузить файл…»: нативный диалог через FilePicker-сервис.

        В flet 1.x pick_files — async и ВОЗВРАЩАЕТ файлы напрямую
        (FilePickerResultEvent при этом не эмитится). Синхронный вызов
        создавал coroutine, который никто не запускал, — поэтому кнопка
        «ничего не делала». with_data=True — на Android путь файла может
        быть недоступен, содержимое приходит байтами.
        """
        try:
            files = await self.audit_picker.pick_files(
                dialog_title="Выберите документ (txt/md)",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["txt", "md"],
                allow_multiple=False,
                with_data=True,
            )
            if not files:
                return  # пользователь отменил выбор
            f = files[0]
            if f.bytes is not None:
                content = f.bytes.decode("utf-8", errors="ignore")
            elif f.path:
                with open(f.path, encoding="utf-8", errors="ignore") as fh:
                    content = fh.read()
            else:
                _log_error(
                    "inspector/pick",
                    RuntimeError("ни bytes, ни path не возвращены"),
                )
                _snack(
                    self.page,
                    "Файл не прочитан — вставьте текст в поле вручную",
                    ok=False,
                )
                return
            if self._audit_text_field is not None:
                self._audit_text_field.value = content[:200000]
            self._audit_last_name = f.name or "документ"
            self.page.update()
            if self._audit_after_load is not None:
                self._audit_after_load()
        except Exception as exc:  # noqa: BLE001
            _log_error("inspector/pick_files", exc)
            _snack(
                self.page,
                "Диалог файлов недоступен — вставьте текст в поле вручную",
                ok=False,
            )

    def _audit_pick_result(self, e) -> None:
        """Результат FilePicker: файл → текстовое поле → автоматическая проверка."""
        try:
            f = (e.files or [None])[0]
            if not f or not f.path:
                return
            with open(f.path, encoding="utf-8", errors="ignore") as fh:
                content = fh.read()
            if self._audit_text_field is not None:
                self._audit_text_field.value = content[:200000]
            self._audit_last_name = f.name or "документ"
            self.page.update()
            if self._audit_after_load is not None:
                self._audit_after_load()
        except Exception as exc:  # noqa: BLE001
            _log_error("inspector/pick", exc)
            _snack(self.page, "Не удалось прочитать файл", ok=False)

    def on_inspector(self, _e=None) -> None:
        """«Инспектор»: проверка документа/чек-листа на недействующие нормы."""
        text_field = ft.TextField(
            label="Текст документа (чек-лист, письмо, раздел ПД)",
            hint_text="Вставьте текст или загрузите файл .txt / .md",
            multiline=True,
            min_lines=5,
            max_lines=9,
        )
        summary_text = ft.Text("", size=13, weight=ft.FontWeight.BOLD, visible=False)
        result_col = ft.Column(
            [], spacing=10, scroll=ft.ScrollMode.AUTO, height=300, visible=False
        )
        self._audit_text_field = text_field
        self._audit_last_report = None
        self._audit_last_name = "документ"

        def rerun(_e=None):
            do_audit(refresh_only=True)

        async def check_online(code: str) -> None:
            _snack(self.page, f"Проверяем {code} в реестрах…")
            try:
                from normai.status import check_status
                from normai.db import set_document_status, upsert_document

                result = await asyncio.wait_for(
                    asyncio.to_thread(check_status, code), timeout=60
                )
                first = (result.get("results") or [None])[0]
                if not first:
                    msg = f"{code}: в реестрах не найдено"
                    if result.get("error"):
                        msg += f" ({result['error']})"
                    _snack(self.page, msg, ok=False)
                    return
                row = self.conn.execute(
                    "SELECT id FROM documents WHERE code = ?", (code,)
                ).fetchone()
                doc_id = (
                    row["id"]
                    if row
                    else upsert_document(
                        self.conn,
                        {
                            "code": code,
                            "code_key": code.lower(),
                            "title": code,
                            "kind": "other",
                            "status": first["status"],
                            "status_source": first["source"],
                            "status_checked": result["checked_at"],
                            "source": "inspector",
                        },
                    )
                )
                set_document_status(
                    self.conn, doc_id, first["status"], first["source"],
                    result["checked_at"],
                )
                _snack(
                    self.page,
                    f"{code}: {first['status_label']} ({first['source']})",
                    ok=first["status"] == "active",
                )
                rerun()
            except Exception as exc:  # noqa: BLE001
                _log_error("inspector/check_online", exc)
                _snack(self.page, f"Проверка не удалась: {exc}", ok=False)

        def do_audit(_e=None, refresh_only: bool = False) -> None:
            content = text_field.value or ""
            if not content.strip():
                if not refresh_only:
                    _snack(self.page, "Вставьте текст или загрузите файл", ok=False)
                return
            from normai.inspector import audit_document

            self._audit_last_report = audit_document(self.conn, content)
            c = self._audit_last_report.counts
            summary_text.value = (
                f"Ссылок на НТД: {len(self._audit_last_report.refs)} · "
                f"действуют: {c.get('active', 0)} · ОТМЕНЁН: {c.get('cancelled', 0)} · "
                f"не проверено: {c.get('unknown', 0)} · нет в базе: {c.get('not_in_db', 0)}"
            )
            summary_text.visible = True
            refs = self._audit_last_report.refs
            if not refs:
                result_col.controls = [
                    ft.Text(
                        "Ссылки на нормативные документы не найдены.",
                        size=13, color=ft.Colors.GREY_700,
                    )
                ]
            else:
                refs_sorted = sorted(refs, key=lambda r: r.status != "active")
                result_col.controls = [
                    self._audit_row(r, lambda code: check_online(code))
                    for r in refs_sorted
                ]
            result_col.visible = True
            try:
                self.page.update()
            except Exception:  # noqa: BLE001
                dlg.update()

        # Файл, выбранный в диалоге, обрабатывает метод _audit_pick_result —
        # он пишет текст в поле и запускает проверку через _audit_after_load.
        self._audit_after_load = do_audit

        def save_report(_e=None) -> None:
            if self._audit_last_report is None:
                _snack(self.page, "Сначала выполните проверку", ok=False)
                return
            from normai.inspector import build_report_text

            name = time.strftime("audit_%Y%m%d_%H%M%S.md")
            path = config.DATA_DIR / name
            path.write_text(
                build_report_text(self._audit_last_report, self._audit_last_name),
                encoding="utf-8",
            )
            _snack(self.page, f"Отчёт сохранён: {path}", ok=True)

        dlg = ft.AlertDialog(
            title=ft.Text("Проверка документа на недействующие нормы"),
            content=ft.Container(
                width=_dialog_width(self.page, 680),
                content=ft.Column(
                    [
                        ft.Text(
                            "Вставьте текст (или загрузите .txt/.md) — программа найдёт "
                            "все ссылки на СП, ГОСТ, СНиП и покажет их статус из базы.",
                            size=13,
                            color=ft.Colors.GREY_700,
                        ),
                        text_field,
                        ft.Row(
                            [
                                ft.Button(
                                    content="Проверить",
                                    icon=ft.Icons.PLAY_ARROW,
                                    on_click=do_audit,
                                ),
                                ft.Button(
                                    content="Загрузить файл…",
                                    icon=ft.Icons.UPLOAD_FILE,
                                    on_click=lambda e: self._pick_audit_file(),
                                ),
                                ft.Button(
                                    content="Сохранить отчёт",
                                    icon=ft.Icons.SAVE,
                                    on_click=save_report,
                                ),
                            ],
                            wrap=True,
                        ),
                        summary_text,
                        result_col,
                    ],
                    spacing=12,
                    tight=True,
                ),
            ),
            actions=[
                ft.Button(content="Закрыть", on_click=lambda e: _close_dialog(self.page, dlg)),
            ],
        )
        try:
            _dialog(self.page, dlg)
        except Exception as exc:  # noqa: BLE001
            _log_error("on_inspector", exc)

    def on_settings(self, _e) -> None:
        settings = config.load_settings()
        self.url_field = ft.TextField(
            label="LLM endpoint (OpenAI-совместимый)",
            value=settings["llm_base_url"],
        )
        self.model_field = ft.TextField(
            label="Модель", value=settings["llm_model"]
        )
        self.status_switch = ft.Switch(
            label="Онлайн-проверка статусов",
            value=settings.get("status_check_enabled", True),
        )
        self.auto_update_switch = ft.Switch(
            label="Проверять обновления при запуске",
            value=settings.get("auto_update_check", True),
        )
        self.auto_install_switch = ft.Switch(
            label="Устанавливать обновления автоматически",
            value=settings.get("auto_install_updates", False),
        )
        dlg = ft.AlertDialog(
            title=ft.Text("Настройки"),
            content=ft.Container(
                width=_dialog_width(self.page, 560),
                content=ft.Column(
                    [
                        ft.Text(
                            "ИИ-ответ работает через локальный LLM: "
                            "llama-server (llama.cpp), Ollama, LM Studio. "
                            "На телефоне укажите endpoint своего сервера.",
                            size=13,
                            color=ft.Colors.GREY_700,
                        ),
                        self.url_field,
                        self.model_field,
                        self.status_switch,
                        ft.Text(
                            "Сверка статусов в реестрах protect.gost.ru и ФЦС",
                            size=11,
                            color=ft.Colors.GREY_600,
                        ),
                        self.auto_update_switch,
                        ft.Text(
                            "Новая версия программы и базы проверяется при старте",
                            size=11,
                            color=ft.Colors.GREY_600,
                        ),
                        self.auto_install_switch,
                        ft.Text(
                            "Только Windows: после выхода программа сама заменит "
                            "файлы и перезапустится",
                            size=11,
                            color=ft.Colors.GREY_600,
                        ),
                        ft.Divider(height=1),
                        ft.Row(
                            [
                                ft.Button(
                                    content="Проверить обновления",
                                    icon=ft.Icons.SYSTEM_UPDATE,
                                    on_click=lambda e: self.on_check_version(dlg),
                                ),
                                ft.Button(
                                    content="Обновить базу",
                                    icon=ft.Icons.SYNC,
                                    on_click=lambda e: self._update_from_settings(dlg),
                                ),
                            ],
                            wrap=True,
                        ),
                    ],
                    spacing=8,
                    scroll=ft.ScrollMode.AUTO,
                ),
            ),
        )
        dlg.actions = [
            ft.Button(
                content="Проверить связь с LLM",
                icon=ft.Icons.LINK,
                on_click=lambda e: self.on_ping_llm(dlg),
            ),
            ft.Button(
                content="Сохранить",
                icon=ft.Icons.CHECK_CIRCLE,
                on_click=lambda e: self.on_save_settings(dlg),
            ),
            ft.Button(
                content="Отмена",
                on_click=lambda e: _close_dialog(self.page, dlg),
            ),
        ]
        try:
            _dialog(self.page, dlg)
        except Exception as exc:  # noqa: BLE001
            _log_error("on_settings", exc)
            _snack(self.page, f"Ошибка настроек: {exc}", ok=False)

    async def on_check_version(self, dlg=None) -> None:
        """Ручная проверка новой версии приложения."""
        if dlg is not None:
            try:
                _close_dialog(self.page, dlg)
            except Exception:  # noqa: BLE001
                pass
        self.progress.visible = True
        self.page.update()
        try:
            from normai.updater import check_app_version

            v = await asyncio.to_thread(check_app_version)
            if v["error"]:
                _snack(self.page, f"Проверка недоступна: {v['error']}", ok=False)
            elif v["update_available"]:
                self._version_check_bg()
                self._show_update_dialog(v)
            else:
                _snack(self.page, f"Версия {v['current']} — последняя.")
        except Exception as exc:  # noqa: BLE001
            _snack(self.page, f"Ошибка: {exc}", ok=False)
        finally:
            self.progress.visible = False
            self.page.update()

    def _show_update_dialog(self, v: dict) -> None:
        """Диалог новой версии: обновить сейчас, открыть страницу или позже."""
        what = (
            f"Будет скачан файл {v['asset_name']}."
            if v.get("asset_name")
            else ""
        )
        dlg = ft.AlertDialog(
            title=ft.Text(f"Доступна версия {v['latest']}"),
            content=ft.Text(
                f"Установлена {v['current']}. {what} "
                "Настройки и база данных сохранятся."
            ),
        )
        dlg.actions = [
            ft.Button(
                content="Обновить сейчас",
                icon=ft.Icons.SYSTEM_UPDATE,
                on_click=lambda e: self._install_from_dialog(dlg),
            ),
            ft.Button(
                content="Открыть страницу",
                icon=ft.Icons.LINK,
                url=v.get("url"),
            ),
            ft.Button(
                content="Позже",
                on_click=lambda e: _close_dialog(self.page, dlg),
            ),
        ]
        _dialog(self.page, dlg)

    async def _install_from_dialog(self, dlg) -> None:
        try:
            _close_dialog(self.page, dlg)
        except Exception:  # noqa: BLE001
            pass
        await self.on_install_update()

    async def on_ping_llm(self, dlg) -> None:
        from normai.llm.client import LlmClient

        self.progress.visible = True
        self.page.update()
        client = LlmClient(
            base_url=self.url_field.value, model=self.model_field.value
        )
        ok, msg = await asyncio.to_thread(client.ping)
        self.progress.visible = False
        _snack(self.page, ("✔ " if ok else "✘ ") + msg, ok=ok)

    def on_save_settings(self, dlg) -> None:
        settings = config.load_settings()
        settings["llm_base_url"] = self.url_field.value.strip()
        settings["llm_model"] = self.model_field.value.strip()
        settings["status_check_enabled"] = bool(self.status_switch.value)
        settings["auto_update_check"] = bool(self.auto_update_switch.value)
        settings["auto_install_updates"] = bool(self.auto_install_switch.value)
        config.save_settings(settings)
        _close_dialog(self.page, dlg)
        _snack(self.page, "Настройки сохранены")
        self.on_toggle_ai(None)


def main(page: ft.Page) -> None:
    try:
        App(page)
    except Exception as exc:  # noqa: BLE001
        _log_error("main/build", exc)
        raise


def run() -> None:
    """Запуск приложения (общий для скрипта и собранной версии)."""
    web = "--web" in sys.argv or os.environ.get("NORMAI_WEB") == "1"
    port = int(os.environ.get("NORMAI_PORT", "8550"))
    if web:
        ft.run(
            main,
            view=ft.AppView.WEB_BROWSER,
            host="0.0.0.0",
            port=port,
            no_cdn=True,
        )
    else:
        ft.run(main)


if __name__ == "__main__":
    run()
