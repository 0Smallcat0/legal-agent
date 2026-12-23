"""The page a visitor gets (web/index.html) and the one function behind its first tab.

Run:  python -m pytest tests/test_light_page.py -q
"""
from __future__ import annotations

import re

import pytest

import app
from legal_agent.dialogue import quick
from tests.test_quick_page import QUESTION, WRITTEN, Writer, _space, sure  # noqa: F401  (_space is a fixture)


def ask(message, case=None, chosen="", refused=""):
    """Every step, and what the page holds at the end."""
    steps, held = list(app.say(message, case or {}, chosen, refused)), {}
    for step in steps:
        held.update(step)
    return steps, held


def test_the_page_is_complete_and_loads_nothing():
    page = app.light_page()
    assert "{{" not in page and len(page) < 120_000
    assert not re.search(r"<script[^>]+src=|<link[^>]+stylesheet|@import|url\(http", page)
    for name in ("法律諮詢", "合法節稅", "引用查核", "法規檢索", "評測結果", "送出", "算算看"):
        assert name in page
    for i in re.findall(r'\$\("([a-z]+)"\)', page):
        assert f'id="{i}"' in page, i


def test_every_function_the_page_calls_is_served():
    names = {d["api_name"] for d in app.demo.config["dependencies"]}
    if "say" not in names:
        pytest.skip("built with a local model: Gradio's page is used")
    assert {"say", "tax", "check_citations", "explore_retrieval", "compare_timeslice"} <= names


def test_the_articles_are_sent_once_while_the_text_grows(monkeypatch):
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(WRITTEN[:20], WRITTEN[:60], WRITTEN))
    steps, held = ask(QUESTION)
    assert sum('<div class="law">' in s.get("tail", "") for s in steps) == 1
    assert held["tail"].count('<div class="law">') == 10 and "AI 當場寫的" in held["top"]
    assert app._TAIL not in held["top"] + held["tail"] and held["offers"]
    assert held["case"]["text"] == QUESTION and held["case"]["last"]


def test_the_case_comes_back_with_the_next_question(monkeypatch):
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(WRITTEN))
    _, first = ask(QUESTION)
    _, second = ask("那我要去哪裡申訴", first["case"])
    assert QUESTION in second["case"]["text"] and "申訴" in second["case"]["text"]


def test_a_prepared_answer_can_be_refused(monkeypatch):
    sure(monkeypatch)
    _, held = ask(QUESTION)
    assert held["shown"] and "答案已經先寫好" in held["top"]
    _, other = ask("", held["case"], refused=held["shown"])
    assert not other["shown"] and '<div class="law">' in other["tail"]


def test_a_failed_text_is_marked_so_that_the_button_tries_again(monkeypatch):
    monkeypatch.setattr(app, "_SPACE_LLM", Writer(fail=RuntimeError("CUDA error")))
    assert ask(QUESTION)[1]["failed"]


def test_small_talk_says_what_to_write(monkeypatch):
    # told by the embedding, which the tests run without
    monkeypatch.setattr(quick.Found, "small_talk", True)
    _, held = ask("你好")
    assert "一兩句" in held["top"] and not held["case"]["text"]


def test_the_helpline_and_unknown_ids():
    assert "1925" in ask("被討債逼到想自殺")[1]["top"]
    assert ask("", chosen="no-such-answer") == ([], {})
