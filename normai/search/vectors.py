"""Опциональный векторный поиск (ONNX-эмбеддинги).

Работает, если в data/models/ лежат файлы модели (см. README):
    data/models/e5-small/model.onnx
    data/models/e5-small/tokenizer.json

Без них (или без установленных onnxruntime/tokenizers) модуль
недоступен — гибридный поиск просто работает на BM25.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Optional

from ..config import MODELS_DIR


def _model_files(base: Optional[Path] = None) -> Optional[tuple[Path, Path]]:
    base = base or MODELS_DIR
    if not base.is_dir():
        return None
    for cand in sorted(base.glob("*/model.onnx")):
        tok = cand.parent / "tokenizer.json"
        if tok.is_file():
            return cand, tok
    # либо model.onnx и tokenizer.json прямо в MODELS_DIR
    if (base / "model.onnx").is_file() and (base / "tokenizer.json").is_file():
        return base / "model.onnx", base / "tokenizer.json"
    return None


class VectorIndex:
    """Эмбеддинги через onnxruntime (если доступны) + косинусный поиск."""

    def __init__(self, base: Optional[Path] = None):
        self.available = False
        self.error: Optional[str] = None
        self._session = None
        self._tokenizer = None
        self._input_names: list[str] = []
        try:
            files = _model_files(base)
            if files is None:
                self.error = "модель не найдена в data/models/"
                return
            import onnxruntime as ort  # type: ignore
            from tokenizers import Tokenizer  # type: ignore

            model_path, tok_path = files
            self._tokenizer = Tokenizer.from_file(str(tok_path))
            self._tokenizer.enable_truncation(max_length=512)
            self._session = ort.InferenceSession(
                str(model_path), providers=["CPUExecutionProvider"]
            )
            self._input_names = [i.name for i in self._session.get_inputs()]
            self.available = True
        except ImportError as exc:
            self.error = f"нет пакета {exc.name!r} (pip install onnxruntime tokenizers)"
        except Exception as exc:  # noqa: BLE001 — любая ошибка модели = режим BM25
            self.error = str(exc)

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not self.available:
            return []
        enc = self._tokenizer.encode_batch(texts)
        max_len = max(len(e.ids) for e in enc) if enc else 0
        input_ids = [e.ids + [0] * (max_len - len(e.ids)) for e in enc]
        attention = [
            e.attention_mask + [0] * (max_len - len(e.attention_mask)) for e in enc
        ]
        import numpy as np  # type: ignore

        feeds = {}
        for name in self._input_names:
            if "attention" in name:
                feeds[name] = np.array(attention, dtype=np.int64)
            else:
                feeds[name] = np.array(input_ids, dtype=np.int64)
        out = self._session.run(None, feeds)[0]
        # mean pooling по attention mask + l2-нормализация
        mask = np.array(attention, dtype=np.float32)[:, :, None]
        summed = (out * mask).sum(axis=1)
        counts = np.clip(mask.sum(axis=1), 1e-9, None)
        vecs = summed / counts
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        vecs = vecs / np.clip(norms, 1e-9, None)
        return vecs.tolist()


def rrf_fuse(
    ranked_lists: list[list[int]], k: int = 60
) -> list[tuple[int, float]]:
    """Reciprocal Rank Fusion: объединение списков id по рангам."""
    scores: dict[int, float] = {}
    for lst in ranked_lists:
        for rank, item in enumerate(lst, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda kv: -kv[1])


def cosine(a: list[float], b: list[float]) -> float:
    num = sum(x * y for x, y in zip(a, b))
    da = math.sqrt(sum(x * x for x in a))
    db = math.sqrt(sum(x * x for x in b))
    if da == 0 or db == 0:
        return 0.0
    return num / (da * db)
