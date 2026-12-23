"""An answer the model cannot turn round: it only picks, it writes nothing.

Of 20 answers the 9B wrote itself 6 told the visitor something the wrong way
round, although the right article lay in front of it (evals/RESULTS.md §17); it
could not find its own mistakes either. So every sentence is written and
compared with the statute beforehand (`corpus/cards_v1.json`): a situation the
way people ask it, the direct answer, its articles, two next steps. For a
visitor's question the nearest cards go to the model, which answers with
numbers. The code shows those cards word for word, each under the situation it
was written for, so that a pick that does not fit can be seen as such.

No HTML and no Gradio here: app.py renders what `Answer` holds.
"""
from __future__ import annotations

import base64
import json
import re
import threading
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np

from legal_agent import config
from legal_agent.retrieval import bank as bank_mod
from legal_agent.retrieval import prepared as prepared_mod

DIM, SCALE = 256, 200.0
WHOLE, PART, PARTS = 24, 8, 3       # cards by the whole message, by each question in it, questions looked at
RULES = 8                           # plain article sentences behind them, for what no card covers
QUESTIONS, EACH, MOST = 4, 2, 5     # shown: questions answered, cards for each, cards together
NEAREST = 3                         # shown when no model can pick
# The second look (hf_llm.rescore): a reranker reads every candidate twice, with the
# question alone and with the whole message in front of it, and gives 0 to 1 each time.
WIDE, WIDE_PART = 60, 16            # what it reads: more than the model that picks can
FITS, FITS_WHOLE = .5, .6           # a picked card below both is about something else
SURE = .9                           # above it both times, a card nobody picked is brought in

PROMPT = """一個沒有法律背景的臺灣人問了下面的問題。你從已經核對過的「卡片」裡,挑出能回答他的。你只挑卡片,不自己寫法律。

===== 卡片(編號. 情況 → 答案)=====
{cards}

===== 條文說明 =====
{rules}

===== 他的問題 =====
{question}

===== 怎麼做 =====
照下面的格式寫,不要寫別的:

他是誰:(他在這件事裡是什麼人,對方是什麼人,一個短句)
問1:(他問的第一件事,一個短句,用他自己的話,用「我」)
選1:(1 或 2 個編號,最直接回答問1的放第一個,例如 [12][4]。都不能回答就寫「無」)
問2:(他真的還問了第二件事才寫;選2 同上。最多到 問4)

挑的規矩:
- 先看卡片的「情況」:人、東西、發生的事和他的一樣,或只差不影響答案的細節,才選。用詞像但其實是別種情況、別種身分、或角色相反的,不選。
- 第二個編號只在它補上第一個沒說的事時才加。說同一件事的只選一個。
- 有卡片就先選卡片;沒有合適的卡片,才選條文說明。
- 問句只寫他真的問的,他沒問的不要加。
"""


@dataclass(frozen=True)
class Card:
    situation: str                      # "" = the plain sentence of an article, no card
    text: str
    articles: tuple[tuple[str, str], ...]
    steps: tuple[str, ...] = ()


@dataclass
class Answer:
    groups: list[list[Card]] = field(default_factory=list)      # one per question of the visitor
    left: list[str] = field(default_factory=list)               # his questions no card answers
    loose: bool = False                                         # no card is about the same situation

    @property
    def cards(self) -> list[Card]:
        return [card for group in self.groups for card in group]

    @property
    def steps(self) -> list[str]:
        """Two for a single question, one or two for each of several."""
        heads = [group[0] for group in self.groups if group][:3]
        each = 2 if len(heads) < 3 else 1
        return list(dict.fromkeys(s for i, card in enumerate(heads) for s in card.steps[:2 if i == 0 else each]))

    def text(self) -> str:
        lines = []
        for card in self.cards:
            lines += [f"● {card.situation or '相關的規定'}",
                      f"{card.text}({'、'.join(law + no for law, no in card.articles)})"]
        steps = self.steps
        return "\n".join(lines + (["現在怎麼做", *(f"{i}. {s}" for i, s in enumerate(steps, 1))] if steps else []))


