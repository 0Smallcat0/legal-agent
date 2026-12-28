"""Gradio demo — clinic-style legal consultation, with the gates as the trust layer.

The first tab IS the product, and it has three ways of working:

  * the public page (no local model; dialogue/quick.py): one message, an answer
    at once — a prepared answer when the question was answered beforehand, else
    the ten nearest articles with a plain sentence each. A ZeroGPU model then
    adds a short streamed answer while the visitor's GPU quota lasts; nothing
    else on the page needs it;
  * a local Ollama model: it interviews, then retrieves ONCE and writes the
    分析研判 beside the verbatim statutes and the low-cost-first ladder;
  * the owner's own ChatGPT plan (config.LLM_PROVIDER == "codex"): one message,
    one long plain answer.

Citation verification appears as a quiet line under the answer, not as the
headline: the user came for the answer; the gates are why it can be trusted.

Local:      python app.py
HF Spaces:  live at huggingface.co/spaces/NoirOAO/legal-agent-demo. Deploying is
            NOT a plain push of this repo — the Hub rejects the committed PNG
            and the free tier's ZeroGPU refuses a Space with no @spaces.GPU
            function. See docs/DEPLOY_SPACES.md for the branch that handles both.
"""
from __future__ import annotations

import os
import re
import threading
from collections.abc import Iterator
from functools import partial
from html import escape
from pathlib import Path

import gradio as gr
from starlette.responses import HTMLResponse
from starlette.routing import Route

from legal_agent import config
from legal_agent.anti_hallucination.honesty import grade_honesty, lexicon_hit
from legal_agent.anti_hallucination.verifier import verify_answer
from legal_agent.data.bootstrap import ensure_corpus
from legal_agent.data.database import connect
from legal_agent.data.lookup import lookup_laws, timing_note
from legal_agent.data.statute_text import mark_provisos
from legal_agent.dialogue import cards, outside, quick, written
from legal_agent.dialogue.codex_llm import codex_llm, codex_path
from legal_agent.dialogue.flow import (
    SessionState,
    Stage,
    advance_to_plain,
    advance_to_stage3,
    handle_turn,
    handle_turn_smart,
    skip_interview,
)
from legal_agent.dialogue.intake import FIELD_LABELS
from legal_agent.dialogue.ollama_llm import ollama_available, ollama_llm
from legal_agent.retrieval import bank as bank_mod
from legal_agent.retrieval import prepared as prepared_mod
from legal_agent.retrieval.retriever import retrieve_scored
from legal_agent.tax import view as tax_view

# ── content ──────────────────────────────────────────────────────────────────
GREETING = (
    "請描述你遇到的問題。例:退租後房東不退押金、公司用責任制不給加班費、"
    "網購瑕疵品賣家不退款、樓上半夜噪音。"
)

# A deliberately-broken sample answer mirroring the live 8B model's README-demo
# output: one wrong amount and one TYPO'd statute name (公寀≠公寓) must be
# flagged, while 噪音管制法第8條 is in the corpus and must PASS (so the tab copy
# must not promise three flags).
SAMPLE_BAD_ANSWER = (
    "依社會秩序維護法第72條,深夜喧嘩可處新臺幣六萬元以下罰鍰。"
    "另依噪音管制法第8條及公寀大廈管理條例第16條,亦有相關管制。"
)
SAMPLE_GOOD_ANSWER = (
    "依社會秩序維護法第72條,製造噪音或深夜喧嘩妨害公眾安寧、不聽禁止者,"
    "可處新臺幣一萬元以下罰鍰。"
)
# A second broken sample, from the everyday-law side of the corpus. ALL THREE
# defects are ones the verifier actually catches — a demo must not advertise
# a catch it cannot make: an invented fine (§7 caps the deposit and prescribes
# no 罰鍰), the 七日 hesitation period claimed as 十四日, and a nonexistent
# article number.
SAMPLE_BAD_ANSWER_2 = (
    "依租賃住宅市場發展及管理條例第7條,房東不退押金可處新臺幣五萬元罰鍰;"
    "依消費者保護法第19條,網購商品得於十四日內退回解約;"
    "另依消費者保護法第99條,前述權利不得預先拋棄。"
)
# Retrieval tab default: a noise complaint, because that tab demonstrates the
# POINT-IN-TIME filter and 社維法§72's current slice took effect 2025-06-11.
DEFAULT_QUERY = "深夜喧嘩爭吵 半夜 幾乎每天 公寓大廈 管理委員會"
# Everyday queries for the same tab — they show corpus breadth (rent, labor,
# consumer, inheritance), where the date makes no difference.
RETRIEVAL_EXAMPLES = [
    ["退租後房東不退押金,說要抵違約金"],
    ["公司說責任制,加班沒有加班費"],
    ["網購買到瑕疵品,賣家不讓退貨"],
    ["父親過世,兄弟姊妹要分遺產"],
]

_TIER_TEXT = {
    "normal": "充分——檢索到高相關法源",
    # Matches honesty.MARGINAL_PREFIX: the band means LOW RELEVANCE SCORE, not
    # 「no matching article」 — it fires on cases that did retrieve the right one.
    "marginal": "邊緣——檢索相關度偏低,請對照條文原文",
    "insufficient": "不足——資料庫未涵蓋,不作答",
}

# ── styling(theme + css are passed to launch() in Gradio 6) ─────────────────
FONT_STACK = [
    "Noto Sans TC", "PingFang TC", "Microsoft JhengHei", "system-ui", "sans-serif",
]

