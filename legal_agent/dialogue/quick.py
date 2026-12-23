"""One message, an answer at once: the page of the public Space.

evals/realq showed what the hosted 7B model does when it answers alone: it reads
clearly and misleads more often. And its GPU time is rationed by the host per
visitor and day. So the page never depends on it:

1. a question that was answered beforehand gets that answer (retrieval/prepared.py);
2. any other gets the ten nearest articles, each with one plain sentence written
   beforehand (retrieval/bank.py), and up to three prepared questions to tap;
3. only then the model writes a short answer from those articles, streamed, its
   citations checked by code; when the visitor's GPU time is used up, 1 and 2 stay.

No HTML here and no Gradio: app.py renders what these functions return.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

import numpy as np

from legal_agent.data.lookup import open_article, timing_note
from legal_agent.data.models import Statute
from legal_agent.dialogue.plain_answer import _drop_sentences, _flagged, _simplified
from legal_agent.retrieval import bank as bank_mod
from legal_agent.retrieval import prepared as prepared_mod

ARTICLES = 10           # shown
READ = 8                # given to the model
TOO_FAR = .30           # nearest everyday question below this: probably not about law
SMALL_TALK = .42        # and a message this short below this one: 「你好」, 「測試」
SAME_CASE = .40         # a later message nearer than this to the case continues it
REFERENCE = .55         # a prepared answer this near is given to the model to read
HEADINGS = ("先講結論", "為什麼", "現在怎麼做")

# The model first settles who is who, which article decides and what the exception
# is, and only then writes. Asked for the answer at once it put a conclusion first
# that its own reasons contradicted (evals/RESULTS.md §16).
ANSWER = "【回答】"
PROMPT = """你在幫一個沒有法律背景的臺灣人看懂自己的處境。只根據下面的條文{and_reference}回答他的問題。

===== 條文 =====
{articles}
{reference}
===== 他的問題 =====
{question}

===== 怎麼寫 =====
先寫【判斷】,再寫【回答】。

【判斷】給自己看,每行一句,很短:
提問的人是誰,對方是誰:
他真正想知道的事:
決定這件事的條文是哪一條,它的關鍵字句:
有沒有但書、例外或期限會改變結果:
所以對提問的人有利還是不利:

【回答】給他看,對著「你」說,結論一定要和上面的判斷一致:
先講結論
(1 到 3 句。第一句直接回答他問的事;條文不足以判斷就寫要看哪一件事實)
為什麼
(2 到 3 點。條文怎麼規定,套到他的情況是什麼意思。提到條文時寫法規全名加條號,例如「民法第184條」)
現在怎麼做
(3 步,用 1. 2. 3. 編號。寫他現在還做得到的事:要留什麼證據、找誰、期限)

規矩:只能寫上面列出的條號,和問題無關的條文不要提。條文沒有寫的金額、天數、刑責和機關一律不寫。不要叫他承認或同意對自己不利的事。用臺灣的繁體中文、白話、短句,不用粗體。【回答】全文 200 到 400 字。
"""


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
    """The prepared answer as plain text, for the model and for the chat state."""
    lines = [f"問:{item['q']}", f"答:{item['short']}"]
    lines += [f"- {p['t']}({'、'.join(law + no for law, no in p['a'])})" if p["a"] else f"- {p['t']}"
              for p in [*item["points"], *item["limit"]]]
    return "\n".join(lines)


def prompt(found: Found, earlier: str = "") -> str:
    near = found.matches[0] if found.matches and found.matches[0].similarity >= REFERENCE else None
    parts = []
    if near:
        parts.append("\n===== 相近問題的說明(已核對;他的情況不同的地方不要照抄) =====\n" + prepared_text(near.item))
    if earlier:
        parts.append(f"\n===== 上一次給他的回答 =====\n{earlier[:900]}")
    blocks = []
    for s in found.statutes[:READ]:
        text = s.content if len(s.content) <= 450 else s.content[:450] + "…(後略)"
        note = timing_note(s)
        blocks.append(f"【{s.statute_id}{s.article_no}】{text}" + (f"\n({note[:160]})" if note else ""))
    return PROMPT.format(and_reference="和已核對的說明" if near else "", articles="\n".join(blocks),
                         reference="\n".join(parts), question=found.question)


_NOTES = "【判斷】"
_ANSWER = re.compile(r"【回答】[::]?|^[ \t]*回答[ \t]*[::]?[ \t]*$", re.M)


def visible(text: str) -> str:
    """What the visitor may see of the model's text: nothing until its notes are done."""
    text = text.strip()
    parts = _ANSWER.split(text, maxsplit=1)
    if len(parts) == 2:
        return parts[1].strip()
    notes = text.startswith(_NOTES) or _NOTES.startswith(text) or ANSWER.startswith(text)
    return "" if notes else text


# What the model writes for a Taiwanese reader without noticing.
_WORDS = {"視頻": "影片", "信息": "訊息", "網絡": "網路", "短信": "簡訊", "賬": "帳", "舉報": "檢舉"}
_HEADING = re.compile(r"^[ \t]*【?(先講結論|結論|為什麼|原因|現在怎麼做|怎麼做)】?[ \t]*[::]?[ \t]*$", re.M)
_HEADING_IN_LINE = re.compile(r"^[ \t]*【?(?:先講結論|結論)】?[ \t]*是?[ \t]*[::][ \t]*(?=\S)", re.M)
_SAME_HEADING = {"結論": HEADINGS[0], "原因": HEADINGS[1], "怎麼做": HEADINGS[2]}


def tidy(text: str) -> str:
    text = re.sub(r"(?<=[怎什那這多])么", "麼", (text or "").translate(_simplified()))   # 么 alone is also a surname
    for wrong, right in _WORDS.items():
        text = text.replace(wrong, right)
    text = re.sub(r"\*\*|__|^[ \t]*#{1,6}[ \t]*", "", text, flags=re.M)
    text = re.sub(r"[《「]([^《》「」]{2,40}?)[》」](?=第[\d一二三四五六七八九十百]+)", r"\1", text)
    text = _HEADING_IN_LINE.sub(HEADINGS[0] + "\n", text)
    text = re.sub(rf"\A{HEADINGS[0]}\s*\n(?={HEADINGS[0]}\n)", "", text)
    text = _HEADING.sub(lambda m: _SAME_HEADING.get(m[1], m[1]), text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def check(text: str, found: Found, conn) -> tuple[str, int, list[Statute]]:
    """The citation check over the finished text -> (text without the sentences
    that failed it, how many went, the articles it still cites)."""
    sources = list(found.statutes)
    if found.matches and found.matches[0].similarity >= REFERENCE:
        have = {(s.statute_id, s.article_no) for s in sources}
        for law, no in found.matches[0].item["arts"]:
            statute = None if (law, no) in have else open_article(law, no, conn)
            if statute:
                sources.append(statute)
    seen, bad = _flagged(text, sources, conn)
    removed: list[str] = []
    if bad:
        text, removed = _drop_sentences(text, {v.citation.raw for v in bad})
        seen, _ = _flagged(text, sources, conn)
    cited = {(v.citation.statute_id, v.citation.article_no) for v in seen if not v.flagged}
    return text, len(removed), [s for s in sources if (s.statute_id, s.article_no) in cited]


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
