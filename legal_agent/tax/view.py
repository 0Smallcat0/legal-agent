"""The tax tab: a typed description in, one HTML answer out."""
from __future__ import annotations

import datetime as dt
import re
from html import escape

from . import laws
from .advise import Advice, Finding, advise
from .case import Case, parse
from .params import SOURCES
from .ways import WAYS, YEAR_END, Way

EXAMPLES = [
    "我年薪 150 萬、股利 30 萬,太太年薪 90 萬,租房子一個月 2 萬 5,一個 3 歲小孩,爸爸 72 歲",
    "哥哥年薪 270 萬,我年薪 210 萬,媽媽 76 歲失能請外籍看護,給誰報比較省?",
    "爸媽想給我 1000 萬買房,要怎麼給才不用繳贈與稅?",
    "房子 4 年半前買 1000 萬,現在要賣 1500 萬,自住",
    "我接案寫程式一年 80 萬,客戶是國外公司,還有比賽獎金 10 萬",
    "爸爸過世,遺產 6000 萬,媽媽還在,三個小孩,有人說要拋棄繼承",
]

CSS = """
.taxcard .t {display:flex; justify-content:space-between; gap:10px; align-items:baseline}
.taxcard .save {color:var(--acc-green); white-space:nowrap}
.taxcard dl {margin:6px 0 0; font-size:var(--fs-body); line-height:1.75}
.taxcard dt {font-weight:600; float:left; clear:left; margin-right:8px}
.taxcard dd {margin:0 0 4px}
.taxcard details {margin-top:6px; font-size:var(--fs-meta)}
.taxcard summary {cursor:pointer; color:var(--muted)}
.taxcard blockquote {margin:6px 0; padding:8px 12px; border-radius:6px; line-height:1.7;
  background:var(--background-fill-secondary)}
.taxread {font-size:var(--fs-meta); color:var(--muted); line-height:1.8; margin:6px 0 10px}
"""

_CJK = r"[\u3400-\u9fff\uf900-\ufaff「」()%]"


def zh(text: str) -> str:
    """Full-width punctuation next to Chinese; numbers such as 1,234 stay as they are."""
    for half, full in ((",", "，"), (";", "；"), (":", "："), ("?", "？")):
        text = re.sub(rf"(?<={_CJK}){re.escape(half)}|{re.escape(half)}(?={_CJK})", full, text)
    return text.replace("(", "（").replace(")", "）")


def _say(text: str) -> str:
    return escape(zh(text))


def _law(way: Way) -> str:
    out = []
    for law, number, phrase in way.laws:
        d = laws.since(law)
        out.append(
            f'<blockquote><b>{escape(law)}第 {escape(number)} 條</b> '
            f'<a href="{laws.link(law, number)}" target="_blank" rel="noopener">全國法規資料庫</a>'
            f'（最後修正 {d[:4]}/{int(d[4:6])}/{int(d[6:])}）<br>{escape(laws.quote(law, number, phrase))}</blockquote>')
    if way.sources:
        out.append("<div>條文裡的金額是當初的基準數，之後照物價調整；現在的金額看這裡：</div>")
    for key in way.sources:
        name, url = SOURCES[key]
        out.append(f'<div>金額出處：<a href="{url}" target="_blank" rel="noopener">{_say(name)}</a></div>')
    return "".join(out)


def _card(way: Way, text: str = "", saving: int | None = None) -> str:
    badge = f'<span class="save">少 {saving:,} 元</span>' if saving else ""
    first = f'<div class="b">{_say(text)}</div>' if text else ""
    example = ""
    if way.example and not saving:
        example = f"<dt>例子</dt><dd>{_say(way.example()[0])}</dd>"
    return (
        f'<div class="seccard taxcard"><div class="t"><span>{_say(way.title)}</span>{badge}</div>{first}<dl>'
        f"<dt>誰能用</dt><dd>{_say(way.who)}</dd><dt>怎麼做</dt><dd>{_say(way.do)}</dd>{example}"
        f"<dt>期限</dt><dd>{_say(way.date)}</dd><dt>要準備</dt><dd>{_say(way.papers)}</dd>"
        f"<dt>不能越過的線</dt><dd>{_say(way.line)}</dd></dl>"
        f"<details><summary>法條原文和出處</summary>{_law(way)}</details></div>")