CSS = """
/* ── design tokens ─────────────────────────────────────────────────────────
   4-step type scale (was 6 sizes clustered in a 2px band) + semantic accents.
   Accents default to the light-mode (darker) shade; .dark brightens the
   BORDER/bar use so the strips stay visible on #171717. The ✓/✗ pills keep
   the darker fills (hardcoded below) because white pill-text needs them. */
:root {
  --fs-h1:22px; --fs-title:15px; --fs-body:14px; --fs-meta:12.5px;
  --acc-green:#2f7d4f; --acc-amber:#b07d24; --acc-red:#b3372f; --acc-blue:#3a5f8a;
  --muted:var(--body-text-color-subdued);
}
.dark {--acc-green:#4f9d6c; --acc-amber:#c99a3f; --acc-red:#cf5b52; --acc-blue:#5b83bd;}

.gradio-container {max-width:1100px; margin:0 auto;
  font-family:"Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif}
.gradio-container p, .gradio-container li {line-height:1.75}

.hero {padding:14px 0 2px}
.hero h1 {margin:0; font-size:var(--fs-h1); font-weight:600; letter-spacing:.02em}
.hero .sub {margin:6px 0 0; font-size:var(--fs-body); color:var(--muted)}
.hero .meta {margin:4px 0 0; font-size:var(--fs-meta); color:var(--muted)}
.disclaimer {font-size:var(--fs-meta); color:var(--muted); margin-top:14px}

.verdict {border:1px solid var(--border-color-primary); border-left-width:3px;
  border-radius:6px; padding:9px 14px; font-weight:600; font-size:var(--fs-title); margin:2px 0 10px}
.verdict.normal       {border-left-color:var(--acc-green)}
.verdict.marginal     {border-left-color:var(--acc-amber)}
.verdict.insufficient {border-left-color:var(--acc-red)}

.note {border:1px solid var(--border-color-primary); border-radius:6px;
  padding:8px 14px; margin:10px 0; font-size:var(--fs-body); color:var(--muted)}

.cite-card {border:1px solid var(--border-color-primary); border-left:3px solid var(--acc-green);
  border-radius:6px; padding:10px 14px; margin:8px 0; transition:border-color .15s, background .15s}
.cite-card:hover {border-color:var(--muted); background:var(--background-fill-secondary)}
.cite-card.bad {border-left-color:var(--acc-red)}
.cite-card .ref {font-weight:600; font-size:var(--fs-title)}
/* axis marks are solid pills — white text on a dark-enough semantic fill,
   which fixes the dark-mode contrast failure of the old coloured text. */
.ax {font-size:var(--fs-meta); margin-left:8px; padding:1px 9px; border-radius:999px;
  color:#fff; white-space:nowrap; display:inline-block}
.ax.ok  {background:#2f7d4f}
.ax.bad {background:#b3372f}
.cite-card .why {margin-top:6px; font-size:var(--fs-body)}
.cite-card details {margin-top:6px; font-size:var(--fs-meta)}
.cite-card summary {cursor:pointer; color:var(--muted)}
.cite-card summary:hover {color:var(--body-text-color)}
.cite-card pre {white-space:pre-wrap; font-size:var(--fs-meta); border-radius:6px; padding:10px;
  margin-top:6px; background:var(--background-fill-secondary); line-height:1.7}

.retr-card {border:1px solid var(--border-color-primary); border-radius:6px;
  padding:9px 14px; margin:8px 0; transition:border-color .15s, background .15s}
.retr-card:hover {border-color:var(--muted); background:var(--background-fill-secondary)}
.retr-card .head {display:flex; justify-content:space-between; gap:8px; flex-wrap:wrap}
.retr-card .ref {font-weight:600; font-size:var(--fs-body)}
.retr-card .meta {font-size:var(--fs-meta); color:var(--muted)}
.retr-card .excerpt {font-size:var(--fs-meta); color:var(--muted); margin-top:3px}
.retr-card details {margin-top:5px; font-size:var(--fs-meta)}
.retr-card summary {cursor:pointer; color:var(--muted)}
.retr-card summary:hover {color:var(--body-text-color)}
.retr-card pre {white-space:pre-wrap; font-size:var(--fs-meta); border-radius:6px; padding:10px;
  margin-top:6px; background:var(--background-fill-secondary); line-height:1.7}
.bar {height:4px; border-radius:2px; background:var(--background-fill-secondary);
  margin-top:8px; overflow:hidden}
.bar > i {display:block; height:100%; background:var(--acc-blue)}

.compare {display:grid; grid-template-columns:1fr 1fr; gap:14px; align-items:start}
@media (max-width:860px){.compare {grid-template-columns:1fr}}
.compare .colhead {font-weight:600; font-size:var(--fs-body); margin:2px 0 4px; color:var(--muted)}

.statgrid {display:grid; grid-template-columns:repeat(2,minmax(0,1fr));
  gap:12px; margin:8px 0 6px}
@media (max-width:520px){.statgrid {grid-template-columns:1fr}}
.stat {border:1px solid var(--border-color-primary); border-radius:6px;
  padding:16px 10px; text-align:center; transition:border-color .15s}
.stat:hover {border-color:var(--muted)}
.stat .num {font-size:24px; font-weight:700; line-height:1.15}
.stat .lbl {font-size:var(--fs-meta); color:var(--muted); margin-top:6px; line-height:1.6}

.seccard {border:1px solid var(--border-color-primary); border-radius:6px;
  padding:10px 14px; margin:8px 0}
.seccard .t {font-weight:600; font-size:var(--fs-title); margin-bottom:4px}
.seccard .b {white-space:pre-wrap; font-size:var(--fs-body); line-height:1.8}
/* result hierarchy: the hard-law answer is emphasised, advisory/soft material recessed */
.seccard.primary {border-left:3px solid var(--acc-blue)}
.seccard.aux {background:var(--background-fill-secondary)}
.seccard.aux .t {color:var(--muted)}

.ladder {white-space:pre-wrap; font-size:var(--fs-meta); border-radius:6px; padding:12px;
  background:var(--background-fill-secondary); line-height:1.8}
.seccard {position:relative}
.seccard .to {font-size:var(--fs-meta); color:var(--muted)}
.seccard .copy {position:absolute; top:8px; right:10px; font-size:var(--fs-meta); padding:3px 12px;
  border:1px solid var(--border-color-primary); border-radius:6px; cursor:pointer}
table.cmp {width:100%; border-collapse:collapse; margin:8px 0; font-size:var(--fs-body); line-height:1.6}
table.cmp th, table.cmp td {border:1px solid var(--border-color-primary); padding:6px 9px;
  text-align:left; vertical-align:top}
table.cmp th {background:var(--background-fill-secondary); font-weight:600}
h4.blockhead {margin:16px 0 2px; font-size:var(--fs-title); font-weight:600; color:var(--body-text-color)}

/* empty state shown in the result column before the first consultation */
details.fold {border:1px solid var(--border-color-primary); border-radius:6px; padding:10px 14px; margin:8px 0;
  font-size:var(--fs-body)}
details.fold summary {cursor:pointer; font-weight:600}
details.fold p {white-space:pre-wrap}
.empty-state {border:1px dashed var(--border-color-primary); border-radius:8px;
  padding:22px 18px; color:var(--muted); font-size:var(--fs-body); line-height:1.9}
.empty-state b {display:block; color:var(--body-text-color); font-weight:600;
  font-size:var(--fs-title); margin-bottom:6px}
.empty-state ol {margin:6px 0 0; padding-left:20px}

/* found articles: the plain sentence first, the statute one tap away */
.law {border-top:1px solid var(--border-color-primary); padding:9px 0}
.law:first-of-type {border-top:0}
.law .ref {font-weight:600}
.law .ask {font-size:var(--fs-meta); color:var(--muted)}
.law details {font-size:var(--fs-meta); margin-top:3px}
.law summary {cursor:pointer; color:var(--muted)}
.law pre {white-space:pre-wrap; font-family:inherit; border-radius:6px; padding:10px; margin-top:6px;
  background:var(--background-fill-secondary); line-height:1.7}
.seccard ul, .seccard ol {margin:0; padding-left:20px}
.seccard li {margin:4px 0; line-height:1.8}
.why-ref {font-size:var(--fs-meta); color:var(--muted)}
.offer button {text-align:left !important; justify-content:flex-start !important; white-space:normal !important;
  font-weight:400 !important; line-height:1.6 !important}

/* bottom-align the retrieval control row so buttons line up with the input box */
.btnrow {align-items:flex-end}
/* chatbot fixed height relaxes on small screens */
@media (max-width:600px){.consult-chat {height:auto !important; max-height:62vh}}
/* Five tabs in one row made the whole page wider than a phone. */
@media (max-width:600px){
  .gradio-container .main {padding-left:12px !important; padding-right:12px !important}
  .tab-wrapper, .tab-container {max-width:calc(100vw - 24px)}
  .tab-container button {padding-left:4px !important; padding-right:4px !important; font-size:14px !important}
}

/* in-content loading indicator during the one-shot retrieval + LLM */
.loading {display:flex; align-items:center; gap:10px; padding:16px 4px;
  color:var(--muted); font-size:var(--fs-body)}
.spin {width:16px; height:16px; border-radius:50%; display:inline-block;
  border:2px solid var(--border-color-primary); border-top-color:var(--acc-blue);
  animation:spin .8s linear infinite}
@keyframes spin {to {transform:rotate(360deg)}}
@media (prefers-reduced-motion:reduce){.spin {animation:none}}
"""

HERO = """
<div class="hero">
  <h1>Legal Agent</h1>
  <p class="sub">花錢請律師之前,先把自己的處境搞懂:說出你遇到的事、回答幾個問題,就會看到適用的法條原文、白話說明,和從不花錢到上法院的處理步驟。</p>
  <p class="meta">免費、不用註冊 · 回答引用的每一條法條都拿官方條文查核過 · 附引用相同法條的法院判決供參考</p>
</div>
"""

FOOTER = """
<p class="disclaimer">這是參考工具,不是法律意見,也不能取代律師。法條逐字取自全國法規資料庫的官方公開資料
(18 部民生法規、3,758 條現行條文),參考判決取自司法院公開的 435 篇法院判決。資料庫沒有涵蓋的問題,系統會直接說不知道,不會硬答。</p>
"""

# Placeholder for the result column before the first consultation completes —
# tells the user what will appear here instead of leaving a blank void.
EMPTY_STATE = """
<div class="empty-state">
  <b>諮詢結果會顯示在這裡</b>
  完成左側問答、事實齊備後,系統會檢索一次並給出:
  <ol>
    <li>適用法源(逐字條文,依檢索排序)</li>
    <li>說明(法律明文 / 實務見解 / 分析研判)</li>
    <li>建議處理順序(低成本優先,訴訟最後)</li>
  </ol>
</div>
"""

# Shown in the result column while the one-shot retrieval + gates + LLM run, so
# the wait (Ollama can take seconds) is not a frozen blank panel.
LOADING_HTML = (
    '<div class="loading"><span class="spin"></span>檢索法源、逐筆查核並產生說明中…</div>'
)


LOADING_PLAIN_HTML = (
    '<div class="loading"><span class="spin"></span>正在找條文、寫回答、逐條核對,大約 2 分鐘,這一頁先不要關…</div>'
)

LOADING_QUICK_HTML = '<div class="loading"><span class="spin"></span>正在找…</div>'

EMPTY_STATE_QUICK = """
<div class="empty-state">
  <b>答案會顯示在這裡</b>
  <ol>
    <li>常見的問題有寫好的答案,馬上看得到</li>
    <li>其他問題先列出最相關的法律,每一條都有一句白話說明</li>
    <li>AI 從事先核對過的說明裡,挑出和你最像的情況,再告訴你現在怎麼做</li>
  </ol>
</div>
"""

# With a strong model the page is one answer, so the promise beside it says that.
EMPTY_STATE_PLAIN = """
<div class="empty-state">
  <b>回答會顯示在這裡</b>
  <ol>
    <li>結論:你問的每一件事,可以還是不可以</li>
    <li>為什麼:條文怎麼規定,套到你的情況</li>
    <li>現在怎麼做,和一段可以直接傳給對方的話</li>
  </ol>
</div>
"""


# ── data bootstrap ───────────────────────────────────────────────────────────
def ensure_db() -> None:
    """Idempotent: build the SQLite schema and load the corpus.

    The body moved to data/bootstrap.py so the terminal entry point and a fresh
    clone get the same one-call setup the web demo always had.
    """
    ensure_corpus(config.DB_PATH)


# ── html renderers ───────────────────────────────────────────────────────────
def _axis(label: str, ok: bool) -> str:
    mark = "✓" if ok else "✗"
    return f'<span class="ax {"ok" if ok else "bad"}">{label} {mark}</span>'


def _cite_cards(vs) -> str:
    if not vs:
        return "<p>(未偵測到法條或文號引用)</p>"
    cards = []
    for v in vs:
        axes = (
            _axis("存在", v.exists)
            + _axis("內容", v.content_match)
            + _axis("時效", v.in_force)
        )
        reason = v.reason.replace("corpus", "資料庫")   # display only; backend strings are load-bearing in tests/docs
        why = (
            f'<div class="why">{escape(reason)}</div>'
            if v.flagged
            else '<div class="why">可回溯至資料庫條文</div>'
        )
        details = ""
        if v.flagged and v.verbatim_source:
            details = (
                "<details><summary>條文原文</summary>"
                f"<pre>{escape(v.verbatim_source)}</pre></details>"
            )
        cards.append(
            f'<div class="cite-card{" bad" if v.flagged else ""}">'
            f'<span class="ref">{escape(v.citation.raw)}</span>{axes}{why}{details}</div>'
        )
    return "".join(cards)


