"""WS-сценарий настроек: открыть диалог → «Отмена» → проверить, что закрылся."""
import asyncio, msgpack, time, sys
import websockets
from flet.messaging.protocol import decode_ext_from_msgpack

REGISTER_CLIENT, PATCH, EVENT, UPDATE, INVOKE = 1, 2, 3, 4, 5

def pack(action, body):
    return b"\x00" + msgpack.packb([action, body], use_bin_type=True)

def walk(n, out):
    if isinstance(n, dict):
        if "_c" in n and "_i" in n: out.append(n)
        for v in n.values(): walk(v, out)
    elif isinstance(n, (list, tuple)):
        for v in n: walk(v, out)

def has(n, s):
    return isinstance(n, dict) and any(isinstance(v, str) and s in v for v in n.values())

def find(controls, cls=None, text=None):
    for n in controls.values():
        if cls and n.get("_c") != cls: continue
        if text and not (has(n, text) or has(n.get("props") or {}, text)): continue
        return n
    return None

async def main():
    url = "ws://localhost:8550/ws"
    if len(sys.argv) > 1: url = sys.argv[1]
    controls = {}
    t0 = time.time()
    async with websockets.connect(url, max_size=64*1024*1024) as ws:
        await ws.send(pack(REGISTER_CLIENT, {"session_id":"","page_name":"","page":{}}))
        async def collect(dur):
            end = time.time()+dur
            while time.time() < end:
                try: raw = await asyncio.wait_for(ws.recv(), timeout=max(0.1, end-time.time()))
                except asyncio.TimeoutError: break
                if not isinstance(raw, bytes) or raw[0]!=0: continue
                msg = msgpack.unpackb(raw[1:], ext_hook=decode_ext_from_msgpack, strict_map_key=False)
                nodes=[]; walk(msg[1], nodes)
                for n in nodes: controls[n["_i"]]=n
        await collect(6)
        settings = find(controls, "IconButton")  # есть tooltip, но ищем по всем IconButton
        # tooltip хранится в props — найдём тот, у кого tooltip «Настройки»
        settings = next((n for n in controls.values() if n.get("_c")=="IconButton" and has(n, "Настройки")), None)
        if not settings:
            print("[x] кнопка настроек не найдена"); return 1
        print(f"[*] открыть настройки (IconButton _i={settings['_i']})")
        await ws.send(pack(EVENT, {"target":settings["_i"], "name":"click", "data":""}))
        await collect(4)
        dlg_btn_cancel = find(controls, "Button", "Отмена")
        dlg_btn_save = find(controls, "Button", "Сохранить")
        dlg_btn_ping = find(controls, "Button", "Проверить связь")
        print(f"  диалог: Отмена={'да' if dlg_btn_cancel else 'НЕТ'}, Сохранить={'да' if dlg_btn_save else 'НЕТ'}, Пинг={'да' if dlg_btn_ping else 'НЕТ'}")
        if not dlg_btn_cancel:
            print("[x] диалог не открылся"); return 1
        # жмём «Отмена»
        t1=time.time()
        await ws.send(pack(EVENT, {"target":dlg_btn_cancel["_i"], "name":"click", "data":""}))
        await collect(4)
        print(f"  клик «Отмена» → за {time.time()-t1:.1f}с; «Сохранить» ещё виден: {'да' if find(controls,'Button','Сохранить') else 'НЕТ'}")
        # ещё раз открыть и проверить пинг (endpoint 8080 → отказ мгновенный)
        await ws.send(pack(EVENT, {"target":settings["_i"], "name":"click", "data":""}))
        await collect(3)
        ping = find(controls, "Button", "Проверить связь")
        if ping:
            t2=time.time()
            await ws.send(pack(EVENT, {"target":ping["_i"], "name":"click", "data":""}))
            await collect(6)
            line = find(controls, "Text", "LLM")
            print(f"  пинг → {time.time()-t2:.1f}с; строка: {(line.get('value') or '')[:110] if line else 'НЕТ'}")
    return 0
sys.exit(asyncio.run(main()))
