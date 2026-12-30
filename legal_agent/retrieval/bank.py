"""Search by the questions people ask, not by the words of the statute.

A lay person writes 「房東說牆壁髒了要扣押金」; 民法§432 says 「承租人應以善良
管理人之注意,保管租賃物」. So every article of about 300 laws carries a few everyday
questions it answers (`corpus/bank_questions_v1.json`, written for this project),
and a visitor's question is compared with THOSE. Three signals, all cheap:

  * similarity to an article's questions, and to the article itself: bge-m3,
    turned to 256 dims by a small matrix trained on our own questions (vectors
    shipped in `corpus/bank_vectors_v1_*.txt`, int8);
  * BM25 over the questions and the everyday and legal names of each article;
  * which articles are answered together, and which law the best hits sit in.

A linear ranker (`corpus/bank_rank_v1.json`) adds them up. It was trained on
2,000 case descriptions written for this project; the measurement on questions
it never saw is in evals/RESULTS.md. No model beyond the query embedding, no
network, numpy only. Without an embedding (no bge-m3 on this machine) it ranks
by the words alone.

Current law only: a question with a base date goes through retriever.py.
"""
from __future__ import annotations

import base64
import json
import re
import threading
from collections import Counter
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

import numpy as np

from legal_agent import config

_WORDS = re.compile(r"\s+")
CANDIDATES = 60         # taken from the top of each signal


@dataclass(frozen=True)
class Hit:
    law: str
    article: str        # 「第432條」
    score: float
    question: str       # the everyday question of this article nearest to the visitor's
    explain: str        # one plain sentence, written beforehand


def _read(name: str):
    return json.loads((config.CORPUS_DIR / name).read_text(encoding="utf-8"))


def _bm25(docs: list[list[str]], k1: float = 1.5, b: float = .75) -> dict:
    """term -> (document numbers, weights): one lookup per query term."""
    lengths = np.array([len(d) for d in docs], np.float32)
    norm = k1 * (1 - b + b * lengths / max(lengths.mean(), 1.0))
    rows: dict[str, list] = {}
    for i, doc in enumerate(docs):
        for term, count in Counter(doc).items():
            rows.setdefault(term, []).append((i, count * (k1 + 1) / (count + norm[i])))
    n = len(docs)
    out = {}
    for term, pairs in rows.items():
        idf = np.log(1 + (n - len(pairs) + .5) / (len(pairs) + .5))
        out[term] = (np.fromiter((p[0] for p in pairs), np.int32, len(pairs)),
                     np.fromiter((p[1] for p in pairs), np.float32, len(pairs)) * np.float32(idf))
    return out


def _score(index: dict, terms, n: int) -> np.ndarray:
    s = np.zeros(n, np.float32)
    for term in set(terms):
        if term in index:
            ids, weights = index[term]
            s[ids] += weights
    return s / (s.max() + 1e-6)


def _best(s: np.ndarray, k: int) -> np.ndarray:
    k = min(k, len(s) - 1)
    return np.argpartition(-s, k)[:k]