def _tier_bar(tier: str) -> str:
    return f'<div class="verdict {escape(tier)}">{_TIER_TEXT.get(tier, escape(tier))}</div>'


def _retr_cards(scored, with_fulltext: bool = False) -> str:
    if not scored:
        return '<div class="verdict insufficient">檢索結果為空——系統不作答,不編造</div>'
    top = max(sc for _, sc in scored) or 1.0
    cards = []
    for s, sc in scored:
        # A 0.0 score is the honest lexical score of a candidate the DENSE or
        # LEXICON channel put here precisely because the user's words share nothing
        # with the article. Say which channel found it instead of inventing a
        # percentage for it.
        if sc <= 0.0:
            width = 100
            relevance = "語彙/語意比對命中(與提問無字面重疊)"
        else:
            width = max(4, round(sc / top * 100))
            relevance = f"字面相關度 {width}%"
        excerpt = escape(s.content[:56].replace("\n", " "))
        # The proviso (但書) is marked, not explained, so it does not read as more
        # law-coloured text. Verbatim slice, no interpretation; see
        # legal_agent/data/statute_text.py for the precision/recall it accepts.
        body = mark_provisos(s.content, '<mark class="proviso">', "</mark>", escape)
        fulltext = (
            f'<details><summary>條文全文</summary><pre>{body}</pre>'
            '<p class="meta">標示處為條文自帶的但書(「但…不在此限」),逐字擷取,'
            '本工具不判斷它是否適用於你的情形。</p></details>'
            if with_fulltext else ""
        )
        cards.append(
            '<div class="retr-card"><div class="head">'
            f'<span class="ref">{escape(s.statute_id + s.article_no)}</span>'
            f'<span class="meta">{escape(s.hierarchy_level)} · 生效 {escape(s.effective_from)}'
            f" · {escape(relevance)}</span></div>"
            f'<div class="excerpt">{excerpt}…</div>{fulltext}'
            f'<div class="bar"><i style="width:{width}%"></i></div></div>'
        )
    return "".join(cards)


_MD_EMPHASIS = re.compile(r"\*\*|__")
_MD_HEADING = re.compile(r"^[ \t]*#{1,6}[ \t]*", re.MULTILINE)


def _plain(text: str) -> str:
    """These cards show plain text, so the model's markdown reached the visitor
    as literal 「**」 and a lone 「###」 line (the deposit case on the Space)."""
    text = _MD_HEADING.sub("", _MD_EMPHASIS.sub("", text))
    return re.sub(r"\n{3,}", "\n\n", text)


def _clean_section(title: str, body: str) -> str:
    """Strip the model's markdown and the duplicated heading."""
    base = title.split("(")[0]
    text = _plain(body)
    for _ in range(3):
        text = text.strip().strip("*:：」「").strip()
        if text.startswith(base):
            text = text[len(base):]
    return text.strip()


def _sections_html(result) -> str:
    blocks = []
    for title, body, cls in (
        ("法律明文", result.law_section, "primary"),
        ("實務見解(非法律明文)", result.practice_section, "aux"),
        ("分析研判(模型推論)", result.analysis_section, ""),
    ):
        if body:
            blocks.append(
                f'<div class="seccard {cls}"><div class="t">{title}</div>'
                f'<div class="b">{escape(_clean_section(title, body))}</div></div>'
            )
    if not blocks:   # model skipped the headings — show the raw answer, flagged
        return (
            '<div class="note">模型未依三段格式作答,以下為原文。</div>'
            f'<div class="seccard"><div class="b">{escape(_plain(result.answer))}</div></div>'
        )

    # Reference judgments — deterministic join on the retrieved articles,
    # rendered code-side (the model never writes a case number).
    refs = getattr(getattr(result, "stage3", result), "related_judgments", ())
    if refs:
        from legal_agent.data.judgment_text import format_awards
        from legal_agent.retrieval.judgments import NO_AWARD_NOTE

        def _no_award_note(r) -> str:
            """Same words the CLI prints: a checkable fact about the 主文 and
            the 主文 itself, never a claim about who won."""
            if r.awards or not r.main_text:
                return ""
            verbatim = "".join(part.strip() for part in r.main_text.splitlines())
            return (
                f'<div class="note">{escape(NO_AWARD_NOTE)}{escape(verbatim)}</div>'
            )

        rows = "".join(
            # 案號 read verbatim from the judgment's own header — a jid is a
            # database key nobody can look up.
            f"<li>{escape(r.cite or r.jid)}({escape(r.case_type or '案由不明')})— "
            + (f"<b>{escape(format_awards(r.awards))}</b>｜" if format_awards(r.awards) else "")
            + f"同引 {escape('、'.join(r.matched))}"
            + _no_award_note(r)
            + "</li>"
            for r in refs
        )
        blocks.append(
            '<div class="seccard aux"><div class="t">相關裁判參考(個案見解,非法律明文,僅供參考)</div>'
            f'<div class="b"><ul>{rows}</ul></div></div>'
        )
    return "".join(blocks)


# ── 法律諮詢(clinic flow;Stages 1–2 rule-based, retrieval fires once) ───────
def _fresh_chat() -> list[dict]:
    where = ("\n\n回答由你自己的 ChatGPT 帳號產生,你寫的內容會送到 OpenAI;一題約 2 分鐘。"
             if _codex_ready() else "")
    return [{"role": "assistant", "content": GREETING + where}]


def _stub_llm(_prompt: str, why: str = "未連接語言模型,不產生推論。啟動本機 Ollama 後重新諮詢,可取得此段分析。") -> str:
    """No-model fallback: keep the three-section contract, add no citations,
    and say plainly what is and is not machine-generated."""
    return (
        "「法律明文」:未連接語言模型;適用條文見右欄「適用法源」,均為資料庫逐字內容。\n"
        "「實務見解」:(無)\n"
        f"「分析研判」:{why}"
    )


def _space_llm(prompt: str, short: bool = False) -> str:
    """The Space's model, with the no-model page as its failure mode.

    ZeroGPU refuses a call when the visitor's daily quota is below the
    requested duration (`gr.Error`, 「ZeroGPU quota exceeded」), and can fail
    in its queue. Neither is the visitor's problem to debug, and the
    deterministic half of the answer does not need the model."""
    try:
        return (_SPACE_LLM.short if short else _SPACE_LLM)(prompt)
    except Exception as exc:
        # gr.Error's str() is the repr of its message, quotes included.
        reason = str(getattr(exc, "message", None) or exc)
        return _stub_llm(
            prompt,
            f"模型這次沒有執行({reason[:300]}),不產生推論。"
            "每位訪客每天的 GPU 額度由 Hugging Face 決定,沒登入約 2 分鐘,登入免費帳號約 5 分鐘。"
            "下方條文與處理順序不受影響。",
        )


_space_llm.short = lambda prompt: _space_llm(prompt, short=True)


def _codex_ready() -> bool:
    return config.LLM_PROVIDER == "codex" and codex_path() is not None


def _analysis_llm():
    if _codex_ready():
        return codex_llm()
    if ollama_available(model=config.OLLAMA_MODEL):
        return ollama_llm()
    if _SPACE_LLM is not None:
        return _space_llm
    if ollama_available():
        model = config.OLLAMA_MODEL
        return lambda prompt: _stub_llm(
            prompt,
            f"本機 Ollama 有在跑,但還沒下載模型 {model}。在終端機執行 "
            f"`ollama pull {model}` 後重新諮詢,可取得此段分析。",
        )
    return _stub_llm


def _clean_ladder(text: str) -> str:
    """Display-side cleanup of CLI-oriented ladder text (emoji marker, variable name)."""
    return text.replace("👉 ", "").replace("letter_template", "存證信函範本")


def _quiet_verification(vs) -> str:
    """The citation-check line. Wording comes from the verifier so the web and
    the CLI cannot drift: the green sentence has to carry its own limits, and a
    limit stated in one surface only is a limit half-stated."""
    from legal_agent.anti_hallucination.verifier import verification_status_line

    line = f'<div class="note">{escape(verification_status_line(vs))}</div>'
    flagged = [v for v in (vs or []) if v.flagged]
    return line + (_cite_cards(flagged) if flagged else "")


def _assumptions_html(result) -> str:
    """Which seat this answer was written for, and which fields it never got.

    Both belong above the answer: a reader who cannot see the assumption cannot
    contradict it, and on the owner's own dispute (journal/, 2026-08-15) the
    whole page was written for the other side with nothing on it saying so.
    """
    text = getattr(result, "assumptions_text", "")
    if not isinstance(text, str) or not text:   # fakes in tests are Mocks
        return ""
    return f'<div class="note">{escape(text)}</div>'


_PARTS = ("先講結論", "為什麼", "現在怎麼做", "可以直接傳的話", "什麼情況會不一樣")
_COPY = ("navigator.clipboard.writeText(this.parentNode.querySelector('.b').innerText)"
         ".then(()=>{this.textContent='已複製'})")


