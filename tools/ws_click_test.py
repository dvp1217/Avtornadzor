"""Скрипт-пациент: подключается к flet-превью по WebSocket (протокол msgpack),
ставит текст в поле запроса, жмёт кнопку «Найти» и печатает, что пришло
в ответ (патчи/ошибки). Локальная диагностика, в релиз не входит.

Запуск: .venv/bin/python tools/ws_click_test.py [ws_url]
"""

from __future__ import annotations

import asyncio
import sys
import time

import msgpack
import websockets

from flet.messaging.protocol import decode_ext_from_msgpack

REGISTER_CLIENT = 1
PATCH_CONTROL = 2
CONTROL_EVENT = 3
UPDATE_CONTROL_PROPS = 4
INVOKE_METHOD = 5
SESSION_CRASHED = 6

ACTION_NAMES = {
    REGISTER_CLIENT: "REGISTER_CLIENT",
    PATCH_CONTROL: "PATCH_CONTROL",
    CONTROL_EVENT: "CONTROL_EVENT",
    UPDATE_CONTROL_PROPS: "UPDATE_CONTROL_PROPS",
    INVOKE_METHOD: "INVOKE_METHOD",
    SESSION_CRASHED: "SESSION_CRASHED",
}


def pack(action: int, body) -> bytes:
    return b"\x00" + msgpack.packb([action, body])


def walk_controls(node, out: list) -> None:
    if isinstance(node, dict):
        if "_c" in node and "_i" in node:
            out.append(node)
        for v in node.values():
            walk_controls(v, out)
    elif isinstance(node, (list, tuple)):
        for v in node:
            walk_controls(v, out)


def contains_str(node, s: str) -> bool:
    if isinstance(node, str):
        return node == s
    if isinstance(node, dict):
        return any(contains_str(v, s) for v in node.values())
    if isinstance(node, (list, tuple)):
        return any(contains_str(v, s) for v in node)
    return False


