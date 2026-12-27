"""The page's answer, written by the 35B in one call and held to checked material.

The 9B could only be trusted to pick (dialogue/cards.py), and one question in six
got no answer because no prewritten card covers it. The 35B gets the same cards and
the full text of the nearest articles, settles who he is and what he wants to know,
picks cards and the deciding article, and writes three sentences at most. What the
code adds: a sentence with a figure that stands neither in the material nor in his
question is left out, and the articles are shown with their checked plain sentence.

No HTML and no GPU here: app.py renders `Written`, dialogue/llama_space.py runs the model.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from legal_agent.dialogue.cards import EACH, Card
from legal_agent.retrieval import bank as bank_mod

ARTICLES = 16           # with their text, in the prompt
TEXT = 360              # characters of each
_BLANK = re.compile(r"\s+")
LONGEST = 260           # an answer that runs on is cut at a sentence

PROMPT = """你替沒有法律背景的臺灣人找答案。下面有兩種材料：核對過的「卡片」（情況 → 答案）和「條文」，最後是他的問題。先想清楚他是誰、對方是誰、他真正想知道什麼，再照最後的格式寫。想的時候簡短：認出決定結果的那一條、確認方向沒有弄反，就動筆，不要反覆改稿。

規矩：
- 選卡片先看「情況」：身分、東西、發生的事和他的一樣，或只差不影響答案的細節，才選。用詞像但其實是別種情況、別種身分或角色相反的，不選。
- 選條文要選講到他那種情況的條件、期限、例外、金額或該由誰做的那一條，不選只講大原則的。清單裡沒有、但你確定是決定這件事的現行臺灣法條，就寫全名，例如 [民法第184條]。
- 短答在 110 字以內、最多三句。第一句直接回答他最想知道的事，後面寫關鍵的條件、期限或例外；他還問了第二件事，也用一句答。
- 短答的每一句都要是選出的條文或卡片寫的，不加它們沒有的期限、金額、機關或結論；只憑你自己點名的法條時，只寫你確定的那一點。
- 動筆前對一次方向：誰有權利、誰有義務、這個結果對他是有利還是不利、算錢時是加還是減，都不要弄反。他沒付錢拿到的東西不是買的；別人對他做的事不是他對別人做的事。
- 結果要看他沒說的事實時，寫「要看……：如果……就……」，不替他下定論。
- 清單裡沒看到，不等於法律沒有規定。某一點查不到，就不提那一點；只有本來就由雙方自己約定的事，才說「法律沒有強制，看你們怎麼約」。
- 不寫條號，用一般人的話，用臺灣的正體字。

===== 卡片 =====
{cards}

===== 條文 =====
{rules}

===== 他的問題 =====
{question}

