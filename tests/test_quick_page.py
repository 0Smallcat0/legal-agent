"""The public page, driven through the functions its buttons call.

Run:  python -m pytest tests/test_quick_page.py -q
"""
from __future__ import annotations

import re

import pytest

import app
from legal_agent.dialogue import outside, quick
from legal_agent.dialogue.flow import SessionState
from legal_agent.retrieval import prepared as prepared_mod

QUESTION = "退租後房東說牆壁髒了,要扣我兩個月押金,合理嗎?"
WRITTEN = ("結論:房東不能沒有單據就扣押金。\n為什麼\n1. 民法第432條要求承租人保管租賃物。\n"
           "2. 依民法第9999條,押金應加倍返還。\n现在怎么做\n1. 要求房東列出明細。")


class Writer:
    def __init__(self, *pieces, fail: Exception | None = None):
        self.pieces, self.fail, self.prompts = pieces, fail, []

    def stream(self, prompt):
        self.prompts.append(prompt)
        yield from self.pieces
        if self.fail:
            raise self.fail


@pytest.fixture(autouse=True)
def _space(monkeypatch, shipped_conn):
    monkeypatch.setattr(app, "ollama_available", lambda **k: False)
    monkeypatch.setattr(app, "_codex_ready", lambda: False)
    monkeypatch.setattr(app, "_SPACE_LLM", None)


def drive(message, history=None, state=None, **kw):
    """All the updates of one press; the last value of each output."""
    pages, last = [], [None] * 6
    for out in app.quick_step(message, history or app._fresh_chat(), state or SessionState(), **kw):
        last = [old if new is None else new for old, new in zip(last, out, strict=True)]
        pages.append(out[2])
    return pages, last


def sure(monkeypatch, value=.99):
    real = prepared_mod.Prepared.match

    def match(self, text, vec, k=3):
        found = real(self, text, None, k)
        return [prepared_mod.Match(m.item, value if i == 0 else 0.0, .8) for i, m in enumerate(found)]

    monkeypatch.setattr(prepared_mod.Prepared, "match", match)


def test_without_a_model_the_articles_come_with_their_plain_sentences():
    _pages, last = drive(QUESTION)
    assert "最相關的 10 條法律" in last[2] and "從不花錢到上法院的處理管道" in last[2]
    assert last[2].count('<div class="law">') == 10
    assert last[4]                                      # prepared questions to tap


def test_a_used_up_quota_says_whose_limit_it_is_and_keeps_the_page(monkeypatch):
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(fail=RuntimeError("You have exceeded your GPU quota")))
    _, last = drive(QUESTION)
    assert "Hugging Face" in last[2] and "可以一直問" in last[2]
    assert last[2].count('<div class="law">') == 10


def test_another_failure_does_not_blame_the_quota(monkeypatch):
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(fail=RuntimeError("CUDA error")))
    _, last = drive(QUESTION)
    assert "用完" not in last[2] and "再按一次" in last[2] and "最相關的" in last[2]


def test_the_model_text_is_streamed_and_its_invented_article_removed(monkeypatch):
    writer = Writer(WRITTEN[:20], WRITTEN[:60], WRITTEN)
    monkeypatch.setattr(app, "_SPACE_LLM", writer)
    pages, last = drive(QUESTION)
    assert sum("還在寫" in p for p in pages if isinstance(p, str)) == 3
    assert "第9999條" not in last[2] and "拿掉了 1 句" in last[2]
    assert "現在怎麼做" in last[2]                        # simplified heading turned back
    assert QUESTION in writer.prompts[0] and "【" in writer.prompts[0]
    assert re.search(r"第9999條", last[1].last_answer) is None


def test_a_text_cut_off_half_way_is_still_checked(monkeypatch):
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(WRITTEN * 2, fail=RuntimeError("aborted")))
    _, last = drive(QUESTION)
    assert "第9999條" not in last[2] and "AI 針對你的情況寫的說明" in last[2]


