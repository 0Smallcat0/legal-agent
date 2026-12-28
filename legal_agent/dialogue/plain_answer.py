"""The answer a person reads first: where they stand, why, what to do next.

evals/realq scores the page, not the retrieval, and two things lost readers
there: the law that decides the question was often outside the searched corpus,
and the answer sat under statutes and headings. So:

1. the model NAMES the articles it thinks decide the question; code opens each
   one in the official text (data/lookup.py) and drops what does not exist;
2. the model answers from those texts plus the retrieved ones, plainly;
3. the citation check runs over the answer. A flagged citation is sent back once
   with the reason; a line that still carries one is taken out, never shown.

The model proposes, code decides what it may cite.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

from legal_agent import config
from legal_agent.anti_hallucination import verifier
from legal_agent.data.lookup import as_in_force, lookup_laws, open_article, timing_note
from legal_agent.data.models import Statute

MAX_NAMED = 10
MAX_SOURCES = 18

NAME_PROMPT = """你是熟悉臺灣現行法律的助理。讀下面這個人的問題,列出「決定答案」的條文,最多 10 條,最關鍵的放最前面。
- 先想清楚他一共問了幾件事,每一件都要有對應的條文。
- 有特別法就列特別法(例如勞動、租賃住宅、消費、道路交通、請假、移民、兩岸關係、債務清理),再列民法、刑法的一般規定。
- 牽涉時效、期限、程序(告訴期間、起訴、調解、強制執行)時,把那一條也列進來。
- 法規名稱寫官方全名,條號寫阿拉伯數字,例如 15-1。
只輸出 JSON:{{"articles":[{{"law":"民法","no":"184"}}]}}

問題:
{question}
"""

MORE_PROMPT = """你是熟悉臺灣現行法律的助理。下面是一個人的問題,和已經打開的條文。還缺哪些條文才能完整回答?最多 6 條。
- 他問的每一件事,都有條文可以回答嗎?
- 打開的條文裡有「依第幾條」「準用」「前條」「依某某法規」的,那一條也要看。
- 他是承租人、使用人或同住家人,不是所有人時,看有沒有準用的規定(例如民法第800-1條讓承租人準用相鄰關係)。
- 舊法時期發生的事,列施行法的條文。
- 不缺就輸出空的清單。
只輸出 JSON:{{"articles":[{{"law":"民法","no":"184"}}]}}

===== 已經打開的條文 =====
{articles}

===== 問題 =====
{question}
"""

ANSWER_PROMPT = """你在幫一個沒有法律背景的臺灣人看懂自己的處境。下面是他的問題,以及從全國法規資料庫逐字取出的條文。

【怎麼想(不要寫出來)】
- 他是哪一方?對他有利的是什麼、不利的是什麼?寫完再核對一次,不要把有利說成不利,也不要把不利說成有利。
- 他一共問了幾件事?每一件都要答到。
- 逐條讀條文的要件、但書和例外,再對他說的事實。他沒說、但會改變結論的事,放進最後一段。

【怎麼寫】用臺灣的繁體中文、白話、完整的短句,對著「你」說。不用粗體;一個英文字、一個簡體字都不要出現。照這五段,段落標題照抄:
先講結論
(第一句就回答他問的事:可以、不可以、多半可以、要看哪一件事。只問一件就寫 2 到 4 句。問了兩件以上,每一件一行,照他問的順序,寫成「他問的事,十個字以內:答案一到兩句」。不要用「視情況而定」代替答案。)
為什麼
(照他問的順序,2 到 4 點,每點一到三句:條文怎麼規定,套到你的情況是什麼意思。只講會決定答案的規定,不把相關條文全部列出來。每次提到條文都寫法規全名加條號,例如「民法第432條」,不要只寫「第432條」。
有三種以上的情形、項目、金額或對象要他對照自己是哪一種時,用一張表代替那幾句:寫成 | 開頭的表格,兩到三欄,最多六列,每格二十五字以內。沒有要對照的就不用表,全文最多一張。)
現在怎麼做
(3 到 5 步,用 1. 2. 3. 編號,從今天就能做、最省錢的開始。寫明找哪個單位或專線、帶什麼、要證明什麼。要請求錢的,列出能請求哪些項目。)
可以直接傳的話
(一段 60 到 150 字、他可以馬上貼給對方、主管、管委會、保險公司或申訴單位的話,用「我」的口氣,寫出他的事實、依據和要對方在哪一天前做什麼;不知道的日期、金額、名字用「○」。第一行先寫「傳給誰:」。不要替他承認對他不利的事。真的沒有對象可以傳,才省略這一段。)
什麼情況會不一樣
(1 到 3 點:哪個事實會讓結論翻過來。他沒問、但會讓他丟掉錢或權利的期限或陷阱,也放這裡。)