def _body_html(body: str) -> str:
    """Plain text, except that lines of | cells | become a table."""
    out, rows, text = [], [], []

    def flush_text():
        if "".join(text).strip():
            out.append(f'<div class="b">{escape(chr(10).join(text).strip())}</div>')
        text.clear()

    def flush_rows():
        cells = [[c.strip() for c in row.strip().strip("|").split("|")] for row in rows]
        cells = [c for c in cells if not all(re.fullmatch(r":?-+:?", x) for x in c)]
        for i, row in enumerate(cells):
            tag = "td" if i else "th"
            cells[i] = "<tr>" + "".join(f"<{tag}>{escape(x)}</{tag}>" for x in row) + "</tr>"
        if cells:
            out.append(f'<table class="cmp">{"".join(cells)}</table>')
        rows.clear()

    for line in body.split("\n"):
        if line.lstrip().startswith("|"):
            flush_text()
            rows.append(line)
        else:
            flush_rows()
            text.append(line)
    flush_text()
    flush_rows()
    return "".join(out)


def _plain_result_html(result) -> str:
    """The page when a model answered: the answer first, everything that backs
    it one click away. Nothing is dropped, only folded."""
    plain = result.plain
    blocks, title, lines = [], "", []
    for line in [*plain.text.split("\n"), None]:
        if line is None or line.strip() in _PARTS:
            body = "\n".join(lines).strip()
            if body:
                cls = "primary" if title == _PARTS[0] else ""
                copy = (f'<button class="copy" onclick="{_COPY}">複製</button>' if title == _PARTS[3] else "")
                to = ""
                if copy and body.startswith("傳給"):     # who it is for; not part of what is pasted
                    to, _, body = body.partition("\n")
                    to = f'<div class="to">{escape(to)}</div>'
                blocks.append(f'<div class="seccard {cls}"><div class="t">{escape(title)}</div>{to}'
                              f"{copy}{_body_html(body)}</div>")
            title, lines = (line or "").strip(), []
        else:
            lines.append(line)
    cited = {(v.citation.statute_id, v.citation.article_no) for v in plain.verifications}
    used = [s for s in plain.sources if (s.statute_id, s.article_no) in cited]
    n = len(used)
    blocks.append(f'<div class="note">上面引用的 {n} 條條文都從全國法規資料庫的官方條文逐條核對過。'
                  '這是參考,不是律師意見。</div>')
    if used:
        rows = "".join(
            f"<p><b>{escape(s.statute_id + s.article_no)}</b><br>{escape(s.content)}</p>" for s in used)
        blocks.append(f'<details class="fold"><summary>看這 {n} 條的原文</summary>{rows}</details>')
    refs = getattr(result.stage3, "related_judgments", ())
    if refs:
        from legal_agent.data.judgment_text import format_awards

        rows = "".join(
            f"<p>{escape(r.cite or r.jid)}({escape(r.case_type or '案由不明')})"
            + (f" {escape(format_awards(r.awards))}" if format_awards(r.awards) else "") + "</p>"
            for r in refs)
        blocks.append(f'<details class="fold"><summary>引用相同條文的法院判決</summary>{rows}</details>')
    blocks.append('<details class="fold"><summary>所有處理管道和存證信函範本</summary>'
                  f'<div class="ladder">{escape(_clean_ladder(result.solution_text))}</div></details>')
    return "".join(blocks)


def _consult_result_html(result) -> str:
    if getattr(result, "plain", None) is not None:
        return _plain_result_html(result)
    if result.honesty_tier == "insufficient":
        return (
            _assumptions_html(result)
            + _tier_bar("insufficient")
            + f'<div class="note">{escape(result.answer)}</div>'
            + ('<div class="note">想知道怎麼合法少繳稅,請按上面的「合法節稅」。</div>'
               if any(f"屬於{law}," in result.answer for law in ("所得稅法", "遺產及贈與稅法")) else "")
            + '<h4 class="blockhead">一般性處理順序(不涉法條)</h4>'
            + f'<div class="ladder">{escape(_clean_ladder(result.solution_text))}</div>'
        )
    # A tier grades the RETRIEVAL. When the model returned nothing there is no
    # answer to be confident about, and a green 「充分」 bar over a blank page is
    # the worst thing this demo can show — so the failure takes the bar instead.
    parts = [
        _assumptions_html(result),
        _tier_bar(result.honesty_tier) if getattr(result, "model_output_ok", True)
        else '<div class="verdict insufficient">模型未產生回答——下方條文仍可直接閱讀</div>'
    ]
    if result.premise_flag:
        parts.append(
            '<div class="note">前提提醒:你的描述含法律結論斷言;以下以法規實際規定為準,而非附和。</div>'
        )
    # strict=False on purpose: an insufficient tier returns statutes with no
    # scores, and the panel should render what it has rather than raise.
    scored = list(zip(result.stage3.retrieved,
                      result.stage3.retrieval_scores or [], strict=False))
    parts.append('<h4 class="blockhead">適用法源(本次檢索,逐字)</h4>')
    parts.append(_retr_cards(scored, with_fulltext=True))
    parts.append('<h4 class="blockhead">說明</h4>')
    parts.append(_sections_html(result))
    parts.append('<h4 class="blockhead">建議處理順序(低成本優先,訴訟最後)</h4>')
    parts.append(f'<div class="ladder">{escape(_clean_ladder(result.solution_text))}</div>')
    parts.append(_quiet_verification(result.verifications))
    return "".join(parts)


def _ready_summary(state: SessionState) -> str:
    lines = ["事實已收集完成,開始檢索與診斷。", ""]
    lines += [
        f"・{FIELD_LABELS.get(k, k)}:{v}" for k, v in state.collected_facts.items()
    ]
    return "\n".join(lines)


def _consult_direct(message: str, history: list[dict], state: SessionState):
    """A strong model: the first message is answered as it stands, and every
    later message continues the same case until 「重新開始」."""
    message = (message or "").strip()
    if not message:
        yield history, state, gr.update(), ""
        return
    before = state if state.stage is Stage.READY_FOR_STAGE3 else None
    earlier = [h for h in history if h["role"] == "user"]
    history = [*history, {"role": "user", "content": message}]
    wait = {"role": "assistant", "content": "收到,大約 2 分鐘後好。這一頁先不要關。"}
    yield [*history, wait], state, LOADING_PLAIN_HTML, ""
    followup = ""
    if before is None:
        state = skip_interview(SessionState(), message)
    else:
        said = [_chat_text(h) for h in earlier[1:]]
        followup = "\n".join([*(f"他後來補充:{t}" for t in said),
                              f"上一份回答:\n{getattr(state, 'last_answer', '')}",
                              f"他看完回答後接著說:{message}"])
    conn = connect(config.DB_PATH)
    try:
        result = advance_to_plain(state, llm=codex_llm(), conn=conn, followup=followup)
    except Exception as exc:
        print(f"answer failed: {exc!r}")
        history.append({"role": "assistant", "content": "這次沒有產生回答。你打的字放回輸入框了,再按一次「送出」。"
                        "連續兩次都這樣,通常是 ChatGPT 額度用完,或 Codex 要重新登入(在終端機執行 codex login)。"})
        yield history[:-2] + history[-1:], (before or SessionState()), "", message
        return
    finally:
        conn.close()
    state.last_answer = result.answer
    history.append({"role": "assistant", "content": "回答好了,在右邊(手機在下面)。"
                    "還想問、或有事實要補充,直接在這裡接著寫;要問另一件事,先按「重新開始」。"})
    yield history, state, _consult_result_html(result), ""


def _chat_text(entry: dict) -> str:
    """Gradio 6 hands a message back as a list of parts."""
    content = entry["content"]
    if isinstance(content, str):
        return content
    return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)


def consult_step(message: str, history: list[dict], state: SessionState):
    """Streaming handler (generator): yields once per UI update so the result
    column can show a loading indicator during the one-shot retrieval + LLM."""
    if _codex_ready():
        yield from _consult_direct(message, history, state)
        return
    message = (message or "").strip()
    if not message:
        yield history, state, gr.update(), ""
        return
    new_case = ""
    if state.stage is Stage.READY_FOR_STAGE3:   # previous case closed — start anew
        history, state = _fresh_chat(), SessionState()
        # Say so, or the follow-up looks ignored when a fresh intake question appears.
        new_case = "(這是新的一件諮詢——上一件的結果仍在右側,按「重新開始」可清空)\n"

    # With a local model present the INTAKE is model-driven, as in the CLI.
    # Without one the scripted checklist runs, which keeps this demo working on
    # HF Spaces free CPU with no keys.
    history = [*history, {"role": "user", "content": message}]
    if not _codex_ready() and ollama_available(model=config.OLLAMA_MODEL):
        reply, state = handle_turn_smart(
            state, message, history, ollama_llm(fmt="json"),
        )
    else:
        reply, state = handle_turn(state, message)

    if state.stage is not Stage.READY_FOR_STAGE3:
        history.append({"role": "assistant", "content": new_case + reply})
        yield history, state, gr.update(), ""
        return

    # facts complete: replace the CLI-oriented ready-text with a plain summary,
    # show the loader, then run the one-shot retrieval + gates + ladder.
    history.append({"role": "assistant", "content": _ready_summary(state)})
    yield history, state, LOADING_HTML, ""
    llm = _analysis_llm()
    conn = connect(config.DB_PATH)
    try:
        if llm is _stub_llm or not config.PLAIN_ANSWER:
            result = advance_to_stage3(state, llm=llm, conn=conn)
        else:
            result = advance_to_plain(state, llm=llm, conn=conn)
    finally:
        conn.close()
    history.append({"role": "assistant", "content": "診斷完成,結果見右側。按「重新開始」可諮詢下一件。"})
    yield history, state, _consult_result_html(result), ""


