"""Prepared answers: about 350 everyday questions answered beforehand.

Each answer was written once, its articles opened and compared, and is shown
with its date (`corpus/prepared_v1.json`). It costs a visitor no GPU quota, so
it is there for the first visitor of the day and for the fiftieth.

A wrong match is worse than none. So a visitor's question is compared with
seven wordings of every prepared question AND with two similar-looking
questions the answer does not fit; a small logistic regression turns that into
a probability, and only SURE is answered straight away. Below it the nearest
prepared questions are offered as buttons and the visitor decides. How often
that is right: evals/RESULTS.md.
"""
from __future__ import annotations

import base64
import json
import threading
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from legal_agent import config

SURE = .94              # of 130 look-alike questions it does not fit, one was shown at this level
SAME = .97              # this near, it is the prepared question itself
OFFER = .45             # similarity below which a prepared question is not even offered
DIM, SOURCE_DIM, SCALE = 256, 1024, 300.0


@dataclass(frozen=True)
class Match:
    item: dict
    sure: float         # probability that this is the visitor's question; 0 without an embedding
    similarity: float


class Prepared:
    def __init__(self) -> None:
        data = json.loads((config.CORPUS_DIR / "prepared_v1.json").read_text(encoding="utf-8"))
        self.date, self.items = data["date"], data["items"]
        self.by_id = {item["id"]: item for item in self.items}
        self.mean, self.sd, self.weights = (np.array(data["match"][k], np.float32) for k in ("mean", "sd", "weights"))
        raw = base64.b64decode((config.CORPUS_DIR / "prepared_vectors_v1.txt").read_text(encoding="ascii"))
        cut = SOURCE_DIM * 2 * (DIM + 1)
        head = np.frombuffer(raw[:cut], np.float16).astype(np.float32)
        self.centre, self.turn = head[:SOURCE_DIM], head[SOURCE_DIM:].reshape(SOURCE_DIM, DIM)
        self.rows = np.frombuffer(raw[cut:], np.int8).reshape(-1, DIM).astype(np.float32) / SCALE
        owner, fits = [], []
        for i, item in enumerate(self.items):
            for flag, texts in ((True, [item["q"], *item["alt"]]), (False, item["not"])):
                owner += [i] * len(texts)
                fits += [flag] * len(texts)
        self.owner, self.fits = np.array(owner), np.array(fits)
        if len(self.owner) != len(self.rows):
            raise RuntimeError("prepared vectors and prepared questions differ in length")

    def project(self, vec: np.ndarray) -> np.ndarray:
        v = (np.asarray(vec, np.float32) - self.centre) @ self.turn
        return v / (np.linalg.norm(v) + 1e-9)

    def match(self, text: str, vec: np.ndarray | None, k: int = 3) -> list[Match]:
        """The k nearest prepared questions; only the first can be SURE."""
        if vec is None:
            return self._by_words(text, k)
        sims = self.rows @ self.project(vec)
        n = len(self.items)
        near, trap = np.full(n, -1.0, np.float32), np.full(n, -1.0, np.float32)
        np.maximum.at(near, self.owner[self.fits], sims[self.fits])
        np.maximum.at(trap, self.owner[~self.fits], sims[~self.fits])
        order = np.argsort(-near)[:max(k, 2)]
        first = order[0]
        best3 = np.sort(sims[(self.owner == first) & self.fits])[-3:].mean()
        x = np.array([near[first], min(near[first] - trap[first], .3), near[first] - near[order[1]],
                      best3, min(len(text), 60) / 60], np.float32)
        sure = 1 / (1 + np.exp(-(((x - self.mean) / self.sd) @ self.weights[:-1] + self.weights[-1])))
        if near[first] >= SAME:
            sure = 1.0
        return [Match(self.items[i], float(sure) if i == first else 0.0, float(near[i]))
                for i in order[:k] if near[i] >= OFFER]

    @lru_cache(maxsize=1)  # noqa: B019 - one instance per process
    def _words(self) -> dict:
        from legal_agent.retrieval.bank import _bm25
        from legal_agent.retrieval.retriever import _tokenize

        return _bm25([_tokenize(" ".join([item["q"], *item["alt"]])) for item in self.items])

    def _by_words(self, text: str, k: int) -> list[Match]:
        """No embedding: words can suggest a question, never decide on one."""
        from legal_agent.retrieval.retriever import _tokenize

        index, s = self._words(), np.zeros(len(self.items), np.float32)
        for term in set(_tokenize(text)):
            if term in index:
                ids, weights = index[term]
                s[ids] += weights
        return [Match(self.items[i], 0.0, 0.0) for i in np.argsort(-s)[:k] if s[i] >= 8]


_LOCK = threading.Lock()


@lru_cache(maxsize=1)
def _prepared() -> Prepared:
    return Prepared()


def prepared() -> Prepared:
    with _LOCK:
        return _prepared()


def available() -> bool:
    return (config.CORPUS_DIR / "prepared_v1.json").exists()
