"""The answer the page opens with: the model may propose law, only code admits it."""
from __future__ import annotations

from datetime import date

import pytest

from legal_agent.anti_hallucination.verifier import _amounts, verify_answer
from legal_agent.data import lookup
from legal_agent.data.bootstrap import ensure_corpus
from legal_agent.data.database import connect
from legal_agent.data.lookup import (
    added_article,
    amendments,
    as_in_force,
    canonical_article,
    lookup_laws,
    open_article,
    timing_note,
)
from legal_agent.data.models import Statute
from legal_agent.dialogue.flow import (
    SessionState,
    Stage,
    advance_to_plain,
    handle_turn,
    skip_interview,
)
from legal_agent.dialogue.plain_answer import _drop_sentences, answer_plain

GOOD = (
    "先講結論\n可以請病假。\n\n為什麼\n1. 勞工請假規則第4條:未住院者,一年內合計不得超過三十日。\n\n"
    "現在怎麼做\n1. 用文字訊息請假並附就診證明。\n\n什麼情況會不一樣\n- 超過三十日。"
)


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    path = tmp_path_factory.mktemp("plain") / "full.db"
    ensure_corpus(str(path))
    c = connect(path)
    yield c
    c.close()


def _model(names: str, answer: str, repaired: str = ""):
    def llm(prompt: str) -> str:
        if "只輸出 JSON" in prompt:
            return names
        return repaired if "沒有通過查核" in prompt else answer
    return llm


@pytest.mark.parametrize("raw,want", [
    ("184", "第184條"), ("第184條", "第184條"), ("15-1", "第15-1條"), ("第15條之1", "第15-1條"), ("", None),
])
def test_article_numbers_are_read_in_every_common_form(raw, want):
    assert canonical_article(raw) == want


def test_an_article_is_opened_from_either_set_and_an_invented_one_from_neither(conn):
    assert open_article("勞基法", "24", conn).statute_id == "勞動基準法"
    assert "普通傷病假" in open_article("勞工請假規則", "4", conn).content
    assert open_article("勞工請假規則", "99", conn) is None
    assert open_article("網購糾紛處理法", "1", conn) is None


def test_the_lookup_set_repeats_no_law_of_the_ranked_corpus(conn):
    ranked = {r[0] for r in conn.execute("SELECT DISTINCT statute_id FROM statutes")}
    assert lookup_laws() and not ranked & set(lookup_laws())


def test_a_named_article_that_does_not_exist_is_dropped_and_reported(conn):
    names = '{"articles":[{"law":"勞工請假規則","no":"4"},{"law":"勞工請假規則","no":"99"}]}'
    got = answer_plain("想請病假", [], _model(names, GOOD), conn)
    assert got.named == ["勞工請假規則第4條"] and got.not_found == ["勞工請假規則99"]
    assert got.ok and not got.removed


def test_a_citation_outside_the_sources_never_reaches_the_reader(conn):
    names = '{"articles":[{"law":"勞工請假規則","no":"4"}]}'
    bad = GOOD.replace("現在怎麼做", "2. 勞工請假規則第99條也這樣規定。\n\n現在怎麼做")
    got = answer_plain("想請病假", [], _model(names, bad, repaired=bad), conn)
    assert "第99條" not in got.text and got.removed
    assert "勞工請假規則第4條" in got.text


def test_the_page_falls_back_when_the_model_returns_nothing(conn):
    _, state = handle_turn(SessionState(), "退租後房東不退押金,說要抵違約金")
    for _ in range(6):
        if state.stage is Stage.READY_FOR_STAGE3:
            break
        _, state = handle_turn(state, "請幫我分析")
    result = advance_to_plain(state, llm=lambda _p: "", conn=conn)
    assert result.plain is None and result.stage3.retrieved


def test_simplified_characters_and_stray_english_do_not_reach_the_reader(conn):
    names = '{"articles":[{"law":"勞工請假規則","no":"4"}]}'
    slip = GOOD.replace("可以請病假。", "你有权請病假,這是你的 defense。")
    clean = GOOD.replace("可以請病假。", "你有权請病假,這是你的理由。")
    got = answer_plain("想請病假", [], _model(names, slip, repaired=clean), conn)
    assert "你有權請病假,這是你的理由。" in got.text


