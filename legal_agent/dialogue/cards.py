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
NEAREST, NEAR = 3, .9               # offered closed when no model can pick, and how near they must be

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
    maybe: list[Card] = field(default_factory=list)             # same subject, nobody checked that they fit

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

    def nearest(self, vec: np.ndarray, k: int, least: float = -9.0) -> list[int]:
        score = self.rows @ prepared_mod.prepared().project(vec)
        return [int(i) for i in np.argsort(-score)[:k] if score[i] >= least]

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
    parts = [p.strip() for p in re.findall(r"[^。!！?？\n;；]+[?？]?", text) if p.strip()]
    if len(parts) < 2:
        return []
    out = []
    for i, part in enumerate(parts):
        if _ASKS.search(part):
            out.append(parts[i - 1] + "," + part if len(part) < 14 and i else part)
    return out[:PARTS] if len(out) <= PARTS else [*out[:PARTS - 1], out[-1]]


def pool(found, latest: str = "") -> dict[int, Card]:
    """What the model may pick from, by number. `latest`: the message that
    continues a case, looked up on its own as well."""
    d, order = deck(), {}
    if found.vec is None:
        order = dict.fromkeys(d.by_words(found.question, WHOLE + PART))
    else:
        order = dict.fromkeys(d.nearest(found.vec, WHOLE))
        for part in ([latest] if latest else []) + questions(latest or found.question):
            vec = bank_mod.embed(part)
            if vec is not None:
                order.update(dict.fromkeys(d.nearest(vec, PART)))
    cards = [d.cards[i] for i in order]
    cards += [Card("", hit.explain, ((hit.law, hit.article),)) for hit in found.hits[:RULES]]
    return dict(enumerate(cards, 1))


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


def read(text: str, choice: dict[int, Card], message: str, done: bool = True) -> Answer:
    """The model's numbers -> the cards. While it is writing (`done` False) the
    last line is left out, because it may still grow."""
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


def nearest(found) -> Answer:
    """No model could pick. Distance finds the subject, not the side: 「買票被騙」
    lies next to 「把票加價賣掉」, 「我的狗咬人」 next to 「我的狗被咬」. So no card is
    given as the answer; the near ones are offered closed, by their situation."""
    if found.vec is None or found.far:
        return Answer()
    d = deck()
    return Answer(maybe=[d.cards[i] for i in d.nearest(found.vec, NEAREST, NEAR)])


CHEATED = "剛剛發現被詐騙匯款出去，現在馬上要做什麼？"
_CHEATED = re.compile(r"被\S{0,8}騙|受騙|遭詐|遇到詐騙|騙了?我|騙走|假的?\S{0,5}(?<!發)票")
_ONLINE = re.compile(r"網|匯|轉帳|投資|票|點數|賣家|詐騙|蝦皮|臉書|社團|保證金|求職|FB|IG|LINE", re.I)
_GONE = re.compile(r"(?:匯款|匯錢|轉帳|付款|付了?錢|付了).{0,12}(?:封鎖|失聯|消失|不見|人間蒸發|已讀不回)"
                   r"|(?:匯(?:過去|了)|收了我\S{0,4}(?:訂金|錢|款)).{0,10}(?:封鎖|失聯|消失|不見|人間蒸發)")
# 「投資群組叫我入金,現在領不出來」 「我媽接到假檢察官電話匯了錢」
_TRAP = re.compile(r"(?:投資|入金|群組|平台|平臺).{0,20}(?:領不出來|提不出來|不能出金|無法出金|不給出金|出不了金)"
                   r"|假(?:的)?(?:檢察官|警察|檢警|客服|公務員|法官|銀行)\S{0,20}(?:匯|轉帳|錢)"
                   r"|假冒.{0,15}(?:匯|轉走|轉帳|借錢)|保證金.{0,10}(?:提領|出金|領錢|領出)|(?:錢|存款)被(?:轉走|盜領)")
_NOT_HIS_LOSS = re.compile(r"賣(?!場|家)[^\s被]{0,3}假(?!匯)|買家說|客人|誤認|支票|劈腿|外遇|感情|檢舉|告我|被控|我(?:去)?假冒|警示|提款卡|拿去|幫\S{0,6}領|被告|我(?:去|是|有)?騙|騙了?(?:人|別人|他|她|對方|朋友|客人)")


def cheated(text: str) -> bool:
    """Has the writer lost money to a fraud? Then the first hour counts."""
    return bool(((_CHEATED.search(text) and _ONLINE.search(text)) or _GONE.search(text) or _TRAP.search(text))
                and not _NOT_HIS_LOSS.search(text))


def with_165(answer: Answer, text: str) -> Answer:
    """Someone cheated reads 165 and the police first, whatever was picked or not."""
    if not cheated(text) or "165" in answer.text():
        return answer
    first = next(card for card in deck().cards if card.situation == CHEATED)
    return Answer([[first], *answer.groups], answer.left, [c for c in answer.maybe if c is not first])
