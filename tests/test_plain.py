from normai.ingest.plain import split_clauses


SAMPLE = """
5.1 Общие указания

5.1.1 Требования к огнестойкости металлических колонн устанавливаются
в зависимости от предельного состояния.

5.1.2 Расчет огнестойкости следует выполнять по методике, приведенной
в приложении А.

Приложение А (справочное)

А.1 Расчет ведется по температурным графикам стали.
"""


def test_split_clauses():
    clauses = split_clauses(SAMPLE)
    paths = [c["path"] for c in clauses]
    assert "5.1.1" in paths
    assert "5.1.2" in paths
    c1 = next(c for c in clauses if c["path"] == "5.1.1")
    assert "огнестойкости" in c1["text"]
    assert c1["heading"] == "5.1 Общие указания"


def test_fallback_paragraphs():
    clauses = split_clauses("Просто текст без нумерации.\n\nВторой абзац.")
    assert len(clauses) == 2
    assert clauses[0]["path"].startswith("§")