===== 照這個格式寫五行，不要寫別的 =====
他是：他在這件事裡的身分和對方是誰，一個短句
他最想知道：一個短句，用「我」
卡片：看完就等於回答了他問的事的卡片編號，最多 3 個，最直接的放第一個，例如 [12][4]；沒有就寫 無
條文：決定他這件事的條文編號 1 或 2 個，例如 [R7][R2]；都沒有就寫 無
短答：直接寫答案；真的不確定就寫 無
"""


@dataclass
class Written:
    text: str = ""
    cards: list[Card] = field(default_factory=list)
    articles: list[tuple[str, str]] = field(default_factory=list)

    def plain(self) -> str:
        """For the chat state, and what the blind judges read."""
        lines = [self.text] if self.text else []
        for law, no in self.articles:
            lines.append(f"依據:{law}{no}:{sentence(law, no)}")
        if self.cards:
            lines.append("情況和你相近的說明")
        for card in self.cards:
            lines += [f"● {card.situation}", f"{card.text}({'、'.join(law + no for law, no in card.articles)})"]
        steps = self.steps
        return "\n".join(lines + (["現在怎麼做", *(f"{i}. {s}" for i, s in enumerate(steps, 1))] if steps else []))

    @property
    def steps(self) -> list[str]:
        return list(dict.fromkeys(s for card in self.cards for s in card.steps[:2]))[:3]


def sentence(law: str, no: str) -> str:
    """The checked plain sentence of an article, "" when there is none."""
    bank = bank_mod.bank()
    at = _places().get((law, no))
    return bank.explain[at] if at is not None else ""


def _places() -> dict[tuple[str, str], int]:
    bank = bank_mod.bank()
    if not hasattr(bank, "places"):
        bank.places = {tuple(name): i for i, name in enumerate(bank.names)}
    return bank.places


def material(choice: dict[int, Card], articles: list[tuple[str, str, str]]) -> tuple[str, str]:
    """`articles`: (law, 「第…條」, its text)."""
    cards = "\n".join(f"[{n}] {c.situation} → {c.text}" for n, c in choice.items() if c.situation)
    rules = "\n".join(f"[R{n}] {law}{no}：{_BLANK.sub(' ', text)[:TEXT]}（白話：{sentence(law, no)}）"
                      for n, (law, no, text) in enumerate(articles, 1))
    return cards, rules


def prompt(question: str, choice: dict[int, Card], articles: list[tuple[str, str, str]]) -> str:
    cards, rules = material(choice, articles)
    return PROMPT.format(cards=cards, rules=rules, question=question)


# ── figures ──
_DIGIT = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"兩": 2, "〇": 0}
_UNIT = {"十": 10, "百": 100, "千": 1000}
_FIGURE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*([百千]?[萬億]?)|([零〇一二兩三四五六七八九十百千萬億]+)"
                     r"(?=\s*(?:多|餘)?(?:天|日|週|個?月|年|歲|元|塊|小時|分鐘|倍|次|人|成|審|％|%))")


def _spoken(text: str) -> int:
    total = part = digit = 0
    for c in text:
        if c in _DIGIT:
            digit = _DIGIT[c]
        elif c in _UNIT:
            part += (digit or 1) * _UNIT[c]
            digit = 0
        else:
            total = (total + part + digit) * (10_000 if c == "萬" else 100_000_000)
            part = digit = 0
    return total + part + digit


def figures(text: str) -> set[float]:
    out = set()
    for number, unit, words in _FIGURE.findall(text):
        if words:
            out.add(float(_spoken(words)))
        else:
            value = float(number.replace(",", ""))
            for c in unit:
                value *= {"百": 100, "千": 1000, "萬": 10_000, "億": 100_000_000}[c]
            out.add(value)
    return out


_SMALL = {1.0, 2.0}     # 「兩個人」, 「一次」 say nothing


def _held(text: str, known: set[float]) -> str:
    """Without the sentences that carry a figure from nowhere."""
    parts = re.findall(r"[^。！？!?]+[。！？!?]*", text)
    kept = [p for p in parts if not (figures(p) - known - _SMALL)]
    out = ""
    for part in kept:
        if out and len(out) + len(part) > LONGEST:
            break
        out += part
    return out.strip()


_NAMES = ("他是", "他最想知道", "卡片", "條文", "短答")
_FIELD = re.compile(r"^\W*(" + "|".join(_NAMES) + r")\W*[:：]", re.M)
_NAMED = re.compile(r"([\u4e00-\u9fff]{2,30}?)\s*(第\s*\d+(?:-\d+)?\s*條(?:之\s*\d+)?)")


def fields(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    marks = list(_FIELD.finditer(text))
    for i, mark in enumerate(marks):
        after = marks[i + 1] if i + 1 < len(marks) else None
        out[mark[1]] = text[mark.end():after.start() if after else len(text)].strip()
    return out


def _article(name: str) -> tuple[str, str] | None:
    """「刑法第335條之1」 → the name the bank knows, or None."""
    m = _NAMED.search(name)
    if not m:
        return None
    law = {"刑法": "中華民國刑法", "憲法": "中華民國憲法"}.get(m[1], m[1])
    no = re.sub(r"\s", "", m[2])
    no = re.sub(r"條之(\d+)", r"-\1條", no)
    return (law, no) if (law, no) in _places() else None


def read(text: str, choice: dict[int, Card], articles: list[tuple[str, str, str]], question: str,
         done: bool = True) -> Written:
    got, out = fields(text), Written()
    if "條文" in got:            # the line before it is complete
        for number in re.findall(r"\[(\d+)\]", got.get("卡片", "")):
            card = choice.get(int(number))
            if card and card.situation and card not in out.cards and len(out.cards) < EACH:
                out.cards.append(card)
    if "短答" in got or done:
        for ref in re.findall(r"\[([^\[\]]+)\]", got.get("條文", "")):
            place = re.fullmatch(r"R(\d+)", ref.strip())
            name = None
            if place:
                n = int(place[1])
                name = articles[n - 1][:2] if 0 < n <= len(articles) else None
            else:
                name = _article(ref)
            if name and name not in out.articles and len(out.articles) < 2:
                out.articles.append(name)
        answer = re.sub(r"\s+", " ", got.get("短答", "")).strip()
        answer = re.sub(r"^（[^（）]*三句[^（）]*(?:（[^（）]*）[^（）]*)*）\s*", "", answer)
        if answer.startswith("（") and answer.endswith("）"):
            answer = answer[1:-1]
        if not done:            # the last sentence may still grow
            answer = "".join(re.findall(r"[^。！？!?]+[。！？!?]", answer))
        elif answer and answer[-1] not in "。！？!?）)」":       # cut off by the clock
            whole = "".join(re.findall(r"[^。！？!?]+[。！？!?]", answer))
            answer = whole or answer
        if not re.match(r"無\W*$|無法", answer):
            cards, rules = material(choice, articles)
            out.text = _held(answer, figures(cards + "\n" + rules + "\n" + question))
    return out
