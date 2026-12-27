"""The page's answer, written by the 35B in one call and held to checked material.

The 9B could only be trusted to pick (dialogue/cards.py), and one question in six
got no answer because no prewritten card covers it. The 35B gets the same cards and
the full text of the nearest articles, settles who he is and what he wants to know,
picks cards and the deciding article, and writes one sentence that answers him. Three
strict readers, each in a fresh context with the full articles, look for a fault in it;
unless they are sure enough it is rewritten once with what they found, read again, and
otherwise not shown. Everything else he reads (deadlines, sums, exceptions, steps) is
the checked text of what was picked: of 146 answers with three written sentences 47
held a legal mistake, and one sentence nobody read still 27 (evals/RESULTS.md §18).

No HTML and no GPU here: app.py renders `Written`, dialogue/llama_space.py runs the model.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from legal_agent.dialogue.cards import EACH, Card
from legal_agent.dialogue.plain_answer import in_taiwan_script
from legal_agent.retrieval import bank as bank_mod

ARTICLES = 16           # with their text, in the prompt
TEXT = 360              # characters of each
_BLANK = re.compile(r"\s+")
LONGEST = 160           # one that runs on is cut at a sentence
SECONDS_READING = 7     # what three readers take at once, and a rewrite with three more
SECONDS_AGAIN = 13

PROMPT = """你替沒有法律背景的臺灣人找答案。下面有兩種材料：核對過的「卡片」（情況 → 答案）和「條文」，最後是他的問題。先想清楚他是誰、對方是誰、他真正想知道什麼，再照最後的格式寫。想的時候簡短：認出決定結果的那一條、確認方向沒有弄反，就動筆，不要反覆改稿。

規矩：
- 選卡片先看「情況」：身分、東西、發生的事和他的一樣，或只差不影響答案的細節，才選。用詞像但其實是別種情況、別種身分或角色相反的，不選。
- 選條文要選講到他那種情況的條件、期限、例外、金額或該由誰做的那一條，不選只講大原則的。清單裡沒有、但你確定是決定這件事的現行臺灣法條，就寫全名，例如 [民法第184條]。
- 你只寫一句「直接回答」，60 字以內：他最想知道的事，可以還是不可以、要還是不要、歸誰、怎麼算。法律的細節不用你寫，選出的條文和卡片會整段放在你這句下面。
- 直接回答要從選出的條文或卡片推得出來。條文有例外、而他的情況可能就是那個例外時，用「原則上」。答案要看他沒說的事實時，寫「要看……：如果……，就……；如果不是，就……」，兩邊都交代，不替他下定論。他說過的事不要當成沒說。
- 動筆前對一次方向：誰有權利、誰要負擔、這個結果對他是有利還是不利、算錢時是加還是減。他沒付錢拿到的東西不是買的；別人對他做的事不是他對別人做的事；「自己有過失就少拿」講的是受害、要錢的那一方。
- 直接回答裡不寫期限、金額、條號和手續，也不說「法律沒有規定」：清單裡沒看到，不等於法律沒有規定。
- 用一般人的話，用臺灣的正體字。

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
直接回答：一句話；材料不夠、推不出來就寫 無
"""

READER = """你是替民眾審稿的臺灣律師。網站想把下面這「一句話」放在最上面回答一個沒有法律背景的人。放錯了，他會照著做而吃虧；不放沒有關係，下面還有核對過的條文可以看。所以只有挑不出毛病才放。

===== 他的問題 =====
{question}

===== 要審的一句話 =====
{said}

===== 這句話根據的條文（全文）和說明 =====
{basis}

===== 相近的其他條文 =====
{near}

===== 怎麼審 =====
一項一項找毛病。條文之外你確定知道的現行臺灣法律也要用上。
1 他沒說的事：這句話下定論的地方，是不是其實要看他沒講的事（契約成立了沒、是買還是送、是不是勞工、有沒有故意、對方有沒有過失、東西是誰的）？
2 對象和方向：誰能要求誰、誰要負擔，有沒有放錯人？「自己有過失就少拿」只適用受害、要錢的人。
3 要件和例外：條文的但書、例外、期限起算、人數或比例，有沒有因為漏掉而讓結論變成錯的？
4 說得太滿：「一定」「只有」「不用」「都」這類的話，條文真的這樣說嗎？
5 換了制度：有沒有把另一種假、另一種契約、另一種程序的規定拿來用？
6 切題：回答的是他問的事嗎？
想的時候簡短，抓最可能錯的那一點查清楚。最後只寫三行：
毛病：最嚴重的一點，一個短句；沒有就寫 無
判定：放 或 不放
把握：0 到 100，這句話完全正確、他照著做不會吃虧的可能性
"""
READERS = 3
SURE = 75               # mean of what the readers say; set on the 146 questions of evals/RESULTS.md §18

AGAIN = """審稿的律師說你的「直接回答」還不能放：
{faults}
照這些意見再想一次，他們說得對的就改，重寫「直接回答」。要靠他沒說的事才能確定的，寫「要看……：如果……，就……；如果不是，就……」。60 字以內，不寫期限、金額、條號，還是要回答他最想知道的事。真的沒把握就寫 無。只寫一行：
直接回答：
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