async def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else "ws://localhost:8550/ws"
    controls: dict[int, dict] = {}
    register_error = ""
    crashed = None

    async with websockets.connect(url, max_size=64 * 1024 * 1024) as ws:
        await ws.send(
            pack(REGISTER_CLIENT, {"session_id": "", "page_name": "", "page": {}})
        )
        print(f"[*] подключился к {url}, жду страницу...")

        deadline = time.time() + 20
        btn = tf = None
        while time.time() < deadline and not (btn and tf):
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=5)
            except asyncio.TimeoutError:
                break
            if not isinstance(raw, bytes) or not raw or raw[0] != 0:
                continue
            msg = msgpack.unpackb(raw[1:], ext_hook=decode_ext_from_msgpack, strict_map_key=False)
            action, body = msg[0], msg[1]
            if action == REGISTER_CLIENT:
                register_error = getattr(body, "error", "") or (
                    body.get("error", "") if isinstance(body, dict) else ""
                )
                print(f"[*] register, error={register_error!r}")
            if action == SESSION_CRASHED:
                crashed = body
                print(f"[!] SESSION_CRASHED: {body}")
            nodes: list = []
            walk_controls(body, nodes)
            for n in nodes:
                controls[n["_i"]] = n
            btn = next(
                (
                    n
                    for n in controls.values()
                    if n.get("_c") == "Button" and contains_str(n, "Найти")
                ),
                None,
            )
            tf = next(
                (n for n in controls.values() if n.get("_c") == "TextField"),
                None,
            )

        if not btn or not tf:
            print(
                f"[x] не нашёл кнопку/поле: Button={bool(btn)} TextField={bool(tf)}, "
                f"контроллов={len(controls)}"
            )
            return 2

        print(f"[*] TextField _i={tf['_i']}, Button _i={btn['_i']}")

        # режим --llm: включаем тумблер «ИИ-ответ» (LLM недоступен → ждём карточку ошибки)
        if "--llm" in sys.argv:
            sw = next(
                (
                    n
                    for n in controls.values()
                    if n.get("_c") == "Switch" and contains_str(n, "ИИ-ответ")
                ),
                None,
            )
            if sw:
                await ws.send(
                    pack(
                        UPDATE_CONTROL_PROPS,
                        {"id": sw["_i"], "props": {"value": True}},
                    )
                )
                await asyncio.sleep(0.3)
                print(f"[*] ИИ-ответ включён (Switch _i={sw['_i']})")
            else:
                print("[x] тумблер «ИИ-ответ» не найден")

        # 1) ввод запроса (как это сделал бы клиент)
        if "--empty" not in sys.argv:
            await ws.send(
                pack(
                    UPDATE_CONTROL_PROPS,
                    {
                        "id": tf["_i"],
                        "props": {"value": "глубина заложения тепловой сети"},
                    },
                )
            )
            await asyncio.sleep(0.4)
        else:
            print("[*] режим --empty: кликаю БЕЗ текста в поле")

        # 2) клик по «Найти»
        await ws.send(
            pack(CONTROL_EVENT, {"target": btn["_i"], "name": "click", "data": None})
        )
        print("[*] отправил click, собираю ответ 6 сек...")

        got: list[str] = []
        end = time.time() + 6
        while time.time() < end:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=end - time.time())
            except asyncio.TimeoutError:
                break
            if not isinstance(raw, bytes) or not raw or raw[0] != 0:
                continue
            msg = msgpack.unpackb(raw[1:], ext_hook=decode_ext_from_msgpack, strict_map_key=False)
            action, body = msg[0], msg[1]
            name = ACTION_NAMES.get(action, str(action))
            if action == SESSION_CRASHED:
                crashed = body
                got.append(f"SESSION_CRASHED: {body}")
                continue
            nodes = []
            walk_controls(body, nodes)
            for n in nodes:
                controls[n["_i"]] = n
            # краткая сводка: что изменилось
            summary = describe(action, body, nodes)
            got.append(summary)

        print("---- ответы сервера ----")
        if not got:
            print("ПУСТО: сервер не прислал НИКАКОГО сообщения после клика")
        for line in got[:40]:
            print(" ", line)

        if crashed:
            print("---- упавшая сессия ----")
            print(crashed)
            return 1

        # итог: появились ли карточки результатов / статус
        stats = next(
            (
                n
                for n in controls.values()
                if n.get("_c") == "Text"
                and isinstance(n.get("value"), str)
                and "Найдено" in n.get("value", "")
            ),
            None,
        )
        empty = next(
            (
                n
                for n in controls.values()
                if contains_str(n, "Ничего не найдено")
            ),
            None,
        )
        print("---- вердикт ----")
        print("статистика:", stats.get("value") if stats else "нет")
        print("пусто-состояние:", "ДА" if empty else "нет")
        hits_cards = sum(
            1
            for n in controls.values()
            if n.get("_c") == "Text"
            and isinstance(n.get("value"), str)
            and n["value"].startswith("СП ")
        )
        print("карточки-хиты (СП *):", hits_cards)
        llm_err = next(
            (
                n.get("value")
                for n in controls.values()
                if n.get("_c") == "Text"
                and isinstance(n.get("value"), str)
                and ("ИИ не ответил" in n["value"] or "LLM недоступен" in n["value"]
                     or "Ошибка поиска" in n["value"])
            ),
            None,
        )
        print("карточка-ошибка ИИ:", (llm_err or "нет")[:120])
    return 0


def describe(action: int, body, nodes: list) -> str:
    name = ACTION_NAMES.get(action, str(action))
    bits = [name]
    interesting = []
    for n in nodes:
        cls = n.get("_c")
        if cls in ("ProgressBar",) and "visible" in n:
            interesting.append(f"ProgressBar.visible={n['visible']}")
        if cls == "Text" and isinstance(n.get("value"), str) and n["value"]:
            v = n["value"]
            if len(v) < 90:
                interesting.append(f"Text({v!r})")
        if cls == "SnackBar":
            interesting.append("SnackBar!")
        if cls == "Container" and n.get("visible") is False:
            interesting.append("Container(hidden)")
    if interesting:
        bits.append("; ".join(interesting[:6]))
    else:
        bits.append(f"узлов={len(nodes)}")
    return " ".join(bits)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
