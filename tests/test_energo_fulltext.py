"""v1.6: полные тексты «Энергетики» (ПУЭ 7 и др.) в сборке базы.

До v1.6 build_full_db форсировал полный импорт только для tepl_seti —
у ПУЭ 7 и СП 76 в базе были реестровые записи без текстов, и ИИ честно
отвечал «нет данных» на вопросы про кабели/электроустановки.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.build_full_db import (
    EXTRA_FULLTEXT_URLS,
    FORCE_FULL_IMPORT,
    MIN_CLAUSES_WARNING,
)


def test_pue_in_energo_force_list_with_url():
    from normai.packs import get_pack

    pack = get_pack("energo")
    assert "ПУЭ 7" in FORCE_FULL_IMPORT["energo"]
    meta = next(d for d in pack["docs"] if d["code"] == "ПУЭ 7")
    assert meta["url"], "у ПУЭ 7 должен быть URL источника"


def test_pue6_in_force_and_registry_with_text_url():
    """ПУЭ 6 нужен: глава 2.5 (кабельные линии) есть только в 6-м издании."""
    from normai.packs import get_pack

    pack = get_pack("energo")
    assert "ПУЭ 6" in FORCE_FULL_IMPORT["energo"]
    meta = next(d for d in pack["docs"] if d["code"] == "ПУЭ 6")
    assert meta["url"], "у ПУЭ 6 должен быть URL источника"
    # Data2 = страница полного текста на meganorm (Index2 — карточка)
    assert "/Data2/" in meta["url"], "URL ПУЭ 6 должен вести на текст, а не карточку"


def test_pue7_registry_url_is_text_page():
    """Старый URL ПУЭ 7 («справочная информация») отдавал 0 пунктов."""
    from normai.packs import get_pack

    meta = next(d for d in get_pack("energo")["docs"] if d["code"] == "ПУЭ 7")
    assert "/Data2/" in meta["url"], "URL ПУЭ 7 должен вести на текст, а не карточку"


def test_alt_sources_exist_for_flaky_docs():
    """cntd таймаутит — у ПУЭ и части tepl-документов есть запасные URL."""
    assert "ПУЭ 7" in EXTRA_FULLTEXT_URLS
    assert "ПУЭ 6" in EXTRA_FULLTEXT_URLS
    assert "СП 61.13330.2012" in EXTRA_FULLTEXT_URLS
    assert "ГОСТ 30732-2020" in EXTRA_FULLTEXT_URLS


def test_energo_force_docs_exist_in_registry_and_have_urls():
    from normai.packs import get_pack

    pack = get_pack("energo")
    codes = {d["code"]: d for d in pack["docs"]}
    for code in FORCE_FULL_IMPORT["energo"]:
        assert code in codes, f"{code} отсутствует в реестре energo"
        assert codes[code]["url"], f"{code}: нет URL в реестре"


def test_tepl_force_list_preserved():
    assert "СП 124.13330.2012" in FORCE_FULL_IMPORT["tepl_seti"]
    assert len(FORCE_FULL_IMPORT["tepl_seti"]) >= 7


def test_min_clauses_warning_targets_key_docs():
    assert "ПУЭ 7" in MIN_CLAUSES_WARNING
    assert MIN_CLAUSES_WARNING["ПУЭ 7"] >= 300
    assert "ПУЭ 6" in MIN_CLAUSES_WARNING


def test_pue_code_key_normalization():
    """Ключ «ПУЭ 7» сопоставим с написанием «ПУЭ-7» / «ПУЭ 7 изд.»."""
    from normai.inspector import _match_key

    assert _match_key("ПУЭ 7") == _match_key("ПУЭ-7")
    assert _match_key("ПУЭ 7") == _match_key("пуэ 7")
