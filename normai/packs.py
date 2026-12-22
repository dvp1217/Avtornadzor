"""Тематические пакеты нормативной документации.

Пакет = подборка документов одной темы (коды, названия, ссылки на
источники). Используется для:
  * фильтра/буста поиска по теме (чипы в интерфейсе);
  * импорта локального корпуса ``corpus/<name>/``;
  * списка документов для дозагрузки при автообновлении базы.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

PACKS: dict[str, dict] = {
    "tepl_seti": {
        "title": "Тепловые сети",
        "description": "Проектирование тепловых сетей: прокладка, расстояния, схемы, тепловые пункты",
        "docs": [
            {"code": "СП 124.13330.2012", "title": "Тепловые сети (актуализированная редакция СНиП 41-02-2003)", "status": "active",
             "url": "https://meganorm.ru/mega_doc/norm_update_01052025/normy/0/sp_124_13330_2012_svod_pravil_teplovye_seti.html"},
            {"code": "СНиП 2.04.07-86*", "title": "Тепловые сети (отменён с 01.09.2003)", "status": "cancelled",
             "url": "https://meganorm.ru/mega_doc/norm/normy/0/snip_20407-86_teplovye_seti.html"},
            {"code": "СНиП 41-02-2003", "title": "Тепловые сети (отменён, заменён СП 124.13330.2012)", "status": "cancelled",
             "url": "https://meganorm.ru/mega_doc/norm/normy/0/snip_41-02-2003_teplovye_seti_prinyaty_postanovleniem.html"},
            {"code": "СП 61.13330.2012", "title": "Тепловая изоляция оборудования и трубопроводов", "status": "active",
             "url": "https://docs.cntd.ru/document/1200091050"},
            {"code": "СП 60.13330.2016", "title": "Отопление, вентиляция и кондиционирование зданий", "status": "active",
             "url": "https://docs.cntd.ru/document/1200108926"},
            {"code": "СП 73.13330.2016", "title": "Внутренние санитарно-технические системы зданий", "status": "active",
             "url": "https://docs.cntd.ru/document/1200098589"},
            {"code": "СП 265.1325800.2016", "title": "Коллекторы коммуникационные. Правила проектирования и строительства", "status": "active",
             "url": "https://meganorm.ru/mega_doc/norm/pravila/0/sp_265_1325800_2016_svod_pravil_kollektory_kommunikatsionnye.html"},
            {"code": "ГОСТ 30732-2020", "title": "Трубопроводы стальные с пенополиуретановой изоляцией. Технические условия", "status": "active",
             "url": "https://docs.cntd.ru/document/1200124994"},
        ],
    },
    "energo": {
        "title": "Энергетика",
        "description": "Электроустановки, ПУЭ, электробезопасность — для тепловых пунктов и насосных",
        "docs": [
            {"code": "ПУЭ 7", "title": "Правила устройства электроустановок, 7-е издание", "status": "active",
             "url": "https://meganorm.ru/mega_doc/PUE/pue/0/spravochnaya_informatsiya_pravila_ustroystva.html"},
            {"code": "СП 256.1325800.2016", "title": "Электроустановки низковольтные. Правила проектирования", "status": "active",
             "url": "https://docs.cntd.ru/document/1200096573"},
            {"code": "СП 368.1325800.2017", "title": "Электроустановки высокого и низкого напряжения. Правила проектирования", "status": "active",
             "url": "https://docs.cntd.ru/document/1200103062"},
            {"code": "ГОСТ Р 50571.5.54-2013", "title": "Электроустановки зданий. Защита от поражения электрическим током", "status": "active",
             "url": "https://docs.cntd.ru/document/1200074145"},
        ],
    },
    "pozh": {
        "title": "Пожарная безопасность",
        "description": "123-ФЗ, СП по пожарной безопасности — для площадки и проекта",
        "docs": [
            {"code": "123-ФЗ", "title": "Технический регламент о требованиях пожарной безопасности", "status": "active",
             "url": "http://www.pravo.gov.ru"},
            {"code": "СП 2.13130.2020", "title": "Системы противопожарной защиты. Обеспечение огнестойкости объектов защиты", "status": "active",
             "url": "https://docs.cntd.ru/document/1200113306"},
            {"code": "СП 5.13130.2019", "title": "Системы противопожарной защиты. Установки пожарной сигнализации и пожаротушения автоматические", "status": "active",
             "url": "https://docs.cntd.ru/document/1200111248"},
        ],
    },
    "stroit": {
        "title": "Строительство",
        "description": "Основные СП и ГОСТ общестроительного профиля",
        "docs": [
            {"code": "384-ФЗ", "title": "Технический регламент о безопасности зданий и сооружений", "status": "active",
             "url": "http://www.pravo.gov.ru"},
            {"code": "СП 22.13330.2016", "title": "Основания зданий и сооружений", "status": "active",
             "url": "https://docs.cntd.ru/document/1200097647"},
            {"code": "СП 70.13330.2012", "title": "Несущие и ограждающие конструкции", "status": "active",
             "url": "https://docs.cntd.ru/document/1200092280"},
            {"code": "СП 48.13330.2019", "title": "Организация строительства", "status": "active",
             "url": "https://docs.cntd.ru/document/1200112691"},
        ],
    },
}


def list_packs() -> list[dict]:
    return [
        {"name": name, "title": p["title"], "description": p["description"], "docs": len(p["docs"])}
        for name, p in PACKS.items()
    ]


def get_pack(name: str) -> Optional[dict]:
    return PACKS.get(name)


def pack_codes(name: str) -> list[str]:
    pack = PACKS.get(name)
    if not pack:
        return []
    return [d["code"] for d in pack["docs"]]


def register_pack_docs(conn: sqlite3.Connection, name: str) -> dict:
    """Регистрирует документы пакета в БД (только отсутствующие!).

    Не трогает уже импортированные документы, чтобы не потерять пункты.
    """
    pack = PACKS.get(name)
    if not pack:
        raise ValueError(f"неизвестный пакет: {name} (доступны: {', '.join(PACKS)})")
    import time

    from .search.tokenizer import detect_kind, normalize_code

    added = 0
    for d in pack["docs"]:
        exists = conn.execute(
            "SELECT id FROM documents WHERE code = ?", (d["code"],)
        ).fetchone()
        if exists:
            continue
        conn.execute(
            """INSERT INTO documents
               (code, code_key, title, kind, status, status_source, source,
                source_url, imported_at)
               VALUES (?, ?, ?, ?, ?, 'pack', 'pack', ?, ?)""",
            (
                d["code"],
                normalize_code(d["code"]),
                d["title"],
                detect_kind(d["code"]),
                d.get("status", "unknown"),
                d.get("url"),
                time.strftime("%Y-%m-%dT%H:%M:%S"),
            ),
        )
        added += 1
    conn.commit()
    return {"pack": name, "added": added, "total": len(pack["docs"])}