_NAMES = ("他是", "他最想知道", "卡片", "條文", "直接回答")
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


def read(text: str, choice: dict[int, Card], articles: list[tuple[str, str, str]], done: bool = True) -> Written:
    """The cards and articles a first turn picked. `Written.text` is for the sentence `talk` lets through."""
    got, out = fields(text), Written()
    if "條文" in got:            # the line before it is complete
        for number in re.findall(r"\[(\d+)\]", got.get("卡片", "")):
            card = choice.get(int(number))
            if card and card.situation and card not in out.cards and len(out.cards) < EACH:
                out.cards.append(card)
    if "直接回答" in got or done:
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
    return out


def lead(text: str, choice: dict[int, Card], articles: list[tuple[str, str, str]], question: str) -> str:
    """The sentence a finished turn wrote, without figures from nowhere; "" when there is none or the clock cut it off."""
    said = in_taiwan_script(_BLANK.sub(" ", fields(text).get("直接回答", "")).strip(" （）()"))
    if not said or re.match(r"無(?:\W|$)", said) or said[-1] not in "。！？!?":
        return ""
    cards, rules = material(choice, articles)
    return _held(said, figures(cards + "\n" + rules + "\n" + question))


def reader(said: str, answer: Written, articles: list[tuple[str, str, str]], question: str) -> str:
    """The prompt of one strict reader."""
    full = {(law, no): text for law, no, text in articles}
    basis = [f"{law}{no}：{_BLANK.sub(' ', full.get((law, no), ''))[:1200]}（白話：{sentence(law, no)}）" for law, no in answer.articles]
    basis += [f"說明（{card.situation}）：{card.text}" for card in answer.cards]
    near = [f"{law}{no}：{sentence(law, no)}" for law, no, _ in articles[:10] if (law, no) not in answer.articles]
    return READER.format(question=question, said=said, basis="\n".join(basis) or "（沒有選）", near="\n".join(near))


def verdict(replies: list[str]) -> tuple[float, list[str]]:
    """How sure the readers are (one that did not finish counts as 0), and the faults they name."""
    sure, faults = [], []
    for reply in replies:
        number = re.search(r"把握\W*[:：]\W*(\d+)", reply)
        sure.append(min(int(number[1]), 100) if number else 0)
        fault = re.search(r"毛病\W*[:：]\s*(.+)", reply)
        if fault and not re.match(r"無(?:\W|$)", fault[1].strip()):
            faults.append(fault[1].strip()[:200])
    return sum(sure) / len(sure) if sure else 0.0, list(dict.fromkeys(faults))


def talk(chat, chats, question: str, choice: dict[int, Card], articles: list[tuple[str, str, str]],
         left=lambda: float("inf")) -> Iterator[tuple[str, str]]:
    """(the first turn so far, the sentence that may be shown or ""). `chat(messages)` streams a reply,
    `chats([messages, ...])` returns several at once, `left()` is the seconds that remain."""
    messages, raw = [{"role": "user", "content": prompt(question, choice, articles)}], ""
    for raw in chat(messages):
        yield raw, ""
    picked, said = read(raw, choice, articles), lead(raw, choice, articles, question)
    for last in (False, True):
        if not said or left() < SECONDS_READING:
            return
        sure, faults = verdict(chats([[{"role": "user", "content": reader(said, picked, articles, question)}]] * READERS))
        if sure >= SURE:
            yield raw, said
            return
        if last or not faults or left() < SECONDS_AGAIN:
            return
        messages += [{"role": "assistant", "content": raw},
                     {"role": "user", "content": AGAIN.format(faults="\n".join("- " + f for f in faults))}]
        said = lead(([""] + list(chat(messages)))[-1], choice, articles, question)