# ── 公開頁:一句話進來,馬上有答案(dialogue/quick.py) ─────────────────────────
OFFERS = 3
_NOT_ADVICE = '<div class="note">這是參考,不是律師意見。</div>'


def _quick() -> bool:
    """The page a visitor without any local model gets."""
    return not _codex_ready() and not ollama_available(model=config.OLLAMA_MODEL)


def _card(title: str, inner: str, cls: str = "") -> str:
    return f'<div class="seccard {cls}"><div class="t">{escape(title)}</div>{inner}</div>'


def _full_text(statutes) -> str:
    rows = "".join(
        f"<p><b>{escape(s.statute_id + s.article_no)}</b><br>{escape(s.content)}"
        + (f"<br>({escape(timing_note(s))})" if timing_note(s) else "") + "</p>" for s in statutes)
    return f'<details class="fold"><summary>看這 {len(statutes)} 條的原文</summary>{rows}</details>' if rows else ""


def _prepared_html(item: dict, conn) -> str:
    from legal_agent.data.lookup import open_article

    def refs(pairs) -> str:
        names = "、".join(law + no for law, no in pairs)
        return f' <span class="why-ref">({escape(names)})</span>' if names else ""

    def points(rows, tag="ul") -> str:
        return f"<{tag}>" + "".join(f"<li>{escape(p['t'])}{refs(p['a'])}</li>" for p in rows) + f"</{tag}>"

    wanted = dict.fromkeys(tuple(a) for a in [*item["arts"], *(a for p in [*item["points"], *item["limit"]]
                                                               for a in p["a"])])
    statutes = [s for s in (open_article(law, no, conn) for law, no in wanted) if s]
    sources = "".join(f'<li><a href="{escape(x["u"])}" target="_blank" rel="noopener">{escape(x["t"])}</a></li>'
                      for x in item["src"])
    return "".join([
        f'<div class="note">你問的跟這一題一樣,答案已經先寫好:<b>{escape(item["q"])}</b><br>'
        f"AI 事先寫好,{escape(prepared_mod.prepared().date)} 拿官方條文逐條核對過。</div>",
        _card("先講結論", f'<div class="b">{escape(item["short"])}</div>', "primary"),
        _card("為什麼", points(item["points"])),
        _card("現在怎麼做", "<ol>" + "".join(f"<li>{escape(x)}</li>" for x in item["do"]) + "</ol>"),
        _card("期限", points(item["limit"])) if item["limit"] else "",
        _card("什麼情況會不一樣", f'<div class="b">{escape(item["depends"])}</div>') if item["depends"] else "",
        _full_text(statutes),
        f'<details class="fold"><summary>官方說明</summary><ul>{sources}</ul></details>' if sources else "",
        _NOT_ADVICE,
    ])


def _articles_html(found) -> str:
    rows = []
    for hit, s in zip(found.hits, found.statutes, strict=True):
        body = mark_provisos(s.content, '<mark class="proviso">', "</mark>", escape)
        note = timing_note(s)
        rows.append(
            f'<div class="law"><span class="ref">{escape(s.statute_id + s.article_no)}</span>'
            f'<div>{escape(hit.explain)}</div>'
            + (f'<div class="ask">常見的問法:{escape(hit.question)}</div>' if hit.question else "")
            + f"<details><summary>條文原文</summary><pre>{body}</pre>"
            + (f"<p>{escape(note)}</p>" if note else "") + "</details></div>")
    return _card(f"最相關的 {len(rows)} 條法律", "".join(rows)) if rows else ""


def _backing_html(case: str, statutes, conn) -> str:
    """Judgments on the same articles and the ladder, folded."""
    from legal_agent.data.judgment_text import format_awards
    from legal_agent.retrieval.judgments import related_judgments

    out = ""
    refs = related_judgments(list(statutes), conn=conn) if statutes else ()
    if refs:
        rows = "".join(
            f"<p>{escape(r.cite or r.jid)}({escape(r.case_type or '案由不明')})"
            + (f" {escape(format_awards(r.awards))}" if format_awards(r.awards) else "") + "</p>" for r in refs)
        out += f'<details class="fold"><summary>引用相同條文的法院判決</summary>{rows}</details>'
    ladder = escape(_clean_ladder(quick.steps(case, list(statutes))))
    return out + ('<details class="fold"><summary>從不花錢到上法院的處理管道,和存證信函範本</summary>'
                  f'<div class="ladder">{ladder}</div></details>')


def _picked_html(answer, status: str = "", picked: bool = True) -> str:
    """Cards written and checked beforehand, each under the situation it was written for."""
    rows = []
    for card in answer.cards:
        names = "、".join(law + no for law, no in card.articles)
        rows.append(f'<b>{escape(card.situation or "相關的規定")}</b><div class="b">{escape(card.text)}'
                    f' <span class="why-ref">({escape(names)})</span></div>')
    if not rows and not answer.maybe:
        return _card("你的情況", f'<div class="loading"><span class="spin"></span>{escape(status)}</div>', "primary") if status else ""
    left = "、".join(f"「{q}」" for q in answer.left)
    if left:
        rows.append(f'<div class="note">你還問了{escape(left)}。這一點沒有寫好的說明,請看下面的條文。</div>')
    if status:
        rows.append(f'<div class="loading"><span class="spin"></span>{escape(status)}</div>')
    elif rows:
        rows.append('<div class="why-ref">每一段都是事先寫好、拿官方條文核對過的'
                    + (";AI 只負責挑出和你最像的情況。實測 146 題,大約每六題有一題沒答到問的事。" if picked else "。")
                    + "粗體字寫的情況和你不一樣時,答案就可能不同。</div>")
    out = _card("和你最像的情況", "".join(rows), "primary") if rows else ""
    if answer.steps and not status:
        out += _card("現在怎麼做", "<ol>" + "".join(f"<li>{escape(x)}</li>" for x in answer.steps) + "</ol>")
    if answer.maybe:
        out += _card("題目相近的說明", '<div class="note">程式只看得出題目相近,分不出你是哪一邊。情況和你一樣的才點開。</div>'
                     + "".join(f'<details class="fold"><summary>{escape(card.situation)}</summary><div class="b">{escape(card.text)}'
                               f' <span class="why-ref">({escape("、".join(law + no for law, no in card.articles))})</span></div>'
                               f'<ol>{"".join(f"<li>{escape(x)}</li>" for x in card.steps)}</ol></details>' for card in answer.maybe))
    return out


def _written_html(answer, first=None, status: str = "") -> str:
    """The answer the 35B wrote, the checked sentences it rests on, then the checked cards nearest to the case.
    `first`: a card that goes above everything (someone who was cheated reads 165 first)."""
    def shown(card) -> str:
        names = "、".join(law + no for law, no in card.articles)
        return (f'<b>{escape(card.situation)}</b><div class="b">{escape(card.text)}'
                f' <span class="why-ref">({escape(names)})</span></div>')

    out = _card("先做這件事", shown(first), "primary") if first else ""
    waiting = f'<div class="loading"><span class="spin"></span>{escape(status)}</div>' if status else ""
    basis = "".join(f'<div class="law"><span class="ref">{escape(law + no)}</span><div>{escape(written.sentence(law, no))}</div></div>'
                    for law, no in answer.articles)
    said = f'<div class="b"><b>{escape(answer.text)}</b></div>' if answer.text else ""
    if said or basis or waiting:
        out += _card("你的情況" if said else "決定這件事的規定", said + basis + waiting
                     + (f'<div class="why-ref">{_WRITTEN_NOTE if said else _PICKED_NOTE}</div>' if not status else ""), "primary")
    if answer.cards:
        out += _card("情況和你相近的說明", "".join(shown(c) for c in answer.cards)
                     + '<div class="why-ref">粗體字寫的情況和你不一樣時,答案就可能不同。</div>')
    steps = list(dict.fromkeys([*(first.steps[:2] if first else ()), *answer.steps]))[:4]
    if steps and not status:
        out += _card("現在怎麼做", "<ol>" + "".join(f"<li>{escape(x)}</li>" for x in steps) + "</ol>")
    return out


_PICKED_NOTE = "AI 只負責挑出和你有關的條文和情況;每一段文字都是事先寫好、拿官方條文核對過的。"
_WRITTEN_NOTE = ("粗體那一句是 AI 看著條文寫的,三次審稿都覺得有把握才放上來,還是可能有錯;"
                 "其他文字是事先寫好、拿官方條文核對過的。"
                 "拿 78 題沒看過的問題測試,大約每六、七題有一題的說明有地方說反了或說得太滿。照著做之前,先點開條文看,或去問免費的法律扶助。")
_NOTHING = ('<div class="note">沒有找到直接講你這種情況的說明,所以不替你下結論。下面是最接近的法律;'
            '把發生了什麼事、你想要什麼多寫一兩句,會找得比較準。</div>')
_FAILED = "AI 這次沒有挑出來"


def _no_gpu_line(exc: Exception) -> str:
    reason = str(getattr(exc, "message", None) or exc)
    if "quota" in reason.lower():
        print(f"no GPU time: {re.sub('<[^>]+>', ' ', reason)[:200]}", flush=True)
        return ('<div class="note">今天的 AI 次數用完了,這次沒有 AI 替你挑答案。這是 Hugging Face 給的每日額度:沒登入約 2 分鐘,同一個網路的人一起算;'
                '登入免費帳號約 5 分鐘。寫好的答案和條文不受影響,可以一直問。</div>')
    print(f"stream failed: {exc!r}", flush=True)
    return f'<div class="note">{_FAILED},再按一次「送出」可以重試。</div>'