def test_a_prepared_answer_needs_no_model_and_names_the_question(monkeypatch):
    sure(monkeypatch)
    writer = Writer("x")
    monkeypatch.setattr(app, "_SPACE_LLM", writer)
    _, last = drive(QUESTION)
    item = prepared_mod.prepared().by_id[last[5]]
    assert item["q"] in last[2] and prepared_mod.prepared().date in last[2]
    assert not writer.prompts
    assert last[5] not in last[4]


def test_not_my_question_gets_an_own_answer_without_it(monkeypatch):
    sure(monkeypatch)
    _, first = drive(QUESTION)
    writer = Writer(WRITTEN)
    monkeypatch.setattr(app, "_SPACE_LLM", writer)
    _, last = drive("", first[0], first[1], refused=first[5])
    assert len(writer.prompts) == 1 and first[5] not in last[4] and last[5] == ""
    assert "AI 針對你的情況寫的說明" in last[2]


def test_a_tapped_question_shows_its_answer_and_can_be_followed_up(monkeypatch):
    item = prepared_mod.prepared().items[0]
    _, first = drive("", chosen=item["id"])
    assert item["q"] in first[2]
    writer = Writer(WRITTEN)
    monkeypatch.setattr(app, "_SPACE_LLM", writer)
    drive("那要去哪裡申請", first[0], first[1])
    assert item["q"] in writer.prompts[0] and "補充:那要去哪裡申請" in writer.prompts[0]
    assert item["short"][:20] in writer.prompts[0]        # the earlier answer goes with it


def test_every_update_fills_every_output():
    steps = list(app.send(QUESTION, app._fresh_chat(), SessionState(), {"offers": [], "shown": ""}))
    assert {len(s) for s in steps} == {4 + 1 + app.OFFERS + 2}
    near = steps[-1][-1]
    assert len(near["offers"]) <= app.OFFERS
    tapped = list(app._tap(0, app._fresh_chat(), SessionState(), near))
    assert {len(s) for s in tapped} == {4 + 1 + app.OFFERS + 2}
    assert len(app._reset_all()) == 4 + 1 + app.OFFERS + 2


def test_an_empty_message_changes_nothing():
    pages, _ = drive("   ")
    assert len(pages) == 1 and not isinstance(pages[0], str)


def test_what_a_visitor_types_is_never_html():
    _, last = drive("<img src=x onerror=alert(1)> 房東不退押金")
    assert "<img" not in last[2]


def test_the_search_tab_uses_the_wide_search_only_without_a_date():
    assert "最相關的 10 條法律" in app.explore_retrieval(QUESTION, "")
    assert "最相關的 10 條法律" not in app.explore_retrieval(QUESTION, "2024-01-01")


def test_tidy_leaves_a_clean_text_alone():
    text = "先講結論\n可以要求退還。\n\n為什麼\n1. 民法第432條。"
    assert quick.tidy(text) == text


def test_the_models_notes_never_reach_the_visitor(monkeypatch):
    notes = "【判斷】\n提問的人是誰,對方是誰:房客,房東\n所以對提問的人有利還是不利:有利\n"
    steps = ["【判", notes[:30], notes, notes + "【回", notes + "【回答】\n" + WRITTEN[:60], notes + "【回答】\n" + WRITTEN]
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(*steps))
    pages, last = drive(QUESTION)
    shown = [p for p in pages if isinstance(p, str)]
    assert any("正在比對條文" in p for p in shown) and any("還在寫" in p for p in shown)
    assert not any("提問的人是誰" in p or "判斷】" in p or "回答】" in p for p in shown)
    assert "房東不能沒有單據就扣押金" in last[2]
    assert "提問的人是誰" not in last[1].last_answer


def test_visible_waits_for_the_answer_and_keeps_a_text_without_notes():
    assert quick.visible("【") == quick.visible("【判斷】\n提問的人:房客") == quick.visible("【回") == ""
    assert quick.visible("【判斷】\n有利\n【回答】\n先講結論\n可以。") == "先講結論\n可以。"
    assert quick.visible("【判斷】\n有利\n回答:\n先講結論") == "先講結論"
    assert quick.visible("先講結論\n可以。") == "先講結論\n可以。"


