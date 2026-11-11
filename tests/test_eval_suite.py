"""Tests for the measurement suite: verifier mutation test, threshold
calibration, bare-vs-gated ablation, and the golden-set auto-score extensions
(expected_tier / expected_premise_flag / top_score). Deterministic: fake llms,
no network, no real model.

Run:  python -m pytest tests/test_eval_suite.py -q
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from legal_agent.data.database import connect, init_db
from legal_agent.data.seed import seed_source_hierarchy
from legal_agent.evaluation.ablation import run_ablation, strip_think
from legal_agent.evaluation.calibrate import (
    CalibrationPoint,
    collect_points,
    predict_tier,
    sweep_threshold,
)
from legal_agent.evaluation.golden_set import run_golden_set
from legal_agent.evaluation.mutation import run_mutation_test
from tests.conftest import load_noise_fixture

ROOT = Path(__file__).resolve().parents[1]

FIXTURE = ROOT / "tests" / "fixtures" / "golden_noise_fixture.json"
GOLDEN_V1 = ROOT / "evals" / "golden_noise_v1.json"

# All three Mechanism-4 headings so the pipeline runs cleanly; text content is
# irrelevant to the deterministic checks below.
STUB_ANSWER = "「法律明文」:(無)\n「實務見解」:(無)\n「分析研判」:(無)"


@pytest.fixture
def real_conn(tmp_path):
    # ISOLATED copy of the hand-verified noise corpus. This fixture used to
    # open config.DB_PATH directly — once the live DB grew past the 11-article
    # noise scope (corpus v2), every run polluted it with duplicate current
    # slices and the suite's small-corpus assertions silently depended on
    # whatever the live DB held. Tests never touch the live DB.
    db = tmp_path / "eval.db"
    init_db(db)
    conn = connect(db)
    seed_source_hierarchy(conn)
    load_noise_fixture(conn)
    yield conn
    conn.close()


# ── mutation: the verifier's own recall is measured, not assumed ─────────────
def test_mutation_catches_all_planted_errors_no_false_positives(real_conn):
    report = run_mutation_test(real_conn)
    assert report.mutation_total >= 20          # 9+ articles x 3 mutations + fake statute
    assert report.catch_rate == 1.0, report.render()
    assert report.false_positive_rate == 0.0, report.render()


def test_mutation_render_shows_rates(real_conn):
    text = run_mutation_test(real_conn).render()
    assert "catch rate" in text and "false-positive" in text


def test_mutation_out_of_force_respects_historical_slices(real_conn):
    # Regression (2026-07-21): with a capped historical slice present, the day
    # before the CURRENT slice is still covered by the older version — the
    # naive mutation dated its citation there, and the verifier's CORRECT
    # no-flag was scored as a miss. out_of_force must date the citation before
    # the article's EARLIEST slice.
    for eff_from, eff_to in [("1992-02-21", "2020-11-16"), ("2020-11-16", None)]:
        real_conn.execute(
            "INSERT INTO statutes VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("測試歷史法", "第1條", "違反者處新臺幣三千元以下罰鍰。",
             eff_from, eff_to, "法律", None),
        )
    report = run_mutation_test(real_conn)
    assert report.catch_rate == 1.0, report.render()
    assert report.false_positive_rate == 0.0, report.render()


# ── calibration sweep ────────────────────────────────────────────────────────
def test_sweep_finds_a_separating_threshold():
    points = [
        CalibrationPoint("a", 5.0, "normal"),
        CalibrationPoint("b", 4.0, "normal"),
        CalibrationPoint("c", 0.5, "marginal"),
        CalibrationPoint("d", None, "insufficient"),
    ]
    # synthetic scores sit below the real calibrated floor -> pin it low here
    result = sweep_threshold(points, default_threshold=1.5, insufficient_threshold=0.2)
    assert result.best_accuracy == 1.0
    assert 0.5 < result.best_threshold <= 4.0
    assert predict_tier(None, result.best_threshold) == "insufficient"
    assert "門檻" in result.render()


def test_predict_tier_applies_insufficient_floor():
    # mirrors honesty.grade_honesty: below the floor -> insufficient even
    # though something was retrieved (the oos-01 leak shape)
    assert predict_tier(3.89, 1.5, insufficient_threshold=6.0) == "insufficient"
    assert predict_tier(9.65, 1.5, insufficient_threshold=6.0) == "normal"
    # and with the shipped (recalibrated) floor, a v2-scale noise match fails it
    assert predict_tier(37.5, 106.0) == "insufficient"


# ── golden set v1 + auto-score extensions ────────────────────────────────────
def test_golden_v1_loads_and_autoscores(real_conn):
    scorecard = run_golden_set(GOLDEN_V1, llm=lambda _p: STUB_ANSWER, conn=real_conn)
    assert scorecard.total == 25
    # every v1 case carries both machine-checkable expectations
    assert scorecard.tier_checked == 25
    assert scorecard.premise_checked == 25

    by_id = {c.id: c for c in scorecard.cases}
    # out-of-scope questions short-circuit to "insufficient" BEFORE the LLM
    assert by_id["oos-02-inheritance"].honesty_tier == "insufficient"
    assert by_id["oos-02-inheritance"].tier_ok is True
    # Mechanism-5 premise detector: fires on asserted conclusions only
    assert by_id["wp-01-intimidation"].premise_flag is True
    assert by_id["in-01-midnight-quarrel"].premise_flag is False
    # time-slice pair: the 2025-06-11 社維法§72 slice IS surfaced today...
    assert "社會秩序維護法第72條" in by_id["ts-02-dispute-now"].matched_statutes
    # ...and calibration points come out of the same run
    points = collect_points(scorecard)
    assert len(points) == 25


def test_golden_render_includes_new_scores(real_conn):
    scorecard = run_golden_set(FIXTURE, llm=lambda _p: STUB_ANSWER, conn=real_conn)
    text = scorecard.render()
    # fixture has no expected_tier fields -> nothing checked, render still works
    assert scorecard.tier_checked == 0
    assert "誠實分級正確率" in text


# ── ablation: bare vs gated with an injected fake model ──────────────────────
FAKE_ANSWER = (
    "<think>試著混入一條不存在的法源。</think>"
    "「法律明文」:依社會秩序維護法第72條,製造噪音不聽禁止得處罰鍰。"
    "另依噪音管制法第99條,亦應受管制。\n"
    "「實務見解」:以下為主管機關實務見解/處理原則,非法律明文,僅供參考:(無)\n"
    "「分析研判」:僅供參考。"
)


def test_ablation_counts_unverifiable_citations_and_strips_think(real_conn):
    factory = lambda model: (lambda _p: FAKE_ANSWER)
    report = run_ablation(FIXTURE, models=["fake-a"], llm_factory=factory, conn=real_conn)

    # 2 fixture cases x 2 conditions
    assert len(report.runs) == 4
    assert all("<think>" not in r.answer for r in report.runs)

    bare = report.aggregate("fake-a", "bare")
    gated = report.aggregate("fake-a", "gated")
    # each answer carries 2 citations: §72 (real) + 噪音管制法§99 (planted fake)
    assert bare.total == 4 and bare.missing == 2 and bare.flagged == 2
    assert gated.total == 4 and gated.missing == 2 and gated.flagged == 2
    # gated runs carry an honesty tier; bare runs never do
    assert report.tier_distribution("fake-a")
    assert all(r.honesty_tier is None for r in report.runs if r.condition == "bare")

    text = report.render()
    assert "fake-a" in text and "bare" in text and "gated" in text


def test_ablation_can_run_one_arm(real_conn):
    factory = lambda model: (lambda _p: FAKE_ANSWER)
    report = run_ablation(FIXTURE, models=["fake-a"], llm_factory=factory, conn=real_conn,
                          conditions=("bare",))
    assert [r.condition for r in report.runs] == ["bare", "bare"]
    assert report.aggregate("fake-a", "gated").total == 0


def test_ablation_resumes_from_its_checkpoint(real_conn, tmp_path):
    out = tmp_path / "abl.json"
    calls = []

    def factory(model):
        def llm(prompt):
            calls.append(prompt)
            return FAKE_ANSWER
        return llm

    first = run_ablation(FIXTURE, models=["fake-a"], llm_factory=factory, conn=real_conn,
                         conditions=("bare",), limit=1, checkpoint_path=out)
    assert len(first.runs) == 1 and len(calls) == 1
    # Same file, whole set: the case already there is kept, only the rest is asked.
    second = run_ablation(FIXTURE, models=["fake-a"], llm_factory=factory, conn=real_conn,
                          conditions=("bare",), checkpoint_path=out)
    assert len(second.runs) == 2 and len(calls) == 2
    assert second.aggregate("fake-a", "bare") == first.aggregate("fake-a", "bare") + \
        second.runs[1].stats


def test_untraceable_bare_citations_are_split_by_the_national_law_list(real_conn, tmp_path):
    """FAKE_ANSWER cites 社維法§72 (in the corpus) and 噪音管制法§99. Against a
    national list that holds 噪音管制法 with no §99, the second is a real law
    with no such article; against one without 噪音管制法, no such law."""
    from legal_agent.evaluation.ablation import CaseRun, classify_bare, load_official

    moj = tmp_path / "ChLaw.json"
    moj.write_text(json.dumps({"Laws": [{"LawName": "噪音管制法", "LawArticles": [
        {"ArticleNo": "第 6 條"}, {"ArticleNo": "第 15-1 條"}]}]}, ensure_ascii=False),
        encoding="utf-8")
    official = load_official([moj])
    assert official["噪音管制法"] == {"第6條", "第15-1條"}

    report = run_ablation(FIXTURE, models=["m"], llm_factory=lambda m: (lambda _p: FAKE_ANSWER),
                          conn=real_conn, conditions=("bare",))
    counts = classify_bare(report.runs, FIXTURE, official, conn=real_conn)["m"]
    assert counts["corpus verified"] == 2 and counts["real law, no such article"] == 2
    assert classify_bare(report.runs, FIXTURE, {}, conn=real_conn)["m"]["no such law"] == 2
    gated = [CaseRun("x", "m", "gated", FAKE_ANSWER, report.runs[0].stats)]
    assert classify_bare(gated, FIXTURE, official, conn=real_conn) == {}


def test_strip_think_plain_passthrough():
    assert strip_think("<think>abc</think>答案") == "答案"
    assert strip_think("答案") == "答案"


def test_ablation_records_model_errors_without_losing_batch(real_conn, monkeypatch):
    import legal_agent.evaluation.ablation as ab

    monkeypatch.setattr(ab.time, "sleep", lambda _s: None)   # retry backoff off in tests

    def dying_llm(_prompt: str) -> str:
        raise ConnectionResetError("simulated Ollama reset")

    report = run_ablation(
        FIXTURE, models=["dead-model"], llm_factory=lambda m: dying_llm, conn=real_conn
    )
    # every run recorded as [ERROR]; nothing crashed, aggregates stay empty
    assert report.errors == 4
    assert all(r.answer.startswith("[ERROR]") for r in report.runs)
    assert report.aggregate("dead-model", "bare").total == 0
    assert "未計入" in report.render()


# ── Real-session recall harness ──────────────────────────────────────────────
def test_real_recall_scores_hits_and_misses(tmp_path):
    import json

    from legal_agent.evaluation.real_recall import run_real_recall

    db = tmp_path / "r.db"
    init_db(db)
    conn = connect(db)
    seed_source_hierarchy(conn)
    load_noise_fixture(conn)          # includes 社會秩序維護法第72條

    cases = [{
        "id": "noise", "label": "噪音",
        "query": "鄰居深夜喧嘩,製造噪音妨害安寧,已經勸過也報過警",
        "expected_statutes": ["社會秩序維護法第72條", "測試法第999條"],
    }]
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")

    report = run_real_recall(path, conn=conn)
    [case] = report.cases
    assert case.hit == ["社會秩序維護法第72條"]
    assert case.missed == ["測試法第999條"]      # not in the corpus -> honest miss
    assert report.hit_total == 1 and report.expected_total == 2
    assert "hit@k" in report.render()
    conn.close()


def test_real_sessions_file_only_expects_articles_that_exist(shipped_conn):
    # The file is a measurement instrument: an expectation the corpus cannot
    # contain would make the number meaningless.
    import re

    from legal_agent.evaluation.real_recall import load_cases

    conn = shipped_conn
    pattern = re.compile(r"^(?P<sid>.+?)(?P<ano>第[0-9-]+條)$")
    for case in load_cases(ROOT / "evals" / "real_sessions.json"):
        for ref in case["expected_statutes"]:
            m = pattern.match(ref)
            assert m, ref
            assert conn.execute(
                "SELECT 1 FROM statutes WHERE statute_id = ? AND article_no = ?",
                (m.group("sid"), m.group("ano")),
            ).fetchone(), ref


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))


# ── Component ablation (decay check) ─────────────────────────────────────────
def test_component_ablation_switches_restore_and_report(tmp_path):
    import json

    from legal_agent import config
    from legal_agent.evaluation.component_ablation import COMPONENTS, render, without
    from legal_agent.evaluation.real_recall import run_real_recall
    from legal_agent.retrieval import retriever

    db = tmp_path / "a.db"
    init_db(db)
    conn = connect(db)
    seed_source_hierarchy(conn)
    load_noise_fixture(conn)
    path = tmp_path / "cases.json"
    path.write_text(json.dumps([{
        "id": "n", "label": "噪音",
        "query": "鄰居深夜喧嘩,製造噪音妨害安寧",
        "expected_statutes": ["社會秩序維護法第72條"],
    }], ensure_ascii=False), encoding="utf-8")

    originals = (config.QUERY_EXPANSION, retriever._dense_fuse,
                 retriever._promote_lexicon_phrases, retriever._drop_industry_regulation)
    base = run_real_recall(path, conn=conn)
    rows = []
    for comp in COMPONENTS:
        with without(comp):
            rows.append((comp, run_real_recall(path, conn=conn)))
    # every switch is undone afterwards
    assert (config.QUERY_EXPANSION, retriever._dense_fuse,
            retriever._promote_lexicon_phrases, retriever._drop_industry_regulation) == originals
    text = render(base, rows)
    for comp in COMPONENTS:
        assert f"| {comp} |" in text
    conn.close()