def test_only_the_sentence_with_a_rejected_citation_is_removed(conn):
    names = '{"articles":[{"law":"勞工請假規則","no":"4"}]}'
    bad = GOOD.replace("可以請病假。", "可以請病假。勞工請假規則第99條也這樣說。")
    got = answer_plain("想請病假", [], _model(names, bad, repaired=bad), conn)
    assert "可以請病假。" in got.text and "第99條" not in got.text and got.ok


def test_a_real_article_named_in_book_marks_is_kept(conn):
    names = '{"articles":[{"law":"勞工請假規則","no":"4"}]}'
    got = answer_plain("想請病假", [], _model(names, GOOD.replace("勞工請假規則第4條", "《勞工請假規則》第4條")), conn)
    assert "勞工請假規則第4條" in got.text and not got.removed


def test_an_amended_article_changes_on_the_day_it_takes_effect(conn):
    old = conn.execute("SELECT content FROM statutes WHERE statute_id='民法' AND article_no='第1223條'").fetchone()[0]
    now = open_article("民法", "1223", conn)
    before, after = as_in_force(now, date(2027, 2, 16)), as_in_force(now, date(2027, 2, 17))
    assert "兄弟姊妹" in old and before.content == now.content
    assert "兄弟姊妹" not in after.content and after.effective_from == "2027-02-17"


def test_an_amendment_without_a_date_is_shown_as_not_yet_in_force(conn):
    row = conn.execute("SELECT statute_id, article_no, content, effective_from, effective_to, hierarchy_level, "
                       "source_url FROM statutes WHERE statute_id='性別平等工作法' AND article_no='第15條'").fetchone()
    leave = as_in_force(Statute(*row), date(2026, 12, 31))
    assert "產假八星期" in leave.content
    note = timing_note(leave, date(2026, 12, 31))
    assert "還沒施行" in note and "十四星期" in note
    assert "十四星期" in as_in_force(leave, date(2027, 1, 1)).content
    assert timing_note(open_article("性別平等工作法", "14", conn)) == ""


def test_every_amended_article_is_one_the_corpus_holds(conn):
    for (law, article), row in amendments().items():
        if row.get("added"):
            continue
        assert open_article(law, article, conn), (law, article)


def test_an_article_whose_paragraphs_start_on_two_days_shows_the_last_one_that_came(conn):
    """道交§35: paragraphs 6 and 15 start on 2026-12-31, the rest on 2026-10-31."""
    row = conn.execute("SELECT statute_id, article_no, content, effective_from, effective_to, hierarchy_level, "
                       "source_url FROM statutes WHERE statute_id='道路交通管理處罰條例' AND article_no='第35條'").fetchone()
    stored = Statute(*row)
    since = {d: as_in_force(stored, date.fromisoformat(d)).effective_from
             for d in ("2026-10-30", "2026-10-31", "2026-12-30", "2026-12-31")}
    assert list(since.values()) == [stored.effective_from, "2026-10-31", "2026-10-31", "2026-12-31"]
    assert "第15項自115年12月31日施行" in timing_note(stored, date(2026, 12, 31))


def test_an_article_stored_with_its_new_text_is_not_called_in_force_before_its_day(conn):
    row = conn.execute("SELECT statute_id, article_no, content, effective_from, effective_to, hierarchy_level, "
                       "source_url FROM statutes WHERE statute_id='道路交通管理處罰條例' AND article_no='第92-2條'").fetchone()
    stored = Statute(*row)
    assert timing_note(stored, date(2026, 12, 30)).startswith("上面是修正後的條文,還沒施行")
    assert timing_note(stored, date(2026, 12, 31)) == "施行日期:114年11月19日修正,自115年12月31日施行。"
    assert as_in_force(stored, date(2026, 12, 31)).effective_from == "2026-12-31"


def test_a_new_article_opens_and_is_verified_from_its_first_day(conn):
    said = "依性別平等工作法第16-1條,育兒假之日數,於每一子女不得超過六十日。"
    assert added_article("性別平等工作法", "第16-1條", date(2026, 12, 31)) is None
    assert "育兒假" in added_article("性別平等工作法", "第16-1條", date(2027, 1, 1)).content
    exists = [verify_answer(said, [], corpus_conn=conn, as_of_date=d)[0].exists for d in ("2026-12-31", "2027-01-01")]
    assert exists == [False, True]


