"""
app/main.py
===========
Flet-интерфейс Avtornadzor (NormAI). Десктоп / веб.

Важно: здесь НЕТ «ИИ не ответил» как финального сообщения. Любой исход
обработки запроса (`normai.rag.ask`) рендерится внятно:
  * ответ ИИ            -> текст ответа + цитаты пунктов
  * ИИ недоступен       -> причина + найденные пункты (RAG-резерв)
  * пустой/нет результатов -> подсказка что уточнить
"""
from __future__ import annotations

import os
import sys

# позволяет запускать app/main.py напрямую
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import flet as ft  # type: ignore

from normai.config import Settings, settings_path
from normai.llm.client import LLMClient
from normai.rag import ask
from normai.search import SearchBackend, demo_clauses

TITLE = "Avtornadzor — ИИ инженер (нормативный справочник)"


def build_clause_tile(clause) -> ft.Container:
    status = clause.status or "—"
    sub = f"{clause.doc} · п. {clause.number} · {status}"
    if clause.edition:
        sub += f" · ред. {clause.edition}"
    return ft.Container(
        content=ft.Column(
            [
                ft.Text(sub, size=12, weight=ft.FontWeight.BOLD, color=ft.Colors.BLUE_800),
                ft.Text(clause.text, size=13),
            ],
            spacing=4,
        ),
        padding=10,
        border=ft.border.all(1, ft.Colors.OUTLINE),
        border_radius=8,
        margin=ft.margin.only(bottom=8),
        bgcolor=ft.Colors.with_opacity(0.03, ft.Colors.BLUE),
    )


