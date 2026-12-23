"""Statutes beyond the ranked corpus: opened by name, found by the question bank.

`corpus/lookup_laws_v1.json` (85) and `lookup_laws_v2.json` (207) hold more laws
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

_ALIASES = {
    "刑法": "中華民國刑法", "勞基法": "勞動基準法", "消保法": "消費者保護法", "個資法": "個人資料保護法",
    "道交條例": "道路交通管理處罰條例", "租賃住宅條例": "租賃住宅市場發展及管理條例",
    "兩岸人民關係條例": "臺灣地區與大陸地區人民關係條例", "性別工作平等法": "性別平等工作法",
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
    2026-12-22), with the day each new text takes effect; None = not set yet."""
    path = config.CORPUS_DIR / AMENDMENTS_FILE
    rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    return {(r["statute_id"], r["article_no"]): r for r in rows}


def as_in_force(statute: Statute, today: date | None = None) -> Statute:
    """The article with its amended text once that is in force; unchanged before."""
    row = amendments().get((statute.statute_id, statute.article_no))
    if not row or not row["in_force_from"] or statute.effective_to is not None:
        return statute
    if date.fromisoformat(row["in_force_from"]) > (today or date.today()):
        return statute
    return replace(statute, content=row["content"], effective_from=row["in_force_from"])


def timing_note(statute: Statute, today: date | None = None) -> str:
    """What a reader must know about WHEN this text applies; '' when nothing."""
    row = amendments().get((statute.statute_id, statute.article_no))
    if row:
        start = row["in_force_from"]
        if start and date.fromisoformat(start) <= (today or date.today()):
            return f"施行日期:{row['note']}。"
        return f"上面是現在有效的條文。已經修正但還沒施行的新條文({row['note']}):{row['content']}"
    note = lookup_laws().get(statute.statute_id, {}).get("note", "")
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
    entry = lookup_laws().get(law)
    if not entry or article not in entry["articles"]:
        return None
    return Statute(law, article, entry["articles"][article], entry["since"], None, entry["level"], entry["url"])
