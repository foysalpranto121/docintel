"""Text embeddings for semantic search.

* `fastembed` (production default in Docker): BAAI/bge-small-en-v1.5, 384-d,
  ONNX runtime on CPU — no PyTorch, small image, ~1-2 ms per chunk.
* `hashing` (offline fallback / tests): deterministic feature-hashing of
  word unigrams, bigrams and character trigrams with a small finance synonym
  map (bill≈invoice, vendor≈supplier, VAT≈tax...). It is lexical-semantic, not
  a neural model, and is clearly labelled as such in search results.

Every chunk stores the model name it was embedded with, and search only
compares vectors from the same model, so switching providers is safe
(re-index with `python -m app.cli reindex`).
"""
from __future__ import annotations

import hashlib
import logging
import math
import re
from functools import lru_cache
from typing import Protocol

from app.config import Settings, get_settings

log = logging.getLogger(__name__)

SYNONYMS = {
    "bill": "invoice", "bills": "invoice", "invoices": "invoice", "receipt": "invoice", "receipts": "invoice",
    "vendor": "supplier", "vendors": "supplier", "seller": "supplier", "suppliers": "supplier",
    "client": "customer", "buyer": "customer", "customers": "customer", "clients": "customer",
    "vat": "tax", "gst": "tax", "taxes": "tax", "levy": "tax",
    "amount": "total", "sum": "total", "due": "total", "payable": "total",
    "laptop": "computer", "notebook": "computer", "pc": "computer", "monitor": "display", "screen": "display",
    "toner": "printer", "cartridge": "printer", "paper": "stationery", "stationary": "stationery",
    "cement": "construction", "steel": "construction", "rod": "construction", "tiles": "construction",
    "consulting": "services", "support": "services", "installation": "services", "service": "services",
    "freight": "delivery", "shipping": "delivery", "logistics": "delivery", "courier": "delivery",
    "medicine": "pharma", "pharmaceutical": "pharma", "gloves": "medical", "surgical": "medical",
}
_TOKEN = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashingEmbedder:
    def __init__(self, dim: int = 384):
        self.dim = dim
        self.name = f"hashing-v1-{dim}"

    def _features(self, text: str) -> dict[str, float]:
        words = [SYNONYMS.get(w, w) for w in _TOKEN.findall(text.lower())]
        feats: dict[str, float] = {}
        for w in words:
            if len(w) < 2:
                continue
            feats["w:" + w] = feats.get("w:" + w, 0) + 1.0
            if len(w) >= 4:
                padded = f"#{w}#"
                for i in range(len(padded) - 2):
                    g = "c:" + padded[i:i + 3]
                    feats[g] = feats.get(g, 0) + 0.25
        for a, b in zip(words, words[1:]):
            feats[f"b:{a}_{b}"] = feats.get(f"b:{a}_{b}", 0) + 0.5
        return feats

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dim
            for feat, weight in self._features(text).items():
                h = int.from_bytes(hashlib.blake2b(feat.encode(), digest_size=8).digest(), "little")
                idx = h % self.dim
                sign = 1.0 if (h >> 63) & 1 else -1.0
                vec[idx] += sign * (1.0 + math.log(weight))
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


class FastEmbedEmbedder:
    def __init__(self, model_name: str, dim: int):
        from fastembed import TextEmbedding  # optional dependency

        self._model = TextEmbedding(model_name=model_name)
        self.name = model_name
        self.dim = dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [list(map(float, v)) for v in self._model.embed(texts, batch_size=64)]


@lru_cache
def _build(provider: str, model: str, dim: int) -> Embedder:
    if provider == "fastembed":
        try:
            return FastEmbedEmbedder(model, dim)
        except Exception as exc:  # model download blocked, package missing, ...
            log.warning("fastembed unavailable (%s); falling back to hashing embedder", exc)
    return HashingEmbedder(dim)


def get_embedder(settings: Settings | None = None) -> Embedder:
    s = settings or get_settings()
    return _build(s.embedding_provider, s.embedding_model, s.embedding_dim)


def chunk_text(text: str, size: int = 900, overlap: int = 120) -> list[str]:
    """Split on line boundaries into ~size-char chunks with overlap."""
    text = text.strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]
    lines = text.splitlines()
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for line in lines:
        if cur_len + len(line) + 1 > size and cur:
            chunks.append("\n".join(cur))
            # carry overlap
            tail: list[str] = []
            tail_len = 0
            for prev in reversed(cur):
                if tail_len + len(prev) > overlap:
                    break
                tail.insert(0, prev)
                tail_len += len(prev) + 1
            cur, cur_len = tail, tail_len
        while len(line) > size:  # pathological very long line
            chunks.append(line[:size])
            line = line[size - overlap:]
        cur.append(line)
        cur_len += len(line) + 1
    if cur:
        chunks.append("\n".join(cur))
    return chunks
