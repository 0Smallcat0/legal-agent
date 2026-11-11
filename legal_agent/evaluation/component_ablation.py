"""Model-upgrade decay check for the retrieval harness: switch off ONE retrieval
component at a time, rerun real_recall (168 stored sessions), print hit@k and
window cost with and without it.

Why: "every component in a harness encodes an assumption about what the model
can't do on its own ... stress test them" (Rajasekaran, Anthropic 2026-03; the
remove-one-and-rerun method). When the embedding model or tokenizer changes, a
component whose removal moves nothing is a delete candidate; one whose removal
hurts stays, with the number as the reason.

Deterministic, no LLM, no network, free. Components are switched off by patching
the retriever module in-process (no production code is touched), so this
measures the shipped retrieve() minus one part:

  expansion   config.QUERY_EXPANSION = "off" (lexicon query expansion + phrase seats)
  promote     lexicon reserved seats (_promote_lexicon_phrases -> plain top-k)
  dense       bge-m3 fusion (_dense_fuse -> None, the same path as an outage)
  filters     the four _drop_* topic filters

Dense needs Ollama + bge-m3. If the baseline reports dense_fallbacks > 0, dense
was ALREADY absent and its row is a no-op; the report says so instead of
presenting it as a measured contribution (AGENTS.md trap 2).

Run:  python -m legal_agent.evaluation.component_ablation [path] [--out file.md] [--no-dense]
"""
from __future__ import annotations

import contextlib
import sys
from collections.abc import Iterator

from legal_agent import config
from legal_agent.config import PROJECT_ROOT
from legal_agent.evaluation import enable_utf8_stdout, print_corpus_fingerprint
from legal_agent.evaluation.real_recall import RecallReport, run_real_recall
from legal_agent.retrieval import retriever

COMPONENTS = ("expansion", "promote", "dense", "filters")


@contextlib.contextmanager
def without(component: str | None) -> Iterator[None]:
    """Disable one component for the duration of the block (None = baseline)."""
    saved: dict[str, object] = {}

    def patch(obj, name, value):
        saved[(id(obj), name)] = (obj, name, getattr(obj, name))
        setattr(obj, name, value)

    if component == "expansion":
        patch(config, "QUERY_EXPANSION", "off")
    elif component == "promote":
        patch(retriever, "_promote_lexicon_phrases", lambda q, c, ranked, k: ranked[:k])
    elif component == "dense":
        patch(retriever, "_dense_fuse", lambda *a, **kw: None)
    elif component == "filters":
        for name in ("_drop_industry_regulation", "_drop_tenancy_when_owner_occupied",
                     "_drop_inheritance_while_alive", "_drop_procedure_unless_asked"):
            patch(retriever, name, lambda q, c: c)
    elif component is not None:
        raise ValueError(component)
    try:
        yield
    finally:
        for obj, name, value in saved.values():
            setattr(obj, name, value)


def _cache_tokenizer() -> None:
    """_tokenize is pure but re-run over the whole corpus for every query (~15 s
    per query); memoising it gives identical hits (checked on 3 sessions) at
    ~4x speed, which is what makes five full passes affordable."""
    import functools

    cached = functools.lru_cache(maxsize=None)(lambda t, _o=retriever._tokenize: tuple(_o(t)))
    retriever._tokenize = lambda t: list(cached(t))


def run(path) -> tuple[RecallReport, list[tuple[str, RecallReport]]]:
    _cache_tokenizer()
    base = run_real_recall(path)
    rows = []
    for comp in COMPONENTS:
        with without(comp):
            rows.append((comp, run_real_recall(path)))
    return base, rows


def render(base: RecallReport, rows: list[tuple[str, RecallReport]]) -> str:
    n = len(base.cases)
    out = [
        "# Retrieval component ablation (decay check)", "",
        f"{n} sessions, {base.expected_total} expected articles. Free, deterministic.", "",
        "| Component removed | hit@k | rate | delta hit | unexpected/session | decision |",
        "| --- | --- | --- | --- | --- | --- |",
        f"| none (baseline) | {base.hit_total} | {base.rate:.1%} | - | {base.unexpected_per_session:.2f} | - |",
    ]
    for comp, rep in rows:
        d = rep.hit_total - base.hit_total
        if comp == "dense" and (base.dense_fallbacks or config.DENSE_RETRIEVAL == "off"):
            dec = "NOT MEASURED: dense already absent in baseline (Ollama/bge-m3 off or unreachable)"
        elif d < 0:
            dec = "KEEP (recall drops)"
        elif d == 0 and rep.unexpected_per_session < base.unexpected_per_session:
            dec = "removal shrinks window at equal recall -> delete candidate"
        elif d == 0:
            dec = "no measurable effect on recall -> delete candidate"
        else:
            dec = "removal RAISES recall -> investigate"
        out.append(f"| {comp} | {rep.hit_total} | {rep.rate:.1%} | {d:+d} | "
                   f"{rep.unexpected_per_session:.2f} | {dec} |")
    if config.DENSE_RETRIEVAL == "off":
        out += ["", "dense was switched off for this run (--no-dense): hybrid = BM25 + lexicon only."]
    else:
        out += ["", f"baseline dense_fallbacks: {base.dense_fallbacks}/{n}"
                + ("  (hybrid degraded to BM25; do not compare to published numbers)"
                   if base.dense_fallbacks else "  (dense participated)")]
    out.append("")
    return "\n".join(out)


if __name__ == "__main__":
    enable_utf8_stdout()
    print_corpus_fingerprint()
    if "--no-dense" in sys.argv:   # skip the Ollama attempt entirely (no Ollama running)
        config.DENSE_RETRIEVAL = "off"
    args = [a for a in sys.argv[1:] if a not in ("--out", "--no-dense")]
    out_path = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else None
    if out_path:
        args.remove(out_path)
    target = args[0] if args else PROJECT_ROOT / "evals" / "real_sessions.json"
    text = render(*run(target))
    print(text)
    if out_path:
        from pathlib import Path
        Path(out_path).write_text(text, encoding="utf-8")
