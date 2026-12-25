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
        "description": "Электрические станции и сети, электроустановки, освещение, газоснабжение и электробезопасность — для авторского надзора на объектах энергетики",
        "docs": [
            # Электрические станции и сети
            {"code": "СП 76.13330.2016", "title": "Электротехнические устройства (актуализированная редакция СНиП 3.05.06-85)", "status": "active",
             "url": "https://meganorm.ru/Data2/1/4293747/4293747637.htm"},
            {"code": "СП 90.13330.2012", "title": "Электростанции тепловые (актуализированная редакция СНиП II-58-75)", "status": "active",
             "url": "https://meganorm.ru/Data2/1/4293788/4293788797.htm"},
            {"code": "СП 58.13330.2019", "title": "Гидротехнические сооружения. Основные положения (актуализированная редакция СНиП 33-01-2003)", "status": "active",
             "url": "https://api.faufcc.ru/api/assets/549731e3-3958-4004-a4b2-1175787f4632"},
            {"code": "ПУЭ 7", "title": "Правила устройства электроустановок, 7-е издание", "status": "active",
             "url": "https://meganorm.ru/Data2/1/4294849/4294849522.htm"},
            {"code": "ПУЭ 6", "title": "Правила устройства электроустановок, 6-е издание (действующие главы)", "status": "active",
             "url": "https://meganorm.ru/Data2/1/4294814/4294814088.htm"},
            # Электроустановки и электроснабжение
            {"code": "СП 256.1325800.2016", "title": "Электроустановки жилых и общественных зданий. Правила проектирования и монтажа", "status": "active",
             "url": "https://meganorm.ru/mega_doc/norm_update_26042025/pravila/0/sp_256_1325800_2016_svod_pravil_elektroustanovki_zhilykh_i.html"},
            {"code": "СП 423.1325800.2018", "title": "Электроустановки низковольтные зданий и сооружений. Правила проектирования во взрывоопасных зонах", "status": "active",
             "url": "https://meganorm.ru/Data2/1/4293730/4293730807.htm"},
            {"code": "СП 437.1325800.2018", "title": "Электроустановки низковольтных зданий и сооружений. Правила проектирования защиты от поражения электрическим током", "status": "active",
             "url": ""},
            {"code": "СП 439.1325800.2018", "title": "Здания и сооружения. Правила проектирования аварийного освещения", "status": "active",
             "url": ""},
            {"code": "СП 134.13330.2012", "title": "Системы электросвязи зданий и сооружений. Основные положения проектирования", "status": "active",
             "url": ""},
            {"code": "ГОСТ Р 50571.5.54-2013", "title": "Электроустановки низковольтные. Часть 5-54. Выбор и монтаж электрооборудования. Заземляющие устройства, защитные проводники и защитные проводники уравнивания потенциалов", "status": "active",
             "url": "https://meganorm.ru/Data2/1/4293775/4293775104.htm"},
            # Освещение
            {"code": "СП 52.13330.2016", "title": "Естественное и искусственное освещение (актуализированная редакция СНиП 23-05-95*)", "status": "active",
             "url": "https://meganorm.ru/Data2/1/4293747/4293747646.htm"},
            # Тепло- и газоэнергетика
            {"code": "СП 89.13330.2016", "title": "Котельные установки (актуализированная редакция СНиП II-35-76)", "status": "active",
             "url": "https://meganorm.ru/Data2/1/4293747/4293747643.htm"},
            {"code": "СП 346.1325800.2017", "title": "Системы газовоздушных трактов котельных установок мощностью до 150 МВт. Правила проектирования", "status": "active",
             "url": ""},
            {"code": "СП 62.13330.2011", "title": "Газораспределительные системы (актуализированная редакция СНиП 42-01-2002)", "status": "active",
             "url": "https://meganorm.ru/Data2/1/4293811/4293811419.htm"},
            # Электробезопасность и молниезащита
            {"code": "ГОСТ 12.1.030-81", "title": "Электробезопасность. Защитное заземление, зануление", "status": "active",
             "url": "https://meganorm.ru/Data2/1/4294852/4294852036.htm"},
            {"code": "ГОСТ 14254-2015", "title": "Степени защиты, обеспечиваемые оболочками (Код IP)", "status": "active",
             "url": "https://meganorm.ru/Data2/1/4293754/4293754313.htm"},
            {"code": "РД 34.21.122-87", "title": "Инструкция по устройству молниезащиты зданий и сооружений", "status": "active",
             "url": "https://meganorm.ru/mega_doc/norm/instrukciya/0/rd_34_21_122-87_instruktsiya_po_ustroystvu_molniezashchity.html"},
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
            {"code": "СП 6.13130.2013", "title": "Системы противопожарной защиты. Электрооборудование. Требования пожарной безопасности", "status": "active",
             "url": ""},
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