def main(page: ft.Page):
    page.title = TITLE
    try:
        page.scroll = ft.ScrollMode.AUTO
    except Exception:
        pass
    # размер окна: flet >= 1.0 использует page.window.width, 0.x — page.window_width
    try:
        page.window.width = 920
        page.window.height = 720
    except Exception:
        try:
            page.window_width = 920
            page.window_height = 720
        except Exception:
            pass

    settings = Settings.load(settings_path())

    # --- индекс поиска (демо-корпус; в проде — normai.db / FTS5) ---
    backend = SearchBackend(demo_clauses())

    query_tf = ft.TextField(
        label="Вопрос по нормам",
        hint_text="например: уклон трубопровода тепловой сети",
        multiline=False,
        expand=True,
    )
    status_text = ft.Text("", size=12, italic=True, color=ft.Colors.GREY)
    result_col = ft.Column([], spacing=6, scroll=ft.ScrollMode.AUTO, expand=True)

    llm_enabled = ft.Switch(
        label="ИИ-ответ", value=settings.llm_enabled,
        tooltip="Локальный LLM (llama-server / Ollama)",
    )
    endpoint_tf = ft.TextField(
        label="LLM endpoint", value=settings.llm_endpoint, width=320,
    )
    model_tf = ft.TextField(label="Модель", value=settings.llm_model, width=240)
    offline_sw = ft.Switch(label="Оффлайн", value=settings.offline_mode)

    def save_settings():
        settings.llm_enabled = llm_enabled.value
        settings.llm_endpoint = endpoint_tf.value
        settings.llm_model = model_tf.value
        settings.offline_mode = offline_sw.value
        settings.save(settings_path())

    def on_ask(e):
        result_col.controls.clear()
        q = query_tf.value or ""
        if not q.strip():
            status_text.value = "Введите вопрос."
            page.update()
            return

        status_text.value = "Идёт поиск по пунктам норм…"
        page.update()

        # оффлайн-режим: ИИ не трогаем, только поиск
        use_llm = llm_enabled.value and not offline_sw.value
        llm = None
        if use_llm:
            llm = LLMClient(
                endpoint=endpoint_tf.value,
                model=model_tf.value,
                timeout=settings.llm_timeout,
            )

        res = ask(q, backend, llm=llm, llm_enabled=use_llm)

        # --- рендер результата ---
        if res.has_answer:
            model_name = res.model or "локальная модель"
            status_text.value = (
                f"Ответ получен от ИИ ({model_name}, {res.elapsed:.1f} с)."
            )
            result_col.controls.append(
                ft.Container(
                    content=ft.Text(res.answer, size=15, selectable=True),
                    padding=12,
                    border_radius=10,
                    bgcolor=ft.Colors.with_opacity(0.06, ft.Colors.GREEN),
                    border=ft.border.all(1, ft.Colors.GREEN_300),
                )
            )
            if res.citations:
                result_col.controls.append(
                    ft.Text("Источники (пункты норм):", size=13, weight=ft.FontWeight.BOLD)
                )
                for c in res.citations:
                    result_col.controls.append(
                        ft.Container(
                            content=ft.Column(
                                [
                                    ft.Text(
                                        f"{c.doc} · п. {c.number} · {c.status}",
                                        size=12, weight=ft.FontWeight.BOLD,
                                        color=ft.Colors.BLUE_800,
                                    ),
                                    ft.Text(c.snippet, size=12, italic=True),
                                ],
                                spacing=3,
                            ),
                            padding=8,
                            border=ft.border.all(1, ft.Colors.OUTLINE),
                            border_radius=8,
                            margin=ft.margin.only(bottom=6),
                        )
                    )
        else:
            # fallback — НИКОГДА не просто «ИИ не ответил»
            status_text.value = "Показаны найденные пункты норм."
            result_col.controls.append(
                ft.Container(
                    content=ft.Row(
                        [
                            ft.Icon(ft.Icons.INFO_OUTLINE, color=ft.Colors.AMBER),
                            ft.Text(
                                res.reason or "ИИ недоступен — см. найденные пункты ниже.",
                                size=13, color=ft.Colors.AMBER_900, selectable=True,
                            ),
                        ],
                        wrap=True,
                    ),
                    padding=10,
                    border_radius=10,
                    bgcolor=ft.Colors.with_opacity(0.08, ft.Colors.AMBER),
                    border=ft.border.all(1, ft.Colors.AMBER),
                )
            )

        if res.clauses:
            result_col.controls.append(
                ft.Text(
                    f"Найдено пунктов: {len(res.clauses)}",
                    size=13, weight=ft.FontWeight.BOLD,
                )
            )
            for cl in res.clauses:
                result_col.controls.append(build_clause_tile(cl))
        else:
            result_col.controls.append(
                ft.Text("Пункты не найдены — уточните запрос.", size=13, italic=True)
            )

        page.update()

    ask_btn = ft.ElevatedButton("Спросить ИИ", icon=ft.Icons.SMART_TOY, on_click=on_ask)

    settings_panel = ft.ExpansionTile(
        title=ft.Text("Настройки ИИ / сети"),
        controls=[
            ft.Row([llm_enabled, offline_sw], spacing=16),
            ft.Row([endpoint_tf, model_tf], spacing=12),
            ft.ElevatedButton("Сохранить настройки", on_click=lambda e: (save_settings(), setattr(status_text, "value", "Настройки сохранены."), page.update())),
        ],
    )

    page.add(
        ft.Text(TITLE, size=20, weight=ft.FontWeight.BOLD),
        ft.Row([query_tf, ask_btn], spacing=10, vertical_alignment=ft.CrossAxisAlignment.END),
        status_text,
        ft.Divider(),
        settings_panel,
        ft.Divider(),
        result_col,
    )

    # авто-сохранение при выходе
    def on_close(e):
        save_settings()

    page.on_close = on_close


def _run(web: bool, port: int) -> None:
    """Запуск с совместимостью flet 0.x (ft.app) и flet >= 1.0 (ft.run)."""
    view = ft.AppView.WEB_BROWSER if web else ft.AppView.FLET_APP
    if hasattr(ft, "run"):  # flet >= 1.0
        kwargs = {"view": view, "port": port}
        if web:
            # слушаем на всех интерфейсах; без CDN — работает в закрытых сетях
            kwargs.update(host="0.0.0.0", no_cdn=True)
        ft.run(main, **kwargs)
    elif hasattr(ft, "app"):  # flet 0.x
        ft.app(target=main, view=view, port=port)
    else:
        raise RuntimeError("Не найдена точка входа flet (ft.app/ft.run). Проверьте версию flet.")


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--web", action="store_true", help="Запуск в браузере (web-режим)")
    ap.add_argument("--port", type=int, default=8550)
    args = ap.parse_args()
    _run(web=args.web, port=args.port)