class Deck:
    def __init__(self) -> None:
        data = json.loads((config.CORPUS_DIR / "cards_v1.json").read_text(encoding="utf-8"))
        self.date = data["date"]
        self.cards = [Card(c["s"], c["t"], tuple((law, no) for law, no in c["a"]), tuple(c["n"])) for c in data["cards"]]
        raw = base64.b64decode((config.CORPUS_DIR / "cards_vectors_v1.txt").read_text(encoding="ascii"))
        # one row a card: vector of its situation + .6 of the vector of its answer
        self.rows = np.frombuffer(raw, np.int8).reshape(-1, DIM).astype(np.float32) / SCALE
        if len(self.rows) != len(self.cards):
            raise RuntimeError("cards and their vectors differ in length")

    def nearest(self, vec: np.ndarray, k: int) -> list[int]:
        return [int(i) for i in np.argsort(-(self.rows @ prepared_mod.prepared().project(vec)))[:k]]

    @lru_cache(maxsize=1)  # noqa: B019 - one instance per process
    def _words(self) -> dict:
        from legal_agent.retrieval.retriever import _tokenize

        return bank_mod._bm25([_tokenize(f"{c.situation} {c.situation} {c.text}") for c in self.cards])

    def by_words(self, text: str, k: int) -> list[int]:
        """Without an embedding: enough for the model to pick from, not to show unpicked."""
        from legal_agent.retrieval.retriever import _tokenize

        index, score = self._words(), np.zeros(len(self.cards), np.float32)
        for term in set(_tokenize(text)):
            if term in index:
                ids, weights = index[term]
                score[ids] += weights
        return [int(i) for i in np.argsort(-score)[:k] if score[i] > 0]


_LOCK = threading.Lock()


@lru_cache(maxsize=1)
def _deck() -> Deck:
    return Deck()


def deck() -> Deck:
    with _LOCK:
        return _deck()


_ASKS = re.compile(r"[?？]$|嗎|呢$|怎麼|如何|能不能|可不可以|是不是|有沒有|多少|誰|哪|幾")


def questions(text: str) -> list[str]:
    """The single questions of a long message, each with the sentence before it
    when it is too short to be found alone (「這樣合法嗎?」)."""
    text = re.sub(r"(?<=[\u4e00-\u9fff])[ \u3000]+(?=[\u4e00-\u9fff])", "\n", text)     # a space as the full stop
    parts = [p.strip() for p in re.findall(r"[^。!！?？\n;；]+[?？]?", text) if p.strip()]
    if len(parts) < 2:
        return []
    out = []
    for i, part in enumerate(parts):
        if _ASKS.search(part):
            out.append(parts[i - 1] + "," + part if len(part) < 14 and i else part)
    return out[:PARTS] if len(out) <= PARTS else [*out[:PARTS - 1], out[-1]]


def pools(found, latest: str = "") -> tuple[dict[int, Card], list[Card]]:
    """What the model may pick from, by number, and the longer list for the
    second look. `latest`: the message that continues a case, looked up on its
    own as well."""
    d = deck()
    if found.vec is None:
        order = dict.fromkeys(d.by_words(found.question, WHOLE + PART))
        wide = {}
    else:
        order, wide = dict.fromkeys(d.nearest(found.vec, WHOLE)), dict.fromkeys(d.nearest(found.vec, WIDE))
        for part in ([latest] if latest else []) + questions(latest or found.question):
            vec = bank_mod.embed(part)
            if vec is not None:
                near = d.nearest(vec, WIDE_PART)
                order.update(dict.fromkeys(near[:PART]))
                wide.update(dict.fromkeys(near))
    cards = [d.cards[i] for i in order]
    cards += [Card("", hit.explain, ((hit.law, hit.article),)) for hit in found.hits[:RULES]]
    return dict(enumerate(cards, 1)), [d.cards[i] for i in dict.fromkeys([*order, *wide])]


def pool(found, latest: str = "") -> dict[int, Card]:
    return pools(found, latest)[0]


def prompt(found, choice: dict[int, Card]) -> str:
    def refs(card: Card) -> str:
        return "、".join(law + no for law, no in card.articles)

    return PROMPT.format(
        cards="\n".join(f"[{n}] {c.situation} → {c.text}" for n, c in choice.items() if c.situation),
        rules="\n".join(f"[{n}] {c.text}({refs(c)})" for n, c in choice.items() if not c.situation),
        question=found.question)