def test_a_rule_from_the_look_up_set_changes_on_its_day_too(conn, monkeypatch):
    """The three labour rules of 2026-12-23: 60 days for the father's leave, not 15."""
    def on(day):
        class Day(date):
            @classmethod
            def today(cls):
                return day

        monkeypatch.setattr(lookup, "date", Day)

    on(date(2026, 12, 31))
    assert "十五日期間" in open_article("性別平等工作法施行細則", "7", conn).content
    assert open_article("育嬰留職停薪實施辦法", "10", conn) is None
    on(date(2027, 1, 1))
    assert "六十日期間" in open_article("性別平等工作法施行細則", "7", conn).content
    new = open_article("育兒留職停薪及育兒假實施辦法", "10", conn)
    assert "合併以三十日為限" in new.content and new.hierarchy_level == "命令"


def test_corpus_articles_whose_start_is_not_set_say_so(conn):
    for law, article in (("個人資料保護法", "12"), ("個人資料保護法", "21-3"), ("道路交通管理處罰條例", "18-1"), ("民法", "166-1")):
        assert "還沒定" in timing_note(open_article(law, article, conn)), (law, article)
    for law, article in (("個人資料保護法", "11"), ("道路交通管理處罰條例", "6"), ("民法", "166")):
        assert timing_note(open_article(law, article, conn)) == "", (law, article)


@pytest.mark.parametrize("provider,want", [("codex", "True"), ("ollama", "False"), ("hf", "False")])
def test_only_a_model_measured_good_enough_writes_the_plain_page(provider, want):
    import os
    import subprocess
    import sys

    env = {**os.environ, "LEGAL_AGENT_PROVIDER": provider}
    env.pop("LEGAL_AGENT_PLAIN_ANSWER", None)
    out = subprocess.run([sys.executable, "-c", "from legal_agent import config; print(config.PLAIN_ANSWER)"],
                         env=env, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == want


def test_a_sentence_that_leaned_on_a_removed_one_goes_with_it(conn):
    names = '{"articles":[{"law":"勞工請假規則","no":"4"}]}'
    bad = GOOD.replace("可以請病假。", "可以請病假。勞工請假規則第99條有上限。這項上限是0.17。你先看醫生。")
    got = answer_plain("想請病假", [], _model(names, bad, repaired=bad), conn)
    assert "可以請病假。你先看醫生。" in got.text and "0.17" not in got.text


def test_the_first_message_goes_straight_to_the_answer():
    state = skip_interview(SessionState(), "管委會能規定施工最多幾天嗎?")
    assert state.stage is Stage.READY_FOR_STAGE3 and state.user_text.startswith("管委會")


def test_agency_guidance_without_an_article_number_does_not_stop_the_answer(conn):
    rows = conn.execute("SELECT statute_id, article_no, content, effective_from, effective_to, hierarchy_level, "
                        "source_url FROM statutes").fetchall()
    notes = [Statute(*r) for r in rows if not any(ch.isdigit() for ch in (r[1] or ""))]
    assert notes and all(timing_note(s) == "" for s in notes)
    names = '{"articles":[{"law":"勞工請假規則","no":"4"}]}'
    assert answer_plain("樓上半夜一直敲打", notes[:2], _model(names, GOOD), conn).ok


def test_a_numbered_point_goes_whole_when_its_first_sentence_is_removed():
    text = "1. 民法第1條這樣說。你只賣二手物品就不適用。\n2. 留著。後面錯。還有這句。"
    assert _drop_sentences(text, {"民法第1條"})[0] == "2. 留著。後面錯。還有這句。"
    assert _drop_sentences(text, {"後面錯"})[0].endswith("2. 留著。還有這句。")


def test_a_real_article_cited_without_asking_is_opened_not_deleted(conn):
    names = '{"articles":[{"law":"勞動基準法","no":"38"}]}'
    got = answer_plain("想請病假", [], _model(names, GOOD), conn)
    assert "勞工請假規則第4條" in got.text and not got.removed
    assert any(s.statute_id == "勞工請假規則" for s in got.sources)


def test_an_amount_written_with_its_unit_is_read_whole():
    assert _amounts("最多新臺幣200萬元") == {2_000_000} and _amounts("NT$3千元") == {3_000}


def test_a_law_starts_at_midnight_in_taiwan():
    import time
    if hasattr(time, "tzset"):
        assert time.localtime(1798732800).tm_mday == 1      # 2026-12-31 16:00 UTC
