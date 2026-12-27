"""One message, an answer at once: the page of the public Space.

The model on the Space misleads when it writes law itself, and its GPU time is
rationed by the host per visitor and day. So the page never depends on it:

1. a question that was answered beforehand gets that answer (retrieval/prepared.py);
2. any other gets the ten nearest articles, each with one plain sentence written
   beforehand (retrieval/bank.py), and up to three prepared questions to tap;
3. between the two stand the prewritten situations nearest to his own, picked by
   the model (dialogue/cards.py); when the visitor's GPU time is used up, by distance.

No HTML here and no Gradio: app.py renders what these functions return.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from legal_agent.data.lookup import open_article
from legal_agent.data.models import Statute
from legal_agent.retrieval import bank as bank_mod
from legal_agent.retrieval import prepared as prepared_mod

ARTICLES = 10           # shown
TOO_FAR = .30           # nearest everyday question below this: probably not about law
SMALL_TALK = .42        # and a message this short below this one: 「你好」, 「測試」
SAME_CASE = .40         # a later message nearer than this to the case continues it


@dataclass
class Found:
    question: str
    vec: np.ndarray | None
    hits: list[bank_mod.Hit]
    statutes: list[Statute]                 # same order and length as hits
    similarity: float                       # of the nearest everyday question; 0 = no embedding
    matches: list[prepared_mod.Match] = field(default_factory=list)

    @property
    def answer(self) -> dict | None:
        """The prepared answer to show straight away, or None."""
        first = self.matches[0] if self.matches else None
        return first.item if first and first.sure >= prepared_mod.SURE else None

    @property
    def small_talk(self) -> bool:
        return self.vec is not None and self.similarity < SMALL_TALK and len(self.question) < 12

    @property
    def far(self) -> bool:
        return self.vec is not None and self.similarity < TOO_FAR


def search(question: str, conn, k: int = ARTICLES, vec: np.ndarray | None = None) -> Found:
    question = question.strip()
    vec = bank_mod.embed(question) if vec is None else vec
    hits, similarity = bank_mod.bank().search(question, k + 5, vec)
    opened = [(hit, open_article(hit.law, hit.article, conn)) for hit in hits]
    opened = [(hit, statute) for hit, statute in opened if statute is not None][:k]
    matches = prepared_mod.prepared().match(question, vec)
    return Found(question, vec, [h for h, _ in opened], [s for _, s in opened], similarity, matches)


def with_text(question: str, vec: np.ndarray | None, conn, k: int) -> list[tuple[str, str, str]]:
    """The k nearest articles as (law, number, text), for a model that reads the law itself."""
    hits, _ = bank_mod.bank().search(question, k + 5, vec)
    opened = [(hit, open_article(hit.law, hit.article, conn)) for hit in hits]
    return [(hit.law, hit.article, statute.content) for hit, statute in opened if statute is not None][:k]


def without(found: Found, item_id: str | None) -> Found:
    """The same search with one prepared question ruled out by the visitor, and
    none shown straight away: he said the match was wrong."""
    return replace(found, matches=[replace(m, sure=0.0) for m in found.matches if m.item["id"] != item_id])


def continues(case: str, message: str) -> bool:
    """Is this message more about the same case, or another question?"""
    if len(message.strip()) < 25:
        return True
    a, b = bank_mod.embed(case), bank_mod.embed(message)
    if a is None or b is None:
        return True
    p = prepared_mod.prepared()
    return float(p.project(a) @ p.project(b)) >= SAME_CASE


def prepared_text(item: dict) -> str:
    """The prepared answer as plain text, for the chat state."""
    lines = [f"問:{item['q']}", f"答:{item['short']}"]
    lines += [f"- {p['t']}({'、'.join(law + no for law, no in p['a'])})" if p["a"] else f"- {p['t']}"
              for p in [*item["points"], *item["limit"]]]
    return "\n".join(lines)


def steps(case: str, statutes: list[Statute]) -> str:
    """The cheapest-first ladder for this case, from code, no model."""
    from legal_agent.dialogue import intake, solution
    from legal_agent.dialogue.flow import SessionState, skip_interview

    state = skip_interview(SessionState(), case)
    if state.problem_type == "noise":
        return solution.build_solution_ladder(state.collected_facts, retrieved=statutes, stance=state.stance).render()
    return solution.build_generic_ladder(
        state.collected_facts, retrieved=statutes, domain=intake.domain_of(state.problem_type),
        stance=state.stance).render()
