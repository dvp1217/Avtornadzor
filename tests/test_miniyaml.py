from normai.ingest.miniyaml import loads, loads_frontmatter
from tests.conftest import FIXTURES


def test_frontmatter_and_body():
    text = (FIXTURES / "sample_norm.md").read_text("utf-8")
    meta, body = loads_frontmatter(text)
    assert meta["designation"] == "СП 99.00000.2024"
    assert meta["kind"] == "sp"
    assert meta["status"] == "active"
    assert meta["aliases"] == ["СП 99.00000.2024", "СП 99.00000"]
    assert meta["source"]["uri"] == "https://example.org/test.pdf"
    assert meta["conversion"]["version"] == "0.1.0"
    assert meta["blocks"]["tables"] == []
    assert "## 1 Область применения" in body


def test_scalars():
    d = loads('a: 1\nb: "строка"\nc: true\nd:\ne: []\nf: 1.5')
    assert d == {"a": 1, "b": "строка", "c": True, "d": None, "e": [], "f": 1.5}