_LINE = re.compile(r"(問|選)\s*(\d)\s*[:：]\s*(.*)")


def _his_words(question: str, message: str) -> bool:
    """Is this question really his? The model sometimes adds one."""
    def pairs(text: str) -> set[str]:
        text = re.sub(r"\W", "", text)
        return {text[i:i + 2] for i in range(len(text) - 1)}

    mine = pairs(question)
    return len(question) > 5 and len(mine & pairs(message)) >= .6 * len(mine)


def _lines(text: str, done: bool = True) -> tuple[dict[str, str], dict[str, list[int]]]:
    """Question number -> the question, and -> the numbers picked for it."""
    lines = text.splitlines()
    if not done:
        lines = lines[:-1]
    asked: dict[str, str] = {}
    picks: dict[str, list[int]] = {}
    for line in lines:
        m = _LINE.match(line.strip())
        if not m:
            continue
        if m[1] == "問":
            asked[m[2]] = m[3].strip(" ()（）")
        else:
            picks.setdefault(m[2], []).extend(int(x) for x in re.findall(r"\[(\d+)\]", m[3]))
    return asked, picks


def read(text: str, choice: dict[int, Card], message: str, done: bool = True) -> Answer:
    """The model's numbers -> the cards. While it is writing (`done` False) the
    last line is left out, because it may still grow."""
    asked, picks = _lines(text, done)
    answer, seen = Answer(), set()
    for number, wanted in list(picks.items())[:QUESTIONS]:
        have = [n for n in dict.fromkeys(wanted) if n in choice]
        if not have:
            if _his_words(asked.get(number, ""), message):
                answer.left.append(asked[number])
            continue
        have = [n for n in have if choice[n].situation] or have
        new = [n for n in have[:EACH] if n not in seen][:MOST - len(seen)]
        if new:
            seen.update(new)
            answer.groups.append([choice[n] for n in new])
    answer.left = answer.left[:2]
    return answer


def pairs(text: str, message: str) -> list[tuple[str, str]]:
    """What the second look reads in front of the cards, for each question the model named."""
    asked, picks = _lines(text)
    return [(asked[n], f"{message[:260]} 他問:{asked[n]}") for n in list(picks)[:QUESTIONS] if len(asked.get(n, "")) > 3]


def look_again(text: str, choice: dict[int, Card], message: str, wide: list[Card], scores) -> Answer:
    """`read`, with the second look: loose cards go out, a clearly better one
    comes in, and when nothing is the same case the one nearest card says so.
    `scores`: for each of `pairs(text, message)`, (question alone, whole message) of every card in `wide`."""
    asked, picks = _lines(text)
    answer, seen, spare, at = Answer(), set(), [], 0
    for number, wanted in list(picks.items())[:QUESTIONS]:
        mine = [choice[n] for n in dict.fromkeys(wanted) if n in choice]
        mine = ([card for card in mine if card.situation] or mine)[:EACH]
        if len(asked.get(number, "")) > 3:
            rows = dict(zip((card.situation for card in wide), scores[at], strict=True))
            at += 1
            fits = [c for c in mine if not c.situation or rows[c.situation][0] >= FITS or rows[c.situation][1] >= FITS_WHOLE]
            best = max(wide, key=lambda card: sum(rows[card.situation]), default=None)
            if best and min(rows[best.situation]) >= SURE and not any(
                    c.situation and (rows[c.situation][0] >= FITS or rows[c.situation][1] >= SURE) for c in fits):
                fits = [best, *[c for c in fits if c != best]][:EACH]
            spare += mine[:1]
            mine = fits
        if not mine:
            if _his_words(asked.get(number, ""), message):
                answer.left.append(asked[number])
            continue
        new = [card for card in mine if card not in seen][:MOST - len(seen)]
        if new:
            seen.update(new)
            answer.groups.append(new)
    if not answer.groups and spare:
        return Answer([spare[:1]], loose=True)
    answer.left = answer.left[:2]
    return answer


def nearest(found) -> Answer:
    """No model could pick: the nearest cards, said to be only that."""
    if found.vec is None or found.far:
        return Answer()
    d = deck()
    return Answer([[d.cards[i]] for i in d.nearest(found.vec, NEAREST)])