【規矩】
- 條號只能寫下面列出的;沒列出的條號、判決字號、函釋字號一律不寫。條文沒有寫的金額、天數、罰則,不要說成是條文規定的。
- 條文後面有括號的施行日期註記時,先對照今天的日期:還沒施行的規定不要說成現在的規定;會影響他的,說明什麼時候開始適用。
- 條文裡有和他有關的期限,一定要講,照條文的數字寫。
- 下面的條文和問題無關的,不要提。
- 寫「告訴乃論」「非告訴乃論」「公訴」之前,先在條文裡找到依據;找不到就不要寫。
- 他問的事下面的條文沒有直接規定時,仍然要給他答案:用你確定的法律知識講清楚,但不寫條號,並說要向哪個單位確認。他看不到這份條文清單,不要說「列出的條文沒有寫」「提供的條文」這種話。
- 條文放寬、限制、例外都要講對:「得」是可以、「應」是必須;兩種做法是「或」就不要叫他兩個都做。
- 有數字可以算的(金額、時數、天數、期間),替他算出來。
- 說他「不能」主張某個權利之前,先確認沒有準用或其他條文讓他可以。
- 對他不利的結果要老實講。不替他保證會贏。
- 有自傷或傷人的念頭時,第一段先請他打 1925 安心專線或 110,再回答法律問題。
- 問題後面有「他看完回答後接著說」時,結論先答他接著說的事;上一份回答有錯就直接改正。
- 全文 600 到 1100 字,小事就短。

===== 條文(逐字) =====
{articles}

===== 他的問題 =====
{question}
"""

REPAIR_PROMPT = """下面這份回答有幾處引用沒有通過查核。只改有問題的句子:改成條文真正的內容,或把那個引用拿掉。其他字句、段落標題和編號都照原樣保留,輸出改好的全文。

===== 沒通過的地方 =====
{problems}

===== 可以引用的條文(逐字) =====
{articles}

===== 原本的回答 =====
{answer}
"""

REVIEW_PROMPT = """你是資深的臺灣律師,正在校對助理寫給一般人的回答。拿它跟問題和逐字條文核對,有錯就改,然後輸出改好的全文(只輸出全文,不要寫評語)。
先照條文核對對錯,再看他讀不讀得懂:
1. 他是哪一方、對方是誰、事情的先後,有沒有看錯?有沒有把有利說成不利,或相反?
2. 他問的每一件事都直接回答了嗎?第一句是不是答案?
3. 每個條號後面說的內容,跟條文一字一句對得上嗎?但書、例外、要件有沒有漏掉會改變結論的?
4. 有沒有放了跟問題無關的條文?刪掉。有沒有更該講的規定、期限、計算漏了?補上。
5. 現在怎麼做:照做會不會害到他(例如錯過期限、自行扣款、承認對自己不利的事)?步驟夠具體嗎?
6. 一個沒學過法律的人,十秒內找得到他每個問題的答案嗎?問了兩件以上,結論要一件一行。拿掉不影響答案的條文和重複的話。該對照情形的地方有表格嗎(| 開頭,最多一張、三欄、六列)?
7. 「可以直接傳的話」能不能一字不改就貼出去?有沒有替他承認不利的事?
8. 句子有沒有沒頭沒尾、突然冒出數字的?補清楚或刪掉。
段落標題照原樣保留。條號只能用下面列出的。沒有錯的句子照留。全文 600 到 1100 字,小事就短。

