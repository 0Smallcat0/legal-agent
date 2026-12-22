"""Statutes the assistant can OPEN BY NAME but does not search.

`corpus/lookup_laws_v1.json` holds 85 more laws and regulations from the same
official download as the corpus (data/moj_xml.py). They are kept out of the
ranked corpus on purpose: retrieval, its published recall and the honesty tier
stay exactly what they were. An article enters an answer from here only when it
is asked for by law name and article number, and a name or number that does not
exist returns nothing.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache

from legal_agent import config
from legal_agent.data.models import Statute

LOOKUP_FILE = "lookup_laws_v1.json"

_ALIASES = {
    "刑法": "中華民國刑法", "勞基法": "勞動基準法", "消保法": "消費者保護法", "個資法": "個人資料保護法",
    "道交條例": "道路交通管理處罰條例", "租賃住宅條例": "租賃住宅市場發展及管理條例",
    "兩岸人民關係條例": "臺灣地區與大陸地區人民關係條例", "性別工作平等法": "性別平等工作法",
    "移民法": "入出國及移民法", "消債條例": "消費者債務清理條例", "刑訴法": "刑事訴訟法", "民訴法": "民事訴訟法",
}
_ARTICLE = re.compile(r"(\d+)\s*(?:條)?\s*(?:之|-|－)?\s*(\d+)?")


@lru_cache(maxsize=1)
def lookup_laws() -> dict:
    path = config.CORPUS_DIR / LOOKUP_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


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
        return Statute(*row)
    entry = lookup_laws().get(law)
    if not entry or article not in entry["articles"]:
        return None
    return Statute(law, article, entry["articles"][article], entry["since"], None, entry["level"], entry["url"])
