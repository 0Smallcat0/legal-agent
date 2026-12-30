"""Statutes beyond the ranked corpus: opened by name, found by the question bank.

`corpus/lookup_laws_v1.json` (85) and `lookup_laws_v2.json` (228) hold more laws
and regulations from the same official download as the corpus (data/moj_xml.py).
They are kept out of the ranked corpus on purpose: retriever.py, its published
recall and the honesty tier stay exactly what they were. An article enters an
answer from here when it is asked for by law name and article number, or when
the question bank (retrieval/bank.py) finds it; a name or number that does not
exist returns nothing.
"""
from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import date
from functools import lru_cache

from legal_agent import config
from legal_agent.data.models import Statute

LOOKUP_FILES = ("lookup_laws_v1.json", "lookup_laws_v2.json")
AMENDMENTS_FILE = "amendments_v1.json"
NOTES_FILE = "corpus_notes_v1.json"    # corpus laws with articles whose start is not set

_ALIASES = {
    "刑法": "中華民國刑法", "勞基法": "勞動基準法", "消保法": "消費者保護法", "個資法": "個人資料保護法",
    "道交條例": "道路交通管理處罰條例", "租賃住宅條例": "租賃住宅市場發展及管理條例",
    "兩岸人民關係條例": "臺灣地區與大陸地區人民關係條例", "性別工作平等法": "性別平等工作法",
    "育兒留職停薪及育兒假實施辦法": "育嬰留職停薪實施辦法",    # the new name from 2027-01-01
    "移民法": "入出國及移民法", "消債條例": "消費者債務清理條例", "刑訴法": "刑事訴訟法", "民訴法": "民事訴訟法",
}
_ARTICLE = re.compile(r"(\d+)\s*(?:條)?\s*(?:之|-|－)?\s*(\d+)?")


@lru_cache(maxsize=1)
def lookup_laws() -> dict:
    laws: dict = {}
    for name in LOOKUP_FILES:
        path = config.CORPUS_DIR / name
        if path.exists():
            laws.update(json.loads(path.read_text(encoding="utf-8")))
    return laws


@lru_cache(maxsize=1)
def amendments() -> dict:
    """Articles amended after the corpus was built (official download of
    2026-12-22, dates read again 2026-12-30), with the day each new text takes
    effect; None = not set yet. `all_in_force_from`: some paragraphs start later
    than the rest, the text is whole from that day. `added`: a new article, which
    the corpus does not hold."""
    path = config.CORPUS_DIR / AMENDMENTS_FILE
    rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    return {(r["statute_id"], r["article_no"]): r for r in rows}


@lru_cache(maxsize=1)
def corpus_notes() -> dict:
    path = config.CORPUS_DIR / NOTES_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def in_force_since(row: dict, today: date | None = None) -> str | None:
    """The date to show with the amended text: the last one that has come."""
    day = (today or date.today()).isoformat()
    whole = row.get("all_in_force_from")
    if whole and whole <= day:
        return whole
    start = row["in_force_from"]
    return start if start and start <= day else None


def added_article(law: str, article: str, today: date | None = None) -> Statute | None:
    """A new article the corpus does not hold, once it is in force."""
    row = amendments().get((law, article))
    if not row or not row.get("added"):
        return None
    since = in_force_since(row, today)
    return Statute(law, article, row["content"], since, None,
                   row.get("level", "法律"), row["source_url"]) if since else None


def as_in_force(statute: Statute, today: date | None = None) -> Statute:
    """The article with its amended text once that is in force; unchanged before."""
    row = amendments().get((statute.statute_id, statute.article_no))
    since = in_force_since(row, today) if row else None
    if since is None or statute.effective_to is not None:
        return statute
    return replace(statute, content=row["content"], effective_from=since)


def timing_note(statute: Statute, today: date | None = None) -> str:
    """What a reader must know about WHEN this text applies; '' when nothing."""
    row = amendments().get((statute.statute_id, statute.article_no))
    if row:
        if in_force_since(row, today):
            return f"施行日期:{row['note']}。"
        if statute.content == row["content"]:    # the corpus was built with the new text
            return f"上面是修正後的條文,還沒施行({row['note']})。"
        return f"上面是現在有效的條文。已經修正但還沒施行的新條文({row['note']}):{row['content']}"
    note = lookup_laws().get(statute.statute_id, {}).get("note", "") or corpus_notes().get(statute.statute_id, "")
    number = (statute.article_no or "").strip("第條")
    if not note or not re.fullmatch(r"\d+(?:-\d+)?", number):    # agency guidance has no article number
        return ""
    spans = re.findall(r"(\d+(?:-\d+)?)(?:～(\d+(?:-\d+)?))?", note)

    def order(n: str) -> list[int]:
        return [int(x) for x in n.split("-")]

    if any(number == a or (b and order(a) <= order(number) <= order(b)) for a, b in spans):
        return f"施行日期註記:{note}"
    return ""


def canonical_law(name: str) -> str:
    name = re.sub(r"[\s《》「」〈〉]", "", name or "").replace("台灣", "臺灣")
    return _ALIASES.get(name, name)


def canonical_article(number: str) -> str | None:
    """「184」「第184條」「15-1」「第15條之1」 -> 「第184條」「第15-1條」."""
    m = _ARTICLE.search(str(number or ""))
    if not m:
        return None
    return f"第{int(m.group(1))}{'-' + str(int(m.group(2))) if m.group(2) else ''}條"


def open_article(law: str, number: str, conn) -> Statute | None:
    """The article now in force, verbatim, from the corpus or the look-up set."""
    law, article = canonical_law(law), canonical_article(number)
    if not law or article is None:
        return None
    row = conn.execute(
        "SELECT statute_id, article_no, content, effective_from, effective_to, hierarchy_level, source_url "
        "FROM statutes WHERE statute_id = ? AND article_no = ? AND effective_to IS NULL",
        (law, article),
    ).fetchone()
    if row:
        return as_in_force(Statute(*row))
    if new := added_article(law, article):
        return new
    entry = lookup_laws().get(law)
    if not entry or article not in entry["articles"]:
        return None
    return as_in_force(
        Statute(law, article, entry["articles"][article], entry["since"], None, entry["level"], entry["url"]))