===== 他的問題 =====
{question}

===== 條文(逐字) =====
{articles}

===== 助理的回答 =====
{answer}
"""

HEADINGS = ("先講結論", "為什麼", "現在怎麼做", "可以直接傳的話", "什麼情況會不一樣")


@dataclass
class PlainAnswer:
    text: str
    sources: list[Statute]
    verifications: list = field(default_factory=list)
    named: list[str] = field(default_factory=list)      # what the model asked for and code found
    not_found: list[str] = field(default_factory=list)  # asked for, does not exist here
    removed: list[str] = field(default_factory=list)    # lines taken out by the check

    @property
    def ok(self) -> bool:
        """Every part a reader needs is there, and the conclusion is not empty."""
        head = self.text.partition(HEADINGS[1])[0].replace(HEADINGS[0], "").strip()
        return all(h in self.text for h in HEADINGS[:3]) and len(head) >= 5


def _open_named(raw: str, conn) -> tuple[list[Statute], list[str]]:
    match = re.search(r"\{.*\}", raw, re.S)
    try:
        wanted = json.loads(match.group(0))["articles"] if match else []
    except (ValueError, KeyError, TypeError):
        wanted = []
    found: dict[tuple[str, str], Statute] = {}
    missing = []
    for item in wanted[:MAX_NAMED]:
        if not isinstance(item, dict):
            continue
        law, no = str(item.get("law", "")), str(item.get("no", ""))
        statute = open_article(law, no, conn)
        if statute is None:
            missing.append(f"{law}{no}")
        else:
            found[(statute.statute_id, statute.article_no)] = statute
    return list(found.values()), missing


def name_articles(question: str, llm: Callable[[str], str], conn) -> tuple[list[Statute], list[str]]:
    raw = getattr(llm, "short", llm)(NAME_PROMPT.format(question=question)) or ""
    return _open_named(raw, conn)


def _render(sources: list[Statute]) -> str:
    blocks = []
    for s in sources:
        note = timing_note(s)
        blocks.append(f"【{s.statute_id}{s.article_no}】\n{s.content}" + (f"\n({note})" if note else ""))
    return f"(今天是 {date.today().isoformat()})\n\n" + "\n\n".join(blocks)


def _flagged(answer: str, sources: list[Statute], conn) -> tuple[list, list]:
    found = verifier.verify_answer(answer, sources, corpus_conn=conn)
    return found, [v for v in found if v.flagged or not v.exists]


@lru_cache(maxsize=1)
def _simplified() -> dict:
    """Simplified characters that no Big5 text contains -> the Taiwan form.
    Built from OpenCC's STCharacters and TWVariants (Apache-2.0). Characters
    both scripts use (后, 里, 台) are left alone: only a phrase could decide them."""
    simplified, traditional = (config.CORPUS_DIR / "simplified_chars_v1.txt").read_text(encoding="utf-8").split()
    return str.maketrans(simplified, traditional)


def in_taiwan_script(text: str) -> str:
    return text.translate(_simplified())


# English that Taiwanese readers use as it is; any other word is a slip of the model.
_ENGLISH_OK = {"line", "email", "e-mail", "app", "atm", "pdf", "facebook", "ptt", "dcard", "google", "id", "ig"}


def _stray_english(text: str) -> list[str]:
    return sorted({w for w in re.findall(r"[A-Za-z][A-Za-z-]{2,}", text) if w.lower() not in _ENGLISH_OK})


def _cited_but_unopened(text: str, sources: list[Statute], conn) -> list[Statute]:
    """A real article of the look-up set that the model cited without asking
    for it: open it, so the check compares its text instead of deleting it."""
    have = {(s.statute_id, s.article_no) for s in sources}
    opened = {}
    for law in lookup_laws():
        for number in re.findall(re.escape(law) + r"第(\d+(?:-\d+)?)條", text):
            statute = open_article(law, number, conn)
            if statute and (statute.statute_id, statute.article_no) not in have:
                opened[statute.statute_id, statute.article_no] = statute
    return list(opened.values())


# A sentence that only makes sense after the one before it.
_LEANS_BACK = re.compile(r"^\s*(?:這項|這個|這條|這裡|這時|此項|此時|該條|該項|該規定|前述|上述|同條|其中|因此|所以)")


def _drop_sentences(text: str, raws: set[str]) -> tuple[str, list[str]]:
    """Take out the sentences that carry a rejected citation, a sentence that
    leaned on one of them, and a line (or table row) left empty by it."""
    kept, removed = [], []
    for line in text.split("\n"):
        if line.lstrip().startswith("|"):
            if any(r in line for r in raws):
                removed.append(line)
            else:
                kept.append(line)
            continue
        good, gone, after = [], [], False
        numbered = re.match(r"\s*\d+[.、]", line)
        for part in re.findall(r"[^。!?！？]*[。!?！？」]*", line):
            if not part:
                continue
            # A numbered point is about its first sentence; without it the rest hangs.
            after = (any(r in part for r in raws) or (after and bool(_LEANS_BACK.match(part)))
                     or bool(numbered and gone and not good))
            (gone if after else good).append(part)
        removed += gone
        rest = "".join(good)
        if gone and len(re.sub(r"[\s\d.、\-一二三四五]", "", rest)) < 6:
            continue
        kept.append(rest)
    return "\n".join(kept).strip(), removed


def _tidy(text: str) -> str:
    text = (text or "").translate(_simplified())
    text = re.sub(r"《([^《》]{2,40})》(?=第[\d一二三四五六七八九十百]+)", r"\1", text)   # the check reads the bare name
    text = re.sub(r"\*\*|__|^[ \t]*#{1,6}[ \t]*", "", text, flags=re.M)
    text = re.sub(rf"^[ \t]*【?({'|'.join(HEADINGS)})】?[ \t]*[:：]?[ \t]*$", r"\1", text, flags=re.M)
    at = text.find(HEADINGS[0])
    return re.sub(r"\n{3,}", "\n\n", text[at:] if at > 0 else text).strip()


def answer_plain(question: str, retrieved: list[Statute], llm: Callable[[str], str], conn) -> PlainAnswer:
    named, missing = name_articles(question, llm, conn)
    thorough = getattr(llm, "review", False)    # a backend that can afford two more calls
    if thorough and named:
        more, absent = _open_named(llm(MORE_PROMPT.format(articles=_render(named), question=question)) or "", conn)
        have = {(s.statute_id, s.article_no) for s in named}
        named += [s for s in more if (s.statute_id, s.article_no) not in have]
        missing += absent
    sources = {(s.statute_id, s.article_no): s for s in [*named, *map(as_in_force, retrieved)]}
    chosen = list(sources.values())[:MAX_SOURCES]
    articles = _render(chosen)
    text = _tidy(llm(ANSWER_PROMPT.format(articles=articles, question=question)))
    if thorough:
        reviewed = _tidy(llm(REVIEW_PROMPT.format(question=question, articles=articles, answer=text)))
        if all(h in reviewed for h in HEADINGS[:3]):
            text = reviewed
    chosen += _cited_but_unopened(text, chosen, conn)
    found, bad = _flagged(text, chosen, conn)
    english = _stray_english(text)
    if bad or english:
        problems = "\n".join(
            [f"- {v.citation.raw}:{v.reason}" for v in bad]
            + [f"- 「{w}」是英文,改成中文" for w in english])
        fixed = _tidy(llm(REPAIR_PROMPT.format(problems=problems, articles=articles, answer=text)))
        if all(h in fixed for h in HEADINGS[:3]):
            text = fixed
            found, bad = _flagged(text, chosen, conn)
    removed = []
    if bad:
        text, removed = _drop_sentences(text, {v.citation.raw for v in bad})
        found, _ = _flagged(text, chosen, conn)
    return PlainAnswer(text, chosen, found, [s.statute_id + s.article_no for s in named], missing, removed)
