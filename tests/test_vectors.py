from normai.search.vectors import cosine, rrf_fuse


def test_rrf_fusion_orders_common_items_first():
    fused = rrf_fuse([[1, 2, 3], [3, 1, 4]])
    ids = [i for i, _ in fused]
    assert ids[0] == 1  # 1-е место в первом списке + 2-е во втором
    assert 3 in ids and 4 in ids


def test_cosine():
    assert cosine([1, 0], [1, 0]) == 1.0
    assert cosine([1, 0], [0, 1]) == 0.0
    assert cosine([], []) == 0.0


def test_vector_index_unavailable_without_model():
    from pathlib import Path

    from normai.search.vectors import VectorIndex

    vi = VectorIndex(base=Path("/nonexistent/models"))
    assert vi.available is False
    assert vi.embed(["текст"]) == []