def _offers(found) -> list[str]:
    return [m.item["id"] for m in found.matches[:OFFERS]] if found else []


_HARM = re.compile("自殺|輕生|自殘|自我傷害|不想活|活不下去|想死(?!心)|去死|尋短|了結自己|結束(?:自己的)?生命")
# Above every answer and never left to a model: of three answers written to such a question, one named a helpline.
_CARE = ('<div class="seccard primary"><div class="t">先照顧好自己</div>你或身邊的人有傷害自己的念頭,'
         '現在就打 <b>1925</b> 安心專線,24 小時、免費,有人聽你說。有立即的危險,打 110 或 119。</div>')


# Between the part that changes while the model writes and the part that stays: the light page keeps the second.
_TAIL = "<!--tail-->"


def quick_step(message: str, history: list[dict], state: SessionState, chosen: str = "", refused: str = ""):
    """The public page. Yields (chat, state, answer, input box, offered ids, id of the prepared answer shown).
    `chosen`: a prepared question the visitor tapped. `refused`: the prepared answer he says is not his question."""
    message = (message or "").strip()
    if chosen:
        item = prepared_mod.prepared().by_id[chosen]
        history = [*history, {"role": "user", "content": item["q"]},
                   {"role": "assistant", "content": "這題的答案在右邊(手機在下面)。"}]
        conn = connect(config.DB_PATH)
        try:
            page = _prepared_html(item, conn)
        finally:
            conn.close()
        state = SessionState(stage=Stage.READY_FOR_STAGE3, user_text=item["q"], last_answer=quick.prepared_text(item))
        yield history, state, page, "", [], ""
        return
    if not message and not refused:
        yield history, state, gr.update(), "", None, None
        return

    case = state.user_text if state.stage is Stage.READY_FOR_STAGE3 else ""
    more = bool(case and not refused and quick.continues(case, message))
    question = case if refused else f"{case}\n補充:{message}" if more else message
    if refused:
        history = [*history, {"role": "user", "content": "不是這題,照我寫的回答。"}]
    else:
        history = [*history, {"role": "user", "content": message}]
    care = _CARE if _HARM.search(question) else ""
    yield history, state, care + LOADING_QUICK_HTML, "", [], ""

    conn = connect(config.DB_PATH)
    try:
        found = quick.search(question, conn)
        if found.small_talk and not case:
            history.append({"role": "assistant", "content": "把遇到的事寫一兩句就好,例如「退租後房東不退押金」。"})
            yield history, state, care + _empty_state(), "", [], ""
            return
        if more or refused:
            found = quick.without(found, refused)
        if found.answer:
            item = found.answer
            history.append({"role": "assistant", "content": "這題有寫好的答案,在右邊(手機在下面)。"
                            "不是你要問的,按「不是這題」。還有要補充的,直接接著寫。"})
            state = SessionState(stage=Stage.READY_FOR_STAGE3, user_text=question,
                                 last_answer=quick.prepared_text(item))
            yield history, state, care + _prepared_html(item, conn), "", _offers(found)[1:], item["id"]
            return

        state = SessionState(stage=Stage.READY_FOR_STAGE3, user_text=question)
        offers = _offers(found)
        said = "照同一件事接著回答,在右邊(手機在下面)。" if more else "找到的法律在右邊(手機在下面)。"
        history.append({"role": "assistant", "content": said + "還有要補充的,直接接著寫;要問別件事,先按「重新開始」。"})
        far = ('<div class="note">這個問題離資料庫裡的法律有點遠,下面是最接近的。換個說法、寫出發生了什麼事,會找得比較準。</div>'
               if found.far else "")
        far = care + far
        tax = ('<div class="note">想知道怎麼合法少繳稅、能省多少,上面的「合法節稅」會替你算。</div>'
               if any(s.statute_id in ("所得稅法", "遺產及贈與稅法") for s in found.statutes[:3]) else "")
        articles = _articles_html(found)
        tail = _TAIL + articles + tax + _backing_html(question, found.statutes, conn) + _NOT_ADVICE
        writers = [w for w in (outside.stream if outside.ready() else None, getattr(_SPACE_LLM, "pick", None),
                               getattr(_SPACE_LLM, "answer", None)) if w]
        choice = cards.pool(found, message if more else "")
        if not writers or not choice:
            answer = cards.with_165(cards.nearest(found), question)
            state.last_answer = answer.text()
            nothing = "" if answer.cards or answer.maybe else _NOTHING
            yield history, state, far + nothing + _picked_html(answer, picked=False) + tail, "", offers, ""
            return
        near = "、".join(f"「{card.situation}」" for card in list(choice.values())[:3] if card.situation)
        yield history, state, far + _picked_html(cards.Answer(), f"正在比對最接近的情況:{near}…") + tail, "", offers, ""
        if hasattr(_SPACE_LLM, "answer"):
            yield from _written_steps(question, found, choice, history, state, far, tail, conn)
            return
        answer, line = cards.Answer(), ""
        for i, writer in enumerate(writers):
            text, shown = "", 0
            try:
                for text in writer(cards.prompt(found, choice)):
                    part = cards.read(text, choice, question, done=False)
                    if len(part.cards) > shown:
                        shown = len(part.cards)
                        part = cards.with_165(part, question)
                        yield history, state, far + _picked_html(part, "還在找…") + tail, "", None, None
            except Exception as exc:    # quota, queue, GPU: what is there counts, or the nearest cards do
                if not cards.read(text, choice, question).cards:
                    if i + 1 < len(writers):
                        print(f"outside model failed, using the own one: {exc!r}", flush=True)
                        continue
                    line = _no_gpu_line(exc)
            answer = cards.read(text, choice, question)
            break
        picked = bool(answer.cards)
        if not picked:
            answer = cards.nearest(found) if line else cards.Answer()
        answer = cards.with_165(answer, question)
        if not answer.cards and not answer.maybe:
            line += _NOTHING
        state.last_answer = answer.text()
        yield history, state, far + line + _picked_html(answer, picked=picked) + tail, "", None, None
    finally:
        conn.close()


def _written_steps(question, found, choice, history, state, far, tail, conn):
    """The rest of `quick_step` when the Space runs the model that may write (dialogue/written.py)."""
    first = cards.with_165(cards.Answer(), question).cards
    first = first[0] if first else None
    articles = quick.with_text(question, found.vec, conn, written.ARTICLES)
    text, said, shown, line = "", "", None, ""
    try:
        for text, said in _SPACE_LLM.answer(question, choice, articles):  # noqa: B007 - used below
            part = written.read(text, choice, articles, done=False)
            if (len(part.articles), len(part.cards)) != shown and (part.articles or part.cards):
                shown = (len(part.articles), len(part.cards))
                yield history, state, far + _written_html(part, first, "正在寫一句直接的回答,核對過才會放上來…") + tail, "", None, None
    except Exception as exc:    # quota, queue, GPU: what is there counts, or the nearest cards do
        if not written.read(text, choice, articles).cards:
            line = _no_gpu_line(exc)
    answer = written.read(text, choice, articles)
    answer.text = said
    if answer.text or answer.cards or answer.articles:
        state.last_answer = answer.plain()
        page = _written_html(answer, first)
    else:
        near = cards.with_165(cards.nearest(found) if line else cards.Answer(), question)
        state.last_answer = near.text()
        line += "" if near.cards or near.maybe else _NOTHING
        page = _picked_html(near, picked=False)
    yield history, state, far + line + page + tail, "", None, None


def _with_offers(steps):
    """Turn the ids `quick_step` yields into button updates."""
    for chat_, state_, page, box, offers, shown in steps:
        if offers is None:
            buttons = [gr.update()] * (OFFERS + 2) + [gr.update()]
        else:
            items = prepared_mod.prepared().by_id if offers else {}
            buttons = [gr.update(visible=bool(offers))]
            buttons += [gr.update(value=items[offers[i]]["q"], visible=True) if i < len(offers)
                        else gr.update(visible=False) for i in range(OFFERS)]
            buttons += [gr.update(visible=bool(shown)), {"offers": offers, "shown": shown}]
        yield (chat_, state_, page, box, *buttons)


def send(message, history, state, _near):
    """The send button: the public page, or the two local ways of working."""
    if _quick():
        yield from _with_offers(quick_step(message, history, state))
    else:
        for step in consult_step(message, history, state):
            yield (*step, *[gr.update()] * (OFFERS + 3))


def _tap(index: int, history, state, near):
    yield from _with_offers(quick_step("", history, state, chosen=near["offers"][index]))