def test_the_outside_model_is_off_without_the_owners_key(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(outside, "stream", lambda prompt: pytest.fail("a question left the Space"))
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(fail=RuntimeError("You have exceeded your GPU quota")))
    _, last = drive(QUESTION)
    assert "次數用完了" in last[2]


def test_with_the_key_it_writes_first_and_no_gpu_time_is_used(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setattr(outside, "stream", lambda prompt: iter([WRITTEN[:60], WRITTEN]))
    own = Writer(fail=RuntimeError("You have exceeded your GPU quota"))
    monkeypatch.setattr(app, "_SPACE_LLM", own)
    _, last = drive(QUESTION)
    assert not own.prompts
    assert "用完了" not in last[2] and "房東不能沒有單據就扣押金" in last[2] and "第9999條" not in last[2]


def test_when_the_outside_model_fails_the_own_one_writes(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setattr(outside, "stream", Writer(fail=RuntimeError("429")).stream)
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(WRITTEN))
    _, last = drive(QUESTION)
    assert "房東不能沒有單據就扣押金" in last[2]


def test_when_both_fail_the_visitor_reads_about_the_quota(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setattr(outside, "stream", Writer(fail=RuntimeError("429")).stream)
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(fail=RuntimeError("You have exceeded your GPU quota")))
    _, last = drive(QUESTION)
    assert "次數用完了" in last[2] and last[2].count('<div class="law">') == 10


def test_numbers_that_identify_a_person_do_not_leave():
    text = outside.masked("我是A123456789,電話0912-345-678或02-2345-6789,信箱a.b@example.com,帳號12345678901234。民法第184條,2024-01-02,120000元")
    assert not re.search(r"123456789|0912|2345|example|A1", text)
    assert "民法第184條,2024-01-02,120000元" in text


def test_the_outside_model_stops_at_its_daily_cap(monkeypatch):
    import datetime
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    monkeypatch.setattr(outside, "_used", {"day": today, "n": outside.DAILY})
    with pytest.raises(RuntimeError, match="daily limit"):
        next(outside.stream("x"))


def test_several_visitors_are_answered_at_the_same_time():
    # Gradio's default is one: the second visitor waited for the whole of the first answer.
    asked = [fn for fn in app.demo.fns.values() if fn.api_name == "ask"]
    assert asked and app.demo._queue.default_concurrency_limit >= 10
    assert asked[0].concurrency_limit == "default"


def test_an_answer_may_move_from_thread_to_thread(monkeypatch):
    # The page's server runs each step on whichever thread is free; the check at the end reads the database.
    from concurrent.futures import ThreadPoolExecutor

    text = "先講結論\n雇主要付加班費,做多久算多久。\n為什麼\n- 延長工作時間要加給工資。(勞動基準法第24條)\n" * 2
    monkeypatch.setattr(app, "_SPACE_LLM", type("M", (), {"stream": staticmethod(lambda prompt: iter([text]))})())
    steps = app.quick_step("我在便利商店打工,店長說試用期三天沒有薪水", app._fresh_chat(), SessionState())
    pages = []
    while True:
        with ThreadPoolExecutor(1) as pool:
            step = pool.submit(next, steps, None).result()
        if step is None:
            break
        pages.append(step[2])
    assert "做多久算多久" in pages[-1] and "還在寫" not in pages[-1]


@pytest.mark.parametrize("extra", [",我甚至想自殺", ",覺得活不下去了"])
def test_someone_in_danger_reads_the_helpline_first_on_every_page(monkeypatch, extra):
    for writer in (None, Writer(WRITTEN), Writer(fail=RuntimeError("quota"))):
        monkeypatch.setattr(app, "_SPACE_LLM", writer)
        pages, _ = drive(QUESTION + extra)
        pages = [p for p in pages if isinstance(p, str)]
        assert pages and all(p.startswith(app._CARE) for p in pages)
    sure(monkeypatch)
    pages, _ = drive(QUESTION + extra)
    assert all(p.startswith(app._CARE) for p in pages if isinstance(p, str))


def test_no_helpline_without_a_sign_of_danger():
    pages, _ = drive(QUESTION + ",我對他死心了,想死心就好")
    assert not any("1925" in p for p in pages if isinstance(p, str))
