"""The page of the ChatGPT-plan mode: one message, one answer, then follow-ups."""
from __future__ import annotations

from types import SimpleNamespace

import app
from legal_agent.dialogue.flow import SessionState, Stage

ANSWER = "先講結論\n可以。\n為什麼\n| 情形 | 結果 |\n|---|---|\n| 甲<b> | 乙 |\n現在怎麼做\n1. 寫信。\n可以直接傳的話\n傳給誰:房東\n請退押金。"


def _result():
    return SimpleNamespace(
        answer=ANSWER, solution_text="", stage3=SimpleNamespace(related_judgments=()),
        plain=SimpleNamespace(text=ANSWER, verifications=[], sources=[]))


def _last(steps):
    return list(steps)[-1]


def test_a_follow_up_carries_the_case_and_the_previous_answer(monkeypatch):
    seen = []
    monkeypatch.setattr(app, "_codex_ready", lambda: True)
    monkeypatch.setattr(app, "codex_llm", lambda: None)
    monkeypatch.setattr(app, "advance_to_plain", lambda state, llm, conn, followup: seen.append(
        (state.user_text, followup)) or _result())
    history, state, page, box = _last(app.consult_step("房東不退押金", app._fresh_chat(), SessionState()))
    assert state.stage is Stage.READY_FOR_STAGE3 and box == "" and seen[0][1] == ""
    assert "<table" in page and "甲&lt;b&gt;" in page and "---" not in page and 'class="copy"' in page
    _last(app.consult_step("他說牆壁髒了", history, state))
    assert seen[1][0] == "房東不退押金" and "他說牆壁髒了" in seen[1][1] and "請退押金" in seen[1][1]


def test_a_failed_call_gives_the_text_back(monkeypatch):
    def fail(*_a, **_k):
        raise RuntimeError("no quota")
    monkeypatch.setattr(app, "_codex_ready", lambda: True)
    monkeypatch.setattr(app, "advance_to_plain", fail)
    history, state, _page, box = _last(app.consult_step("房東不退押金", app._fresh_chat(), SessionState()))
    assert box == "房東不退押金" and "沒有產生回答" in history[-1]["content"] and state.stage is Stage.TRIAGE