def say(message: str, case: dict, chosen: str, refused: str) -> Iterator[dict]:
    """The light page (web/index.html): `quick_step` without a chat or a session. The page keeps `case` and
    sends it back, so a restarted container loses nobody. Each step holds only what changed."""
    ids = prepared_mod.prepared().by_id
    if (chosen and chosen not in ids) or (refused and refused not in ids):
        return
    state = SessionState()
    if case.get("text"):
        state = SessionState(stage=Stage.READY_FOR_STAGE3, user_text=str(case["text"])[:12000],
                             last_answer=str(case.get("last") or "")[:12000])
    tail = None
    for chat_, state_, page, _box, offers, shown in quick_step(message[:4000], [], state, chosen, refused):
        step = {"case": {"text": state_.user_text or "", "last": state_.last_answer or ""}}
        if isinstance(page, str):
            if page.endswith(_empty_state()):        # small talk: say what to write
                page = page.removesuffix(_empty_state()) + f'<div class="note">{escape(chat_[-1]["content"])}</div>'
            step["top"], _, rest = page.partition(_TAIL)
            step["failed"] = _FAILED in page
            if rest != tail:
                step["tail"] = tail = rest
        if offers is not None:
            step["offers"] = [[i, ids[i]["q"]] for i in offers]
            step["shown"] = shown or ""
        yield step


# `gr.api` reads the types from here, and this file's annotations are strings.
say.__annotations__ = {"message": str, "case": dict, "chosen": str, "refused": str, "return": dict}


def _refuse(history, state, near):
    yield from _with_offers(quick_step("", history, state, refused=near["shown"]))


def _empty_state() -> str:
    if _codex_ready():
        return EMPTY_STATE_PLAIN
    return EMPTY_STATE_QUICK if _quick() else EMPTY_STATE


def _reset_all():
    return (*consult_reset(), gr.update(visible=False), *[gr.update(visible=False)] * OFFERS,
            gr.update(visible=False), {"offers": [], "shown": ""})


def consult_reset():
    return _fresh_chat(), SessionState(), _empty_state(), ""


# ── 引用查核(獨立工具,無模型) ────────────────────────────────────────────────
def check_citations(answer_text: str, as_of: str) -> str:
    conn = connect(config.DB_PATH)
    try:
        vs = verify_answer(answer_text or "", [], as_of_date=(as_of or None), conn=conn)
    except ValueError as exc:
        return f'<div class="note">{escape(str(exc))}</div>'
    finally:
        conn.close()
    flagged = sum(1 for v in vs if v.flagged)
    tone = "insufficient" if flagged else "normal"
    return (
        f'<div class="verdict {tone}">{len(vs)} 筆引用,{flagged} 筆有疑慮</div>'
        + _cite_cards(vs)
    )


# ── 法規檢索 ─────────────────────────────────────────────────────────────────
def _found_cards(query: str) -> str:
    conn = connect(config.DB_PATH)
    try:
        found = quick.search(query, conn)
    finally:
        conn.close()
    if not found.statutes:
        return '<div class="note">沒有找到。換個說法,寫出發生了什麼事。</div>'
    far = '<div class="note">離資料庫裡的法律有點遠,下面是最接近的。</div>' if found.far else ""
    return far + _articles_html(found)


def explore_retrieval(query: str, as_of: str) -> str:
    """No date: the question bank over every law here. With a date: the 18 laws
    whose earlier versions are kept, by the versioned index."""
    if not (as_of or "").strip() and (query or "").strip():
        return _found_cards(query)
    conn = connect(config.DB_PATH)
    try:
        scored = retrieve_scored(query or "", as_of_date=(as_of or None), conn=conn)
    except ValueError as exc:
        return f'<div class="note">{escape(str(exc))}</div>'
    finally:
        conn.close()
    # Graded exactly as Stage 3 grades it: the coverage veto (`query=`) and the
    # lexicon floor both apply, or this tab refuses questions the CLI answers.
    retrieved = [s for s, _ in scored]
    tier = grade_honesty(
        retrieved, [sc for _, sc in scored],
        lexicon_hit=lexicon_hit(retrieved, query or ""), query=query or "",
    )
    return _tier_bar(tier) + _retr_cards(scored)


def compare_timeslice(query: str) -> str:
    """現行 vs 2024-06-01 — 2025-06-11 生效的社維法§72 只應出現在左欄。"""
    conn = connect(config.DB_PATH)
    try:
        now = retrieve_scored(query or "", None, conn=conn)
        then = retrieve_scored(query or "", "2024-06-01", conn=conn)
    finally:
        conn.close()
    return (
        '<div class="compare">'
        f'<div><div class="colhead">現行</div>{_retr_cards(now)}</div>'
        f'<div><div class="colhead">基準日 2024-06-01</div>{_retr_cards(then)}</div>'
        "</div>"
        '<div class="note">失效或尚未生效的版本,於排序之前即被排除,不會成為候選。</div>'
    )


# ── 評測結果 ─────────────────────────────────────────────────────────────────
STATS = """
<div class="statgrid">
  <div class="stat"><div class="num">22 類 100%</div><div class="lbl">植入錯誤抓取率(零誤報)</div></div>
  <div class="stat"><div class="num">100%</div><div class="lbl">法條涵蓋率(含部分命中;嚴格 73%)</div></div>
  <div class="stat"><div class="num">435</div><div class="lbl">收錄判決(判賠金額逐字讀自主文)</div></div>
  <div class="stat"><div class="num">100%</div><div class="lbl">錯誤前提偵測(32/32)</div></div>
  <div class="stat"><div class="num">16/20 · 2/15</div><div class="lbl">範圍外拒答 / 語料內誤拒(兩個方向都量;少的 2 題問民事訴訟法,已補進語料)</div></div>
  <div class="stat"><div class="num">67% → 5%</div><div class="lbl">使用者只能盲信的引用比例(裸模型 vs 五閘門)</div></div>
</div>
"""


def load_results_md() -> str:
    path = config.PROJECT_ROOT / "evals" / "RESULTS.md"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "(尚未產生 evals/RESULTS.md;執行 evals/README.md 所列指令即可重現。)"


# ── layout ───────────────────────────────────────────────────────────────────
ensure_db()

# The Space's two backends load here, at startup: ZeroGPU places weights only
# outside a request, and with no Ollama to have built it, the dense index is
# embedded once per container. Local runs take neither branch. The model goes
# first: hf_llm imports `spaces`, which must precede the torch that
# sentence-transformers pulls in.
_SPACE_LLM = None
if config.LLM_PROVIDER == "hf":
    from legal_agent.dialogue import llama_space

    if llama_space.ready():
        try:
            _SPACE_LLM = llama_space.Model()
        except Exception as exc:    # then the 9B picks, as before
            print(f"{llama_space.MODEL_ID} not ready ({exc!r}), using {config.HF_MODEL}", flush=True)
    if _SPACE_LLM is None:
        from legal_agent.dialogue.hf_llm import hf_llm

        try:
            _SPACE_LLM = hf_llm()
        except Exception as exc:
            print(f"{config.HF_MODEL} not loaded ({exc!r}), using {config.HF_FALLBACK}", flush=True)
            _SPACE_LLM = hf_llm(config.HF_FALLBACK)
    print(f"language model ready: {_SPACE_LLM.model_id}", flush=True)


def _build_dense_index() -> None:
    from legal_agent.retrieval import dense

    conn = connect(config.DB_PATH)
    try:
        dense.ensure_index(conn)
        print("dense index ready, retrieval is hybrid")
    except Exception as exc:    # the page still works on BM25 alone
        print(f"dense index not built, retrieval is BM25 only: {exc}")
    finally:
        conn.close()


def _warm_up() -> None:
    try:
        prepared_mod.prepared()
        bank_mod.warm_up()
        print("question bank ready", flush=True)
    except Exception as exc:    # the page still ranks by words
        print(f"embedder not ready, ranking by words only: {exc!r}", flush=True)


if _quick():
    # In a thread; until it is done a question is ranked by its words. The old
    # dense index is NOT built here: the embedder answers one request at a time,
    # and embedding the corpus (578 s locally, RESULTS.md §12) would keep every
    # visitor waiting behind it.
    threading.Thread(target=_warm_up, daemon=True).start()
elif config.EMBED_BACKEND == "st":
    threading.Thread(target=_build_dense_index, daemon=True).start()


def _hero() -> str:
    if _codex_ready():
        return HERO.replace("、回答幾個問題,就會看到適用的法條原文、白話說明,和從不花錢到上法院的處理步驟。",
                            ",就會看到結論、理由、現在怎麼做,和一段可以直接傳給對方的話。")
    if _quick():
        return HERO.replace("、回答幾個問題,就會看到適用的法條原文、白話說明,和從不花錢到上法院的處理步驟。",
                            ",馬上看到答案,或最相關的法律和每一條的白話說明,還有從不花錢到上法院的處理步驟。")
    return HERO


def _footer() -> str:
    if not (_codex_ready() or _quick()):
        return FOOTER
    laws = 18 + len(lookup_laws()) if _codex_ready() else bank_mod.law_count()
    return (FOOTER.replace("(18 部民生法規、3,758 條現行條文)", f"({laws} 部法規)")
            .replace("資料庫沒有涵蓋的問題,系統會直接說不知道,不會硬答。", ""))


ASK_EXAMPLES = [
    "退租後房東說房子有損耗,要扣我兩個月押金,合理嗎?",
    "公司說我們是責任制,加班都沒有加班費,這樣合法嗎?",
    "網購買到瑕疵品,賣家不讓我退貨退款,怎麼辦?",
    "樓上鄰居半夜一直搬東西敲打,幾乎每天,我有錄影,報過警但沒用",
    "樓上半夜有腳步聲,這構成恐嚇罪吧,我要告他!",
    "我的品牌名稱被別人搶先註冊商標,可以要回來嗎?",
]