class Bank:
    def __init__(self) -> None:
        from legal_agent.retrieval.retriever import _tokenize

        head = _read("bank_v1.json")
        self.names = [(head["laws"][i], f"第{no}條") for i, no in head["articles"]]
        self.law = np.array([i for i, _ in head["articles"]], np.int32)
        self.explain = head["explain"]
        # sentences an amendment made wrong: (first day of the new one, the new one)
        self.updates = {(r["law"], r["article"]): (r["from"], r["explain"]) for r in _read("bank_updates_v1.json")}
        self.everyday = np.array([int(c) for c in head["everyday"]], np.int8)
        self.together = head["together"]
        rank = _read("bank_rank_v1.json")
        self.mean, self.sd, self.w = (np.array(rank[k], np.float32) for k in ("mean", "sd", "weights"))
        questions = _read("bank_questions_v1.json")
        self.questions = [q for qs in questions for q in qs]
        self.owner = np.repeat(np.arange(len(questions), dtype=np.int32), [len(q) for q in questions])
        n = len(self.names)
        self.by_question = _bm25([_tokenize(" ".join(q) + " " + w)
                                  for q, w in zip(questions, head["words"], strict=True)])
        self.links = self._links(n)
        self._vectors(rank)

    def plain(self, i: int, today: date | None = None) -> str:
        """The plain sentence of article i as the law stands today."""
        start, new = self.updates.get(self.names[i], ("", ""))
        return new if new and start <= (today or date.today()).isoformat() else self.explain[i]

    def _links(self, n: int):
        pairs = Counter()
        for group in self.together:
            for i in group:
                for j in group:
                    if i != j:
                        pairs[i, j] += 1
        rows = np.array([p[0] for p in pairs], np.int32)
        cols = np.array([p[1] for p in pairs], np.int32)
        counts = np.array(list(pairs.values()), np.float32)
        total = np.bincount(rows, counts, n) + 1.0
        return rows, cols, (counts / total[rows]).astype(np.float32)

    def _vectors(self, rank: dict) -> None:
        raw = b"".join(base64.b64decode(p.read_text(encoding="ascii"))
                       for p in sorted(config.CORPUS_DIR.glob("bank_vectors_v1_*.txt")))
        dim, src = rank["dim"], rank["source_dim"]
        cut = src * 2 * (dim + 1)
        head = np.frombuffer(raw[:cut], np.float16).astype(np.float32)
        self.centre, self.turn = head[:src], head[src:].reshape(src, dim)
        rows = np.frombuffer(raw[cut:], np.int8).reshape(-1, dim)
        if len(rows) != len(self.questions) + len(self.names):
            raise RuntimeError("bank vectors and bank questions differ in length")
        self.scale = 1 / float(rank["scale"])
        self.vq, self.va = rows[:len(self.questions)], rows[len(self.questions):]

    def project(self, vec: np.ndarray) -> np.ndarray:
        v = (np.asarray(vec, np.float32) - self.centre) @ self.turn
        return v / (np.linalg.norm(v) + 1e-9)

    @staticmethod
    def _dot(rows: np.ndarray, v: np.ndarray, scale: float) -> np.ndarray:
        out = np.empty(len(rows), np.float32)
        for a in range(0, len(rows), 4096):      # int8 in, a small float block at a time
            out[a:a + 4096] = rows[a:a + 4096].astype(np.float32) @ v
        return out * scale

    def _top3(self, sims: np.ndarray):
        """Mean of an article's 1, 2 and 3 nearest questions; a missing one counts
        .05 below the one before it, so one lucky question does not win alone."""
        k = min(4000, len(sims) - 1)
        o = np.argpartition(-sims, k)[:k]
        o = o[np.argsort(-sims[o], kind="stable")]
        by_owner = np.argsort(self.owner[o], kind="stable")
        own, s = self.owner[o][by_owner], sims[o][by_owner]
        first = np.flatnonzero(np.r_[True, own[1:] != own[:-1]])
        place = np.arange(len(own)) - np.repeat(first, np.diff(np.r_[first, len(own)]))
        top = np.full((len(self.names), 3), -1.0, np.float32)
        for j in range(3):
            at = place == j
            top[own[at], j] = s[at]
        for j in (1, 2):
            top[:, j] = np.where(top[:, j] < 0, top[:, j - 1] - .05, top[:, j])
        return top[:, 0], top[:, :2].mean(1), top.mean(1), o

    def _law_strength(self, s: np.ndarray) -> np.ndarray:
        """How well the law as a whole fits: the mean of its three best articles."""
        o = _best(s, 300)
        o = o[np.argsort(-s[o])]
        low = float(s[o[-1]])
        best: dict[int, list[float]] = {}
        for i in o:
            got = best.setdefault(int(self.law[i]), [])
            if len(got) < 3:
                got.append(float(s[i]))
        out = np.zeros(int(self.law.max()) + 1, np.float32)
        for law, got in best.items():
            out[law] = (sum(got) + low * (3 - len(got))) / 3 - low
        return out[self.law]

    def features(self, text: str, v: np.ndarray):
        from legal_agent.retrieval.retriever import _tokenize

        n = len(self.names)
        sims = self._dot(self.vq, v, self.scale)
        one, two, three, near = self._top3(sims)
        art = self._dot(self.va, v, self.scale)
        bq = _score(self.by_question, _tokenize(text), n)
        base = two + .5 * art + .15 * bq + .02 * self.everyday
        top = np.argsort(-base)[:12]
        w = np.zeros(n, np.float32)
        w[top] = np.exp((base[top] - base[top[0]]) * 12)
        rows, cols, share = self.links
        hop = np.bincount(cols, share * w[rows], n).astype(np.float32)
        rrf = np.zeros(n, np.float32)
        for s, weight in ((two, 2), (art, 1), (bq, 1)):
            place = np.empty(n, np.int32)
            place[np.argsort(-s)] = np.arange(n)
            rrf += weight * 5 / (20 + place)
        cand = np.unique(np.concatenate(
            [_best(s, CANDIDATES) for s in (one, two, art, bq, base)] + [np.argsort(-hop)[:20]]))
        p = self.everyday
        full = np.stack([one - two.max(), two - two.max(), three - two.max(), art - art.max(), bq,
                         self._law_strength(two), self._law_strength(art),
                         p == 1, p == 2, p == 3, p == 4, rrf, hop], 1)
        return cand, full[cand].astype(np.float32), sims, near

    def search(self, text: str, k: int = 10, vec: np.ndarray | None = None) -> tuple[list[Hit], float]:
        """(best k articles, similarity of the nearest everyday question)."""
        if vec is None:
            return self._search_words(text, k), 0.0
        cand, f, sims, near = self.features(text, self.project(vec))
        score = ((f - self.mean) / self.sd) @ self.w
        o = np.argsort(-score)[:k]
        hits = []
        for i, sc in zip(cand[o], score[o], strict=True):
            mine = near[self.owner[near] == i]
            q = self.questions[mine[0]] if len(mine) else ""
            hits.append(Hit(*self.names[i], float(sc), q, self.plain(i)))
        return hits, float(sims.max())

    def _search_words(self, text: str, k: int) -> list[Hit]:
        from legal_agent.retrieval.retriever import _tokenize

        s = _score(self.by_question, _tokenize(text), len(self.names)) + .05 * self.everyday
        return [Hit(*self.names[i], float(s[i]), "", self.plain(i)) for i in np.argsort(-s)[:k] if s[i] > .1]


