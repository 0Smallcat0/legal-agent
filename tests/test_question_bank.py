"""Search by everyday questions (retrieval/bank.py) and the prepared answers
(retrieval/prepared.py). No embedder in CI: a shipped vector is turned back into
the 1,024 numbers bge-m3 would give, which is exact enough to find itself.

Run:  python -m pytest tests/test_question_bank.py -q
"""
from __future__ import annotations

from datetime import date
from functools import lru_cache

import numpy as np
import pytest

from legal_agent.data.lookup import amendments, open_article
from legal_agent.retrieval import bank as bank_mod
from legal_agent.retrieval import prepared as prepared_mod


@lru_cache(maxsize=2)
def _undo(table) -> np.ndarray:
    return np.linalg.pinv(table.turn.astype(np.float64)).T


def _back(table, row: np.ndarray) -> np.ndarray:
    """A 1,024-number vector that `table.project` turns into `row`."""
    return table.centre + _undo(table) @ row


@pytest.fixture(scope="module")
def bank():
    return bank_mod.bank()


@pytest.fixture(scope="module")
def prepared():
    return prepared_mod.prepared()


def test_the_shipped_tables_belong_together(bank):
    n = len(bank.names)
    assert len(bank.explain) == len(bank.everyday) == n == len(set(bank.names))
    assert len(bank.vq) == len(bank.questions) == len(bank.owner)
    assert all(text.strip() for text in bank.explain)


def test_a_plain_sentence_changes_with_the_amendment(bank):
    """道交§35 went on naming the old fine above cards with the new one (2026-12-30)."""
    at = {name: i for i, name in enumerate(bank.names)}
    fine = at["道路交通管理處罰條例", "第35條"]
    assert "15000元到90000元" in bank.plain(fine, date(2026, 10, 30))
    assert "18000元到120000元" in bank.plain(fine, date(2026, 10, 31))
    leave = at["性別平等工作法", "第15條"]
    assert "8星期" in bank.plain(leave, date(2026, 12, 31)) and "14星期" in bank.plain(leave, date(2027, 1, 1))
    for name, (start, _) in bank.updates.items():
        assert name in at
        if name in amendments():
            assert start == amendments()[name]["in_force_from"]


def test_an_everyday_question_finds_its_own_article(bank):
    rng = np.random.default_rng(1223)
    lost = []
    for i in rng.choice(len(bank.questions), 60, replace=False):
        hits, similarity = bank.search(bank.questions[i], 10, _back(bank, bank.vq[i] * bank.scale))
        assert similarity > .95
        if bank.names[bank.owner[i]] not in {(h.law, h.article) for h in hits}:
            lost.append(bank.questions[i])
    assert len(lost) <= 1, lost


def test_without_an_embedder_words_still_find_the_article(bank):
    hits, similarity = bank.search("退租後房東說牆壁髒了要扣押金", 10)
    assert similarity == 0.0
    assert hits and all(h.explain for h in hits)
    assert any(h.law in ("民法", "租賃住宅市場發展及管理條例") for h in hits)


def test_no_embedding_when_retrieval_is_words_only():
    assert bank_mod.embed("房東不退押金") is None       # conftest switches it off


def test_every_article_of_the_bank_and_of_every_prepared_answer_opens(bank, prepared, shipped_conn):
    rng = np.random.default_rng(7)
    names = {bank.names[i] for i in rng.choice(len(bank.names), 300, replace=False)}
    for item in prepared.items:
        names |= {tuple(a) for a in item["arts"]}
        names |= {tuple(a) for p in [*item["points"], *item["limit"]] for a in p["a"]}
    missing = [name for name in names if open_article(*name, shipped_conn) is None]
    assert not missing


def test_a_prepared_question_is_answered_and_its_look_alikes_are_not(prepared):
    wrong, silent, traps = [], [], 0
    for item_no, row in enumerate(np.flatnonzero(np.r_[True, prepared.owner[1:] != prepared.owner[:-1]])):
        item = prepared.items[item_no]
        first = prepared.match(item["q"], _back(prepared, prepared.rows[row]))[0]
        if first.sure < prepared_mod.SURE:
            silent.append(item["q"])
        elif first.item is not item:
            wrong.append((item["q"], first.item["q"]))
    assert not wrong and not silent
    for row in np.flatnonzero(~prepared.fits):
        own = prepared.items[prepared.owner[row]]
        text = own["not"][int(row - np.flatnonzero((prepared.owner == prepared.owner[row]) & ~prepared.fits)[0])]
        first = prepared.match(text, _back(prepared, prepared.rows[row]))
        traps += bool(first and first[0].item is own and first[0].sure >= prepared_mod.SURE)
    assert traps == 0


def test_words_alone_suggest_a_prepared_answer_and_never_decide(prepared):
    matches = prepared.match("退租後房東不退押金,說牆壁髒了要扣錢", None)
    assert matches and all(m.sure == 0.0 for m in matches)


def test_the_match_is_shown_as_it_was_measured(prepared):
    # evals/RESULTS.md §16 was measured at this level; a looser one shows wrong answers
    assert prepared_mod.SURE >= .94
    assert len(prepared.items) == 352