def light_page() -> str:
    """The public page as one file. Gradio's own page is about 130 scripts, and from Taiwan its buttons did
    nothing for 18 to 45 s; this one has nothing to wait for. The answers come from the same functions."""
    def rows(items) -> str:
        return "".join(f'<button type="button" data-text="{escape(text)}" data-date="{date}">{escape(label)}</button>'
                       for label, text, date in items)

    parts = {
        "CSS": CSS + tax_view.CSS, "HERO": _hero(), "FOOTER": _footer(), "STATS": STATS,
        "NOTICE": f'<p class="why-ref">{escape(outside.NOTICE)}</p>' if outside.ready() else "",
        "LAWS": str(bank_mod.law_count()), "BAD": escape(SAMPLE_BAD_ANSWER), "FIND_DEFAULT": escape(DEFAULT_QUERY),
        "TAX_PLACEHOLDER": escape(tax_view.EXAMPLES[0]),
        "ASK_EXAMPLES": rows((q, q, "") for q in ASK_EXAMPLES),
        "TAX_EXAMPLES": rows((q, q, "") for q in tax_view.EXAMPLES),
        "CITE_EXAMPLES": rows([("押金、猶豫期、消保法各寫錯一處", SAMPLE_BAD_ANSWER_2, ""),
                               ("完全正確的版本", SAMPLE_GOOD_ANSWER, ""),
                               ("條文正確，但 2024 年 6 月時還沒生效", SAMPLE_GOOD_ANSWER, "2024-06-01")]),
        "FIND_EXAMPLES": rows((q[0], q[0], "") for q in RETRIEVAL_EXAMPLES),
    }
    page = (Path(__file__).parent / "web" / "index.html").read_text(encoding="utf-8")
    return re.sub(r"\{\{([A-Z_]+)\}\}", lambda m: parts[m[1]], page)


_ONE_MESSAGE = _codex_ready() or _quick()

with gr.Blocks(title="Legal Agent") as demo:
    gr.HTML(_hero())

    with gr.Tab("法律諮詢"):
        gr.Markdown("把遇到的事寫下來就好,一次寫完也可以。" if _ONE_MESSAGE else
                    "描述問題,依提問補齊事實;資料齊備後,系統檢索一次並給出法源、說明與處理順序。")
        if _quick() and outside.ready():
            gr.Markdown(outside.NOTICE)
        with gr.Row():
            with gr.Column(scale=5):
                chat = gr.Chatbot(value=_fresh_chat(), label="諮詢對話", height=460, elem_classes=["consult-chat"])
                msg_in = gr.Textbox(label="輸入", lines=2, placeholder="例如:退租後房東不退押金" if _ONE_MESSAGE else "多個問題可分行回答")
                with gr.Row():
                    btn_send = gr.Button("送出", variant="primary")
                    btn_reset = gr.Button("重新開始")
                gr.Examples(
                    examples=[[q] for q in ASK_EXAMPLES],
                    inputs=[msg_in],
                    label="範例" if _ONE_MESSAGE else "範例開場(最後一則資料庫未涵蓋,系統應誠實說不知道)",
                )
            with gr.Column(scale=7):
                with gr.Column(visible=False, elem_classes=["offer"]) as offer_box:
                    gr.Markdown("**這幾題已經有寫好的答案,跟你的一樣就點:**")
                    offer_buttons = [gr.Button("", visible=False, size="sm") for _ in range(OFFERS)]
                btn_refuse = gr.Button("不是這題,照我寫的回答", visible=False, size="sm")
                consult_out = gr.HTML(value=_empty_state(), label="諮詢結果", elem_id="answer")
        consult_state = gr.State(SessionState())
        near = gr.State({"offers": [], "shown": ""})
        # On a phone the answer is below the chat, so go there when it is ready.
        show = ("() => { const a = document.getElementById('answer');"
                " if (window.innerWidth < 800 && a && a.querySelector('.seccard'))"
                " a.scrollIntoView({behavior: 'smooth'}); }")
        answer_outputs = [chat, consult_state, consult_out, msg_in, offer_box, *offer_buttons, btn_refuse, near]
        gr.on(
            [btn_send.click, msg_in.submit], send,
            [msg_in, chat, consult_state, near], answer_outputs,
            trigger_mode="once", api_name="ask",
        ).then(None, js=show)
        for i, button in enumerate(offer_buttons):
            button.click(partial(_tap, i), [chat, consult_state, near], answer_outputs,
                         api_name=False).then(None, js=show)
        btn_refuse.click(_refuse, [chat, consult_state, near], answer_outputs, api_name=False).then(None, js=show)
        btn_reset.click(_reset_all, [], answer_outputs)

    with gr.Tab("合法節稅"):
        gr.Markdown("寫下你家的情況,會算出每一種合法省稅的方法能替你省多少、期限是哪天、要準備什麼、哪裡算越線。")
        with gr.Row():
            with gr.Column(scale=5):
                tax_in = gr.Textbox(label="你的情況", lines=4, placeholder=tax_view.EXAMPLES[0])
                btn_tax = gr.Button("算算看", variant="primary")
                gr.Examples(examples=[[e] for e in tax_view.EXAMPLES], inputs=[tax_in], label="範例")
            with gr.Column(scale=7):
                tax_out = gr.HTML(value=tax_view.INTRO, elem_id="taxanswer")
        show_tax = ("() => { const a = document.getElementById('taxanswer');"
                    " if (window.innerWidth < 800 && a) a.scrollIntoView({behavior: 'smooth'}); }")
        gr.on([btn_tax.click, tax_in.submit], tax_view.answer, [tax_in], [tax_out],
              api_name="tax").then(None, js=show_tax)

    with gr.Tab("引用查核"):
        gr.Markdown(
            "獨立工具:檢驗任一 AI 法律回答的引用能否回溯至資料庫 —— "
            "條號是否存在、內容與逐字條文是否相符、在基準日是否仍有效。"
            "預設範例三筆引用中兩處錯誤(金額誇大、法規名稱錯字)會被標記,"
            "另一筆(噪音管制法第8條)為正確引用,應通過查核 —— 抓錯也不誤殺;"
            "第二則是民生法規版(押金罰鍰虛構、七日猶豫期寫成十四日、"
            "消保法條號不存在)。"
        )
        with gr.Row():
            with gr.Column(scale=5):
                ans_in = gr.Textbox(value=SAMPLE_BAD_ANSWER, lines=5, label="回答內容")
                asof_1 = gr.Textbox(value="", label="基準日", placeholder="YYYY-MM-DD,留空為現行")
                btn_check = gr.Button("查核", variant="primary")
                gr.Examples(
                    examples=[
                        [SAMPLE_BAD_ANSWER, ""],
                        [SAMPLE_BAD_ANSWER_2, ""],
                        [SAMPLE_GOOD_ANSWER, ""],
                        [SAMPLE_GOOD_ANSWER, "2024-06-01"],
                    ],
                    inputs=[ans_in, asof_1],
                    label="範例:噪音錯誤版 / 民生錯誤版 / 正確版 / 正確條文但 2024 時點尚未生效",
                )
            with gr.Column(scale=7):
                out_check = gr.HTML()
        btn_check.click(check_citations, [ans_in, asof_1], out_check)

    with gr.Tab("法規檢索"):
        gr.Markdown(
            f"用平常的話寫,會從 {bank_mod.law_count()} 部法規裡找出最相關的 10 條,每條附一句白話說明。\n\n"
            "要查以前的規定就填基準日:民法、刑法、勞基法、消保法等 18 部保留了各個時期的版本。例如 "
            "2025-06-11 生效的社維法第72條,在 2024 時點不會出現。"
        )
        q_in = gr.Textbox(value=DEFAULT_QUERY, label="事實描述")
        with gr.Row(elem_classes=["btnrow"]):
            asof_2 = gr.Textbox(value="", label="基準日", placeholder="YYYY-MM-DD,留空為現行", scale=3)
            btn_retr = gr.Button("檢索", variant="primary", scale=1)
            btn_cmp = gr.Button("現行與 2024-06-01 對照", scale=2)
        gr.Examples(examples=RETRIEVAL_EXAMPLES, inputs=[q_in], label="其他民生範例")
        out_retr = gr.HTML()
        btn_retr.click(explore_retrieval, [q_in, asof_2], out_retr)
        btn_cmp.click(compare_timeslice, [q_in], out_retr)

    with gr.Tab("評測結果"):
        gr.HTML(STATS)
        gr.Markdown(load_results_md())

    if _quick():
        gr.api(say, api_name="say")

    gr.HTML(_footer())
    demo.load(check_citations, [ans_in, asof_1], out_check)
    demo.load(compare_timeslice, [q_in], out_retr)

# Without this Gradio answers one visitor at a time: the next one would wait for the
# whole of the answer before his. Turns on the GPU are queued by the host itself.
demo.queue(default_concurrency_limit=20)

if __name__ == "__main__":
    light = {}
    if _quick():
        page = light_page()
        light = {"ssr_mode": False, "app_kwargs": {"routes": [
            Route("/", lambda _request: HTMLResponse(page, headers={"Cache-Control": "no-cache"}))]}}
    demo.launch(
        **light,
        inbrowser=bool(os.environ.get("LEGAL_AGENT_OPEN_BROWSER")),
        theme=gr.themes.Monochrome(font=FONT_STACK).set(
            button_primary_background_fill="#3a5f8a",
            button_primary_background_fill_hover="#4a72a3",
            button_primary_text_color="#ffffff",
            button_primary_background_fill_dark="#3a5f8a",
            button_primary_background_fill_hover_dark="#4a72a3",
        ),
        css=CSS + tax_view.CSS,
    )