_LOCK = threading.Lock()


@lru_cache(maxsize=1)
def _bank() -> Bank:
    return Bank()


def bank() -> Bank:
    """Built once per process (some seconds); the page starts it in a thread."""
    with _LOCK:
        return _bank()


def available() -> bool:
    return (config.CORPUS_DIR / "bank_v1.json").exists()


@lru_cache(maxsize=1)
def law_count() -> int:
    """How many laws the search covers, for the sentence on the page."""
    return len(_read("bank_v1.json")["laws"])


_READY = threading.Event()


def warm_up() -> None:
    """Start the embedder and build the table, off the request path. Until it is
    done a question is ranked by its words, so nobody waits for a model to load."""
    from legal_agent.retrieval.dense import embed_texts

    bank()
    embed_texts(["房東不退押金"])
    _READY.set()


@lru_cache(maxsize=256)
def _embed(text: str) -> np.ndarray:
    from legal_agent.retrieval.dense import embed_texts

    return embed_texts([text], timeout=20.0)[0]


def embed(text: str) -> np.ndarray | None:
    """The visitor's question as a bge-m3 vector, or None when there is no embedder."""
    if config.DENSE_RETRIEVAL == "off" or (config.EMBED_BACKEND == "st" and not _READY.is_set()):
        return None
    try:
        return _embed(_WORDS.sub(" ", text).strip()[:1500])
    except Exception as exc:    # no Ollama, no worker: words alone
        print(f"bank: no embedding, ranking by words only ({type(exc).__name__})", flush=True)
        return None