def _read(c: Case) -> str:
    if not c.read:
        return ""
    bits = ";".join(f"{k}:{v}" for k, v in c.read)
    out = f'<div class="taxread"><b>我讀到的</b> {_say(bits)}。'
    if c.assumed:
        out += f"<br><b>你沒寫、我先假設的</b> {_say(';'.join(dict.fromkeys(c.assumed)))}。"
    if c.unclear:
        out += f"<br><b>沒看懂、沒算進去的</b> {_say(';'.join(c.unclear))}。"
    return out + "<br>讀錯了就直接改上面那段話，再按一次。</div>"


def _browse() -> str:
    groups: dict[str, list[Way]] = {}
    for w in WAYS:
        groups.setdefault(w.group, []).append(w)
    return "".join(
        f'<details class="fold"><summary>{_say(g)}（{len(ws)} 種）</summary>{"".join(_card(w) for w in ws)}</details>'
        for g, ws in groups.items())


INTRO = ('<div class="empty-state"><b>答案會顯示在這裡</b>'
         "寫得越具體越準：每個人的年薪、年紀，有沒有租房、房貸、股利、長輩要照顧。沒有的不用寫。"
         "金額是程式照財政部公告算的，不是 AI 猜的。</div>")
CLOSING = ("這是試算,不是申報結果。綜合所得稅用 115 年度(116 年 5 月申報)的金額;接案和出租的費用率,財政部還沒公告 115 年度的,先用 114 年度。"
           "金額大或有爭議的,做之前可以依納稅者權利保護法第 7 條先書面問國稅局,6 個月內要回答。")


def render(c: Case, a: Advice) -> str:
    out = []
    if a.headline:
        out.append(f'<div class="verdict normal">{_say(a.headline)}</div>')
    out.append(_read(c))
    if a.notes:
        out.append('<div class="note">' + "<br>".join(_say(x) for x in a.notes) + "</div>")
    useful = [f for f in a.findings if not f.useless and not f.auto]
    soon = [f for f in useful if f.way.when == YEAR_END]
    later = [f for f in useful if f.way.when != YEAR_END]

    def cards(title: str, items: list[Finding]) -> None:
        if items:
            out.append(f'<h4 class="blockhead">{title}</h4>' + "".join(_card(f.way, f.text, f.saving) for f in items))

    cards("12/31 前要做的", soon)
    cards("你可以做的，省最多的在前面" if not soon else "其他可以做的", later)
    for title, items in (("報稅軟體會自動幫你選好的", [f for f in a.findings if f.auto]),
                         ("合法，但對你沒有用的", [f for f in a.findings if f.useless])):
        if items:
            rows = "".join(f"<p><b>{_say(f.way.title)}</b><br>{_say(f.text)}</p>" for f in items)
            out.append(f'<details class="fold" open><summary>{title}</summary>{rows}</details>')
    if a.topics and a.findings:
        out.append('<details class="fold"><summary>跟你問的可能有關的其他方法</summary>' + "".join(_card(w) for w in a.topics[:4]) + "</details>")
    elif a.topics:
        out.append('<h4 class="blockhead">跟你問的有關</h4>' + "".join(_card(w) for w in a.topics[:3]))
    out.append('<h4 class="blockhead">全部的合法節稅方法</h4>' + _browse())
    out.append(f'<p class="disclaimer">{_say(CLOSING)}</p>')
    return "".join(out)


def answer(question: str, today: dt.date | None = None) -> str:
    question = (question or "").strip()
    if not question:
        return INTRO + _browse()
    c = parse(question)
    a = advise(c, question, today)
    if c.foreign:
        amounts = "、".join(f"「{x}」" for x in c.foreign)
        return (f'<div class="verdict marginal">{_say(amounts + "是外幣,請換成新台幣再寫一次")}</div>'
                f'<div class="note">{_say("這裡只會算新台幣,也沒有匯率,所以這次什麼都沒有算。")}</div>' + render(c, a))
    if not (a.headline or a.findings or a.topics):
        return ('<div class="verdict marginal">這句話裡沒有讀到跟稅有關的金額或情況</div>'
                f'<div class="note">{_say("可以這樣寫:" + EXAMPLES[0])}<br>'
                f'{_say("這裡算得出來的:薪水、股利、房租、長照、接案、小生意、贈與、遺產、賣房子、海外所得、退休金。欠稅怎麼還、中獎、開發票的細節還沒有。")}</div>' + _browse())
    return render(c, a)
