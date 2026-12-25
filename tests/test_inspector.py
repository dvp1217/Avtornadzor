"""Инспектор норм: извлечение ссылок из документа и сопоставление со статусами.

Аналог «нормааудита»: чек-лист/письмо → список ссылок на НТД со статусами
из локальной базы (действует / ОТМЕНЁН / статус не проверен / нет в базе).
"""

from __future__ import annotations

import pytest

from normai.inspector import (
    STATUS_LABELS,
    audit_document,
    build_report_text,
    extract_refs,
)


@pytest.fixture()
def conn(tmp_path):
    import os

    os.environ["NORMAI_DATA"] = str(tmp_path / "data")
    from normai.db import connect, upsert_document

    c = connect(tmp_path / "t.db")
    # действующий СП (как в базе: с точкой перед годом)
    upsert_document(
        c,
        {
            "code": "СП 124.13330.2012",
            "code_key": "сп 124.13330 2012",
            "title": "ТЕПЛОВЫЕ СЕТИ",
            "kind": "sp",
            "status": "active",
        },
    )
    # отменённый СНиП (со звёздочкой, как в базе)
    upsert_document(
        c,
        {
            "code": "СНиП 2.04.07-86*",
            "code_key": "снип 2.04.07-86",
            "title": "Тепловые сети (отменён)",
            "kind": "snip",
            "status": "cancelled",
        },
    )
    # документ без проверки статуса
    upsert_document(
        c,
        {
            "code": "ГОСТ 27751-2014",
            "code_key": "гост 27751 2014",
            "title": "Надежность строительных конструкций",
            "kind": "gost",
            "status": "unknown",
        },
    )
    return c


SAMPLE = (
    "Раздел 9 выполнен по СП 124.13330.2012 «Тепловые сети». "
    "Трасса по СНиП 2.04.07-86* (отменён, учтён в СП 124). "
    "Расчёты по ГОСТ 27751-2014. Дополнительно учтён ГОСТ 99999-9999 "
    "и ГОСТ Р 21.101-2020. См. также таблицу А.3 приложения СП 124."
)


# ------------------------------------------------------------ извлечение
def test_extract_refs_finds_various_formats():
    refs = extract_refs(SAMPLE)
    codes = {r.code for r in refs}
    assert "СП 124.13330.2012" in codes
    assert "СНиП 2.04.07-86" in codes or "СНиП 2.04.07-86*" in codes
    assert "ГОСТ 27751-2014" in codes
    assert "ГОСТ 99999-9999" in codes
    assert "ГОСТ Р 21.101-2020" in codes
    # нет дублей
    assert len(refs) == len(codes)


def test_extract_refs_keeps_context():
    refs = extract_refs(SAMPLE)
    by_code = {r.code: r for r in refs}
    assert "Тепловые сети" in by_code["СП 124.13330.2012"].context


def test_extract_refs_ignores_plain_numbers():
    refs = extract_refs("Пункты 5.1.1 и 9.8 таблицы 12, расстояние 5 м")
    assert refs == []


def test_extract_refs_drops_shorthand_when_full_present():
    """«учтён в СП 124» не даёт отдельной строки, если рядом есть полный номер."""
    refs = extract_refs("Учтён в СП 124 и выполнен по СП 124.13330.2012")
    codes = [r.code for r in refs]
    assert codes == ["СП 124.13330.2012"]


# ------------------------------------------------------------ сопоставление
def test_audit_statuses_from_db(conn):
    report = audit_document(conn, SAMPLE)
    st = {r.code: r.status for r in report.refs}
    assert st["СП 124.13330.2012"] == "active"
    # СНиП со звёздочкой или без — сопоставляется с отменённым
    snip = next(r for r in report.refs if r.code.startswith("СНиП"))
    assert snip.status == "cancelled"
    assert snip.db_code == "СНиП 2.04.07-86*"
    assert st["ГОСТ 27751-2014"] == "unknown"
    assert st["ГОСТ 99999-9999"] == "not_in_db"
    assert st["ГОСТ Р 21.101-2020"] == "not_in_db"


def test_audit_problems_and_counts(conn):
    report = audit_document(conn, SAMPLE)
    assert len(report.problems) == 4  # СНиП отменён + не проверен + 2 нет в базе
    c = report.counts
    assert c["active"] == 1
    assert c["cancelled"] == 1
    assert c["unknown"] == 1
    assert c["not_in_db"] == 2


def test_audit_empty_and_no_refs(conn):
    assert audit_document(conn, "").refs == []
    report = audit_document(conn, "Просто текст без ссылок на нормы")
    assert report.refs == []
    assert report.problems == []


# ------------------------------------------------------------ отчёт
def test_report_text_sections(conn):
    report = audit_document(conn, SAMPLE)
    text = build_report_text(report, "чек-лист ПТО")
    assert "чек-лист ПТО" in text
    assert "ОТМЕНЁН" in text
    assert "СНиП 2.04.07-86" in text
    assert "нет в базе" in text
    assert "ГОСТ 99999-9999" in text
    assert "Место в документе" in text  # контекст вокруг отменённой ссылки


def test_labels_cover_all_statuses():
    assert set(STATUS_LABELS) == {"active", "cancelled", "unknown", "not_in_db"}
