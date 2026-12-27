"""The public page, driven through the functions its buttons call.

Run:  python -m pytest tests/test_quick_page.py -q
"""
from __future__ import annotations

import re

import pytest

import app
from legal_agent.dialogue import cards, outside, written
from legal_agent.dialogue.flow import SessionState
from legal_agent.retrieval import prepared as prepared_mod

QUESTION = "退租後房東說牆壁髒了,要扣我兩個月押金,合理嗎?"
PICKED = "他是誰:房客,對方是房東\n問1:房東可以因為牆壁髒了扣我兩個月押金嗎\n選1:[1][2]\n"


class Writer:
    def __init__(self, *pieces, fail: Exception | None = None):
        self.pieces, self.fail, self.prompts = pieces, fail, []

    def stream(self, prompt):
        self.prompts.append(prompt)
        yield from self.pieces
        if self.fail:
            raise self.fail

    pick = stream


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
    assert "和你最像的情況" not in last[2]            # no embedding: words alone do not decide


def test_a_used_up_quota_says_whose_limit_it_is_and_keeps_the_page(monkeypatch):
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(fail=RuntimeError("You have exceeded your GPU quota")))
    _, last = drive(QUESTION)
    assert "Hugging Face" in last[2] and "可以一直問" in last[2]
    assert last[2].count('<div class="law">') == 10


def test_another_failure_does_not_blame_the_quota(monkeypatch):
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(fail=RuntimeError("CUDA error")))
    _, last = drive(QUESTION)
    assert "用完" not in last[2] and "再按一次" in last[2] and "最相關的" in last[2]


def shown_first(monkeypatch, *cards_shown):
    """The search is not the subject here: these cards come first."""
    real = cards.pool

    def pool(found, latest=""):
        rest = list(real(found, latest).values())
        return dict(enumerate([*cards_shown, *rest], 1))

    monkeypatch.setattr(cards, "pool", pool)


WALL = cards.Card("退租時牆壁髒了,房東可以扣押金嗎?", "正常使用的髒舊不能扣。", (("民法", "第432條"),), ("拍下牆壁。", "申請調處。"))
KEEP = cards.Card("押金多久要還?", "搬走並結清後就要還。", (("民法", "第455條"),), ("寫訊息定期限。", "申請調解。"))


def test_only_checked_cards_are_shown_and_nothing_the_model_adds(monkeypatch):
    shown_first(monkeypatch, WALL, KEEP)
    text = "房東一定要賠你十倍,依民法第9999條。\n" + PICKED + "所以你不能要求退還。\n"
    writer = Writer(text[:30], text[:-12], text)
    monkeypatch.setattr(app, "_SPACE_LLM", writer)
    pages, last = drive(QUESTION)
    pages = [p for p in pages if isinstance(p, str)]
    assert any("正在比對" in p for p in pages) and any("還在找" in p and WALL.text in p for p in pages)
    assert WALL.situation in last[2] and WALL.text in last[2] and KEEP.text in last[2] and "拍下牆壁" in last[2]
    assert not any("9999" in p or "十倍" in p or "所以你不能" in p for p in pages)
    assert QUESTION in writer.prompts[0] and WALL.text in last[1].last_answer


def test_when_nothing_fits_the_page_says_so(monkeypatch):
    monkeypatch.setattr(app, "_SPACE_LLM", Writer("問1:房東要扣我兩個月押金合理嗎\n選1:無\n"))
    _, last = drive(QUESTION)
    assert app._NOTHING in last[2] and "最相關的 10 條法律" in last[2] and "和你最像的情況" not in last[2]


def test_a_pick_cut_off_half_way_is_still_shown(monkeypatch):
    shown_first(monkeypatch, WALL, KEEP)
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(PICKED, fail=RuntimeError("aborted")))
    _, last = drive(QUESTION)
    assert WALL.text in last[2] and app._FAILED not in last[2]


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
    writer = Writer(PICKED)
    monkeypatch.setattr(app, "_SPACE_LLM", writer)
    _, last = drive("", first[0], first[1], refused=first[5])
    assert len(writer.prompts) == 1 and first[5] not in last[4] and last[5] == ""
    assert "和你最像的情況" in last[2]


