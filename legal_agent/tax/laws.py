"""Verbatim article texts for the tax page, from the national law database.

`corpus/tax_laws_v1.json` holds only the articles the page quotes. Rebuild it
from a fresh official dump (https://law.moj.gov.tw/api/ch/law/json) with

    python -m legal_agent.tax.laws <folder with the unpacked dump's json files>
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

CORPUS = Path(__file__).resolve().parents[1] / "corpus" / "tax_laws_v1.json"


@lru_cache(maxsize=1)
def _laws() -> dict:
    return json.loads(CORPUS.read_text(encoding="utf-8"))


def article(law: str, number: str) -> str:
    return _laws()[law]["articles"][number]


def link(law: str, number: str) -> str:
    return f"https://law.moj.gov.tw/LawClass/LawSingle.aspx?pcode={_laws()[law]['pcode']}&flno={number}"


def since(law: str) -> str:
    """Date of the last amendment, YYYYMMDD."""
    return _laws()[law]["modified"]


def quote(law: str, number: str, phrase: str) -> str:
    """The paragraph that holds `phrase`, exactly as published."""
    for line in article(law, number).splitlines():
        if phrase in line:
            return line.strip()
    raise KeyError(f"{law} §{number} does not say 「{phrase}」")


def build(folder: str) -> None:
    from .ways import WAYS

    wanted: dict[str, set[str]] = {}
    for w in WAYS:
        for law, number, _ in w.laws:
            wanted.setdefault(law, set()).add(number)
    out: dict = {}
    for path in Path(folder).glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        for law in data["Laws"]:
            name = law["LawName"]
            if name not in wanted:
                continue
            texts = {re.sub(r"[第條\s]", "", a["ArticleNo"]): a["ArticleContent"].replace("\r\n", "\n").strip()
                     for a in law["LawArticles"] if a["ArticleNo"]}
            out[name] = {"pcode": law["LawURL"].split("pcode=")[1], "modified": law["LawModifiedDate"],
                         "articles": {n: texts[n] for n in sorted(wanted[name])}}
    missing = set(wanted) - set(out)
    if missing:
        raise SystemExit(f"not in the dump: {missing}")
    CORPUS.write_text(json.dumps(dict(sorted(out.items())), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(out)} laws, {sum(len(v['articles']) for v in out.values())} articles")


if __name__ == "__main__":
    import sys

    build(sys.argv[1])
