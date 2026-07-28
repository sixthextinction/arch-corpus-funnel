"""Exact and near-duplicate detection."""

from __future__ import annotations

import re

from datasketch import MinHash, MinHashLSH

NUM_PERM = 128
NEAR_DEDUP_THRESHOLD = 0.85
SHINGLE_SIZE = 3


def normalize_for_near_dedup(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def make_minhash(text: str) -> MinHash:
    m = MinHash(num_perm=NUM_PERM)
    normalized = normalize_for_near_dedup(text)
    words = normalized.split()
    if len(words) >= SHINGLE_SIZE:
        for i in range(len(words) - SHINGLE_SIZE + 1):
            shingle = " ".join(words[i : i + SHINGLE_SIZE])
            m.update(shingle.encode("utf-8"))
    else:
        # short docs: character 5-grams
        for i in range(max(len(normalized) - 4, 1)):
            m.update(normalized[i : i + 5].encode("utf-8"))
    return m


def jaccard_similarity(text_a: str, text_b: str) -> float:
    """Estimated Jaccard similarity between two texts (same MinHash config as near-dedup)."""
    return make_minhash(text_a).jaccard(make_minhash(text_b))


class NearDedupIndex:
    """MinHash LSH index — production pipelines use this family at web scale."""

    def __init__(self, threshold: float = NEAR_DEDUP_THRESHOLD) -> None:
        self.threshold = threshold
        self.lsh = MinHashLSH(threshold=threshold, num_perm=NUM_PERM)
        self._minhashes: dict[str, MinHash] = {}

    def find_duplicate(self, text: str) -> tuple[str | None, float | None]:
        mh = make_minhash(text)
        matches = self.lsh.query(mh)
        if not matches:
            return None, None
        # LSH candidates are approximate; confirm with MinHash Jaccard (datasketch docs).
        best_key: str | None = None
        best_score = 0.0
        for key in matches:
            score = mh.jaccard(self._minhashes[key])
            if score >= self.threshold and score > best_score:
                best_key = key
                best_score = score
        if best_key is None:
            return None, None
        return best_key, best_score

    def add(self, key: str, text: str) -> None:
        mh = make_minhash(text)
        self.lsh.insert(key, mh)
        self._minhashes[key] = mh