def test_a_tapped_question_shows_its_answer_and_can_be_followed_up(monkeypatch):
    item = prepared_mod.prepared().items[0]
    _, first = drive("", chosen=item["id"])
    assert item["q"] in first[2]
    writer = Writer(PICKED)
    monkeypatch.setattr(app, "_SPACE_LLM", writer)
    drive("那要去哪裡申請", first[0], first[1])
    assert item["q"] in writer.prompts[0] and "補充:那要去哪裡申請" in writer.prompts[0]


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


def test_the_outside_model_is_off_without_the_owners_key(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(outside, "stream", lambda prompt: pytest.fail("a question left the Space"))
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(fail=RuntimeError("You have exceeded your GPU quota")))
    _, last = drive(QUESTION)
    assert "次數用完了" in last[2]


def test_with_the_key_it_picks_first_and_no_gpu_time_is_used(monkeypatch):
    shown_first(monkeypatch, WALL, KEEP)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setattr(outside, "stream", lambda prompt: iter([PICKED[:20], PICKED]))
    own = Writer(fail=RuntimeError("You have exceeded your GPU quota"))
    monkeypatch.setattr(app, "_SPACE_LLM", own)
    _, last = drive(QUESTION)
    assert not own.prompts
    assert "用完了" not in last[2] and WALL.text in last[2]


def test_when_the_outside_model_fails_the_own_one_picks(monkeypatch):
    shown_first(monkeypatch, WALL, KEEP)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setattr(outside, "stream", Writer(fail=RuntimeError("429")).stream)
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(PICKED))
    _, last = drive(QUESTION)
    assert WALL.text in last[2]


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

    shown_first(monkeypatch, WALL, KEEP)
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(PICKED))
    steps = app.quick_step("我在便利商店打工,店長說試用期三天沒有薪水", app._fresh_chat(), SessionState())
    pages = []
    while True:
        with ThreadPoolExecutor(1) as pool:
            step = pool.submit(next, steps, None).result()
        if step is None:
            break
        pages.append(step[2])
    assert WALL.text in pages[-1] and "還在找" not in pages[-1]


@pytest.mark.parametrize("extra", [",我甚至想自殺", ",覺得活不下去了"])
def test_someone_in_danger_reads_the_helpline_first_on_every_page(monkeypatch, extra):
    for writer in (None, Writer(PICKED), Writer(fail=RuntimeError("quota"))):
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


def test_cheated_with_the_quota_used_up_gets_165_and_not_the_sellers_fine(monkeypatch):
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(fail=RuntimeError("You have exceeded your GPU quota")))
    _, last = drive("網路買演唱會票被騙 3000 元")
    top = last[2].split(app._TAIL)[0]
    assert "打165" in top and "派出所" in top and "加價" not in top


def test_near_cards_nobody_picked_are_closed_and_say_so(monkeypatch):
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(fail=RuntimeError("You have exceeded your GPU quota")))
    monkeypatch.setattr(cards, "nearest", lambda found: cards.Answer(maybe=[WALL]))
    _, last = drive(QUESTION)
    assert f"<summary>{WALL.situation}</summary>" in last[2] and "分不出你是哪一邊" in last[2]
    assert "和你最像的情況" not in last[2] and app._NOTHING not in last[2]
    monkeypatch.setattr(cards, "nearest", lambda found: cards.Answer())
    assert app._NOTHING in drive(QUESTION)[1][2]


def test_the_limit_stands_under_the_answer(monkeypatch):
    shown_first(monkeypatch, WALL, KEEP)
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(PICKED))
    _, last = drive(QUESTION)
    assert "大約每六題有一題沒答到問的事" in last[2]


# ── the model that may write (dialogue/written.py) ──
WROTE = "他是:房客,對方是房東\n他最想知道:我可以拿回押金嗎\n卡片:[1][2]\n條文:[R1][民法第432條]\n直接回答:草稿說可以全部拿回。\n"
SENTENCE = "要看牆是不是你弄壞的:如果只是正常使用变舊,押金要還你。你可以要他賠 77 萬元。"


