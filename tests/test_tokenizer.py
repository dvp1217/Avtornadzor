from normai.search.tokenizer import (
    detect_kind,
    extract_codes,
    make_snippet,
    normalize_code,
    stem_text,
    tokenize,
)


def test_tokenize_cyrillic():
    toks = tokenize("Глубина заложения фундамента 5.5")
    assert "глубина" in toks
    assert "5" in toks and "5" in toks


def test_stem_text():
    s = stem_text("Глубина заложения фундаментов следует принимать")
    assert "глубин" in s
    assert "заложен" in s
    assert "фундамент" in s


def test_extract_codes():
    codes = extract_codes("сравни СП 22.13330.2016 и ГОСТ 27751-2014, СанПиН 2.2.1/2.1.1.1031")
    assert "СП 22.13330.2016" in codes
    assert "ГОСТ 27751-2014" in codes
    assert any(c.startswith("СанПиН") for c in codes)


def test_detect_kind():
    assert detect_kind("СП 22.13330.2016") == "sp"
    assert detect_kind("ГОСТ Р 21.101-2020") == "gost"
    assert detect_kind("СНиП 2.01.07-85") == "snip"
    assert detect_kind("СанПиН 2.2.1/2.1.1.1031") == "sanpin"


def test_normalize_code():
    assert normalize_code("СП  22.13330.2016") == "сп 22.13330.2016"
    assert normalize_code("ГОСТ  27751-2014") == "гост 27751-2014"


def test_snippet_window():
    text = "начало " + "слово " * 200 + " ключевое слово конец"
    snip, pos = make_snippet(text, "ключевое")
    assert "ключевое" in snip
