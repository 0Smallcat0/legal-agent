"""Ask the assistant the questions of questions.json and keep the page a visitor reads.

    python evals/realq/run_assistant.py questions.json out.json [--split main] [--limit N]

The visitor pastes the question and then says 「請幫我分析」 to everything the
interview asks. The page is app.py's own HTML turned into text; a collapsed
statute text is left out, because the reader has not opened it.
Model and retrieval come from the usual settings (LEGAL_AGENT_OLLAMA_MODEL ...).
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
from legal_agent import config  # noqa: E402
from legal_agent.data.database import connect  # noqa: E402
from legal_agent.dialogue.codex_llm import codex_llm  # noqa: E402
from legal_agent.dialogue.flow import (  # noqa: E402
    SessionState,
    Stage,
    advance_to_plain,
    advance_to_stage3,
    handle_turn,
)
from legal_agent.dialogue.ollama_llm import ollama_llm  # noqa: E402
from legal_agent.retrieval import retriever  # noqa: E402


def page_text(markup: str) -> str:
    markup = re.sub(r"<details.*?</details>", "", markup, flags=re.S)
    markup = re.sub(r"</(?:div|p|li|h4|span|ul)>|<br\s*/?>", "\n", markup)
    text = html.unescape(re.sub(r"<[^>]+>", "", markup))
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def ask(question: str, llm, conn, old_page: bool = False):
    state = SessionState()
    _, state = handle_turn(state, question)
    for _ in range(8):
        if state.stage is Stage.READY_FOR_STAGE3:
            break
        _, state = handle_turn(state, "請幫我分析")
    return (advance_to_stage3 if old_page else advance_to_plain)(state, llm=llm, conn=conn)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("questions")
    ap.add_argument("out")
    ap.add_argument("--split")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--old-page", action="store_true", help="the page as it was before the plain answer")
    a = ap.parse_args()
    items = json.loads(Path(a.questions).read_text(encoding="utf-8"))
    if a.split:
        items = [q for q in items if q["split"] == a.split]
    items = items[: a.limit]
    codex = config.LLM_PROVIDER == "codex"
    llm, conn = codex_llm() if codex else ollama_llm(timeout=900), connect(config.DB_PATH)
    out = Path(a.out)
    rows = json.loads(out.read_text(encoding="utf-8")) if out.exists() else []    # resume
    done = {r["n"] for r in rows}
    items = [q for q in items if q["n"] not in done]
    for q in items:
        start = time.time()
        r = ask(q["question"], llm, conn, a.old_page)
        rows.append({
            "n": q["n"], "tier": r.honesty_tier, "page": page_text(app._consult_result_html(r)),
            "answer": r.answer, "seconds": round(time.time() - start, 1),
            "window": [s.statute_id + s.article_no for s in r.stage3.retrieved],
            "named": getattr(r.plain, "named", None), "not_found": getattr(r.plain, "not_found", None),
            "removed": getattr(r.plain, "removed", None),
            "flagged": [v.citation.raw + ":" + v.reason for v in r.verifications if v.flagged],
        })
        print(q["n"], r.honesty_tier, rows[-1]["seconds"], "s", len(rows[-1]["page"]), flush=True)
        Path(a.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print("model", config.CODEX_MODEL if codex else config.OLLAMA_MODEL, "dense_fallbacks", retriever.dense_fallback_count())


if __name__ == "__main__":
    main()