class Author:
    """The model behind `written.talk`: its first turn, what the readers say about each sentence, its rewrite."""
    def __init__(self, first, *readings, again="直接回答:" + SENTENCE, fail: Exception | None = None):
        self.first, self.readings, self.again, self.fail, self.asked = first, list(readings), again, fail, []

    def chat(self, messages):
        self.asked.append(messages[-1]["content"])
        if len(messages) == 1 and self.first:
            yield self.first[:60]
        yield self.first if len(messages) == 1 else self.again
        if self.fail:
            raise self.fail

    def chats(self, many):
        self.asked += [m[0]["content"] for m in many]
        sure, fault = self.readings.pop(0)
        return [f"毛病:{fault}\n判定:放\n把握:{n}" if n is not None else "毛病:" for n in sure]

    def answer(self, question, choice, articles):
        return written.talk(self.chat, self.chats, question, choice, articles)


def test_the_sentence_the_readers_let_through_stands_on_top(monkeypatch):
    shown_first(monkeypatch, WALL, KEEP)
    author = Author(WROTE, ((60, 90, 70), "要看牆壁怎麼壞的"), ((75, 80, 90), "無"))
    monkeypatch.setattr(app, "_SPACE_LLM", author)
    pages, last = drive(QUESTION)
    page = last[2]
    assert "使用變舊,押金要還你" in page and "77 萬" not in page and app._WRITTEN_NOTE in page
    assert page.index("押金要還你") < page.index(WALL.text) < page.index("最相關的 10 條法律")
    assert "民法第432條" in page and "拍下牆壁" in page and "押金要還你" in last[1].last_answer
    pages = [p for p in pages if isinstance(p, str)]
    assert any("核對過才會放上來" in p and WALL.text in p for p in pages) and "核對過才會放上來" not in page
    assert not any("草稿" in p for p in pages)
    # one question, three readers, one rewrite with their fault, three readers
    assert len(author.asked) == 8 and all(QUESTION in author.asked[i] for i in (0, 1, 5))
    assert "草稿說可以全部拿回" in author.asked[1] and "- 要看牆壁怎麼壞的" in author.asked[4] and "押金要還你" in author.asked[5]


def test_a_sentence_the_readers_doubt_is_not_shown(monkeypatch):
    shown_first(monkeypatch, WALL, KEEP)
    doubt = ((60, 90, 70), "太滿")
    for author in (Author(WROTE, doubt, doubt), Author(WROTE, ((100, 100, None), "無")), Author(WROTE, fail=RuntimeError("aborted")),
                   Author(WROTE, doubt, again="直接回答:無"), Author(WROTE, doubt, again="直接回答:要看牆是")):
        monkeypatch.setattr(app, "_SPACE_LLM", author)
        _, last = drive(QUESTION)
        assert WALL.text in last[2] and "民法第432條" in last[2] and app._PICKED_NOTE in last[2]
        assert "草稿" not in last[2] and app._FAILED not in last[2] and not author.readings


def test_no_time_left_means_no_sentence():
    author = Author(WROTE, ((100, 100, 100), "無"))
    said = list(written.talk(author.chat, author.chats, QUESTION, {}, [], left=lambda: 1.0))
    assert said[-1] == (WROTE, "") and len(author.asked) == 1


def test_a_used_up_quota_leaves_the_near_ones_and_the_articles(monkeypatch):
    monkeypatch.setattr(app, "_SPACE_LLM", Author("", fail=RuntimeError("You have exceeded your GPU quota")))
    _, last = drive(QUESTION)
    assert "Hugging Face" in last[2] and "最相關的 10 條法律" in last[2] and app._WRITTEN_NOTE not in last[2]


def test_an_unsure_model_leaves_no_answer(monkeypatch):
    monkeypatch.setattr(app, "_SPACE_LLM", Author("他是:房客\n卡片:無\n條文:無\n直接回答:無\n"))
    _, last = drive(QUESTION)
    assert app._NOTHING in last[2] and app._WRITTEN_NOTE not in last[2]


def test_who_was_cheated_reads_165_above_the_written_answer(monkeypatch):
    monkeypatch.setattr(app, "_SPACE_LLM", Author("卡片:無\n條文:無\n直接回答:可以要他還錢。\n", ((90, 90, 90), "無")))
    _, last = drive("我被網路賣家騙了,匯款之後他就封鎖我,錢拿得回來嗎?")
    assert last[2].index("165") < last[2].index("可以要他還錢")
