"""The prewritten answers and what the model may do with them: pick, nothing else.

Run:  python -m pytest tests/test_cards.py -q
"""
from __future__ import annotations

import json
import re

import numpy as np
import pytest

from legal_agent import config
from legal_agent.data.lookup import open_article
from legal_agent.dialogue import cards
from legal_agent.retrieval import bank as bank_mod

A = cards.Card("房東可以扣押金嗎?", "不能隨便扣。", (("民法", "第432條"),), ("a1", "a2"))
B = cards.Card("押金多久要還?", "結清後就要還。", (("民法", "第455條"),), ("b1", "b2"))
C = cards.Card("押金可以抵房租嗎?", "要房東同意。", (("民法", "第421條"),), ("c1", "c2"))
RULE = cards.Card("", "租賃物要保持合用的狀態。", (("民法", "第423條"),))
CHOICE = {1: A, 2: B, 3: C, 4: RULE}
MESSAGE = "房東可以扣我的押金嗎?押金多久要還給我?押金可以抵最後一個月房租嗎?"


def test_every_card_is_complete_and_names_articles_that_can_be_opened(shipped_conn):
    data = json.loads((config.CORPUS_DIR / "cards_v1.json").read_text(encoding="utf-8"))["cards"]
    assert len(data) > 3000 and len({c["s"] for c in data}) == len(data)
    for c in data:
        assert 6 <= len(c["s"]) <= 70 and 18 <= len(c["t"]) <= 170 and len(c["n"]) == 2, c["s"]
        assert not re.search(r"第\s*\d+(-\d+)?\s*條", c["t"]), c["s"]
    missing = {(law, no) for c in data for law, no in c["a"] if open_article(law, no, shipped_conn) is None}
    assert not missing


def test_the_numbers_in_the_steps_are_real_hotlines():
    data = json.loads((config.CORPUS_DIR / "cards_v1.json").read_text(encoding="utf-8"))["cards"]
    known = {"110", "119", "113", "165", "1955", "1950", "1999", "1925", "1922", "1966", "1957", "1968", "1911"}
    for c in data:
        for number in re.findall(r"(?:打|撥|撥打)\s*(\d{3,4})(?!\d|-|\s*[元天日])", "".join(c["n"])):
            assert number in known, (number, c["s"])


def test_the_vector_of_a_card_finds_that_card():
    d = cards.deck()
    for i in (0, len(d.cards) // 2, len(d.cards) - 1):
        assert np.argmax(d.rows @ (d.rows[i] / np.linalg.norm(d.rows[i]))) == i


def test_picks_become_cards_word_for_word():
    text = "他是誰:房客\n問1:房東可以扣我的押金嗎\n選1:[1][2]\n問2:押金可以抵最後一個月房租嗎\n選2:[3]\n"
    answer = cards.read(text, CHOICE, MESSAGE)
    assert answer.groups == [[A, B], [C]] and not answer.left
    assert answer.steps == ["a1", "a2", "c1", "c2"]
    assert A.text in answer.text() and "民法第455條" in answer.text()


def test_what_the_model_writes_besides_numbers_is_dropped():
    answer = cards.read("你一定會贏。\n選1:[1] 因為依民法第9999條房東要賠十倍\n所以:不行", CHOICE, MESSAGE)
    assert answer.cards == [A] and "十倍" not in answer.text() and "9999" not in answer.text()


def test_unknown_numbers_and_repeats_are_ignored():
    assert cards.read("選1:[99][1]\n選2:[1]", CHOICE, MESSAGE).groups == [[A]]
    assert cards.read("選1:[99]", CHOICE, MESSAGE).cards == []


def test_a_card_goes_before_the_plain_sentence_of_an_article():
    assert cards.read("選1:[4][2]", CHOICE, MESSAGE).cards == [B]
    assert cards.read("選1:[4]", CHOICE, MESSAGE).cards == [RULE]


def test_a_question_without_a_card_is_named_only_when_it_is_his():
    text = "問1:房東可以扣我的押金嗎\n選1:[1]\n問2:押金多久要還給我\n選2:無\n問3:房客有沒有先繳違約罰鍰\n選3:無"
    assert cards.read(text, CHOICE, MESSAGE).left == ["押金多久要還給我"]


def test_the_line_still_being_written_waits():
    text = "問1:房東可以扣我的押金嗎\n選1:[1]"
    assert cards.read(text, CHOICE, MESSAGE, done=False).cards == []
    assert cards.read(text + "\n問", CHOICE, MESSAGE, done=False).cards == [A]
    assert cards.read(text, CHOICE, MESSAGE).cards == [A]


def test_the_questions_in_a_long_message():
    assert cards.questions("房東不退押金怎麼辦?") == []
    found = cards.questions("我提早解約。這樣合法嗎?還有押金可以抵最後一個月的房租嗎?")
    assert found[0] == "我提早解約,這樣合法嗎?" and len(found) == 2
    assert len(cards.questions("甲可以不還錢給我嗎?乙要不要負責任嗎?丙是不是也有錯?丁要賠多少錢給我?")) == cards.PARTS


def test_the_prompt_numbers_the_cards_and_holds_the_question(monkeypatch, shipped_conn):
    from legal_agent.dialogue import quick

    monkeypatch.setattr(bank_mod, "embed", lambda text: None)
    found = quick.search("退租後房東說牆壁髒了,要扣我兩個月押金,合理嗎?", shipped_conn)
    choice = cards.pool(found)
    text = cards.prompt(found, choice)
    assert found.question in text and f"[1] {choice[1].situation}" in text
    assert "押金" in "".join(c.situation for c in list(choice.values())[:8])
    assert cards.nearest(found).cards == []         # by words alone nothing is shown unpicked


@pytest.mark.parametrize("text", ["", "選", "選1", "選1:", "問1:"])
def test_an_unfinished_text_shows_nothing(text):
    assert cards.read(text, CHOICE, MESSAGE).cards == []


@pytest.mark.parametrize("text", ["網路買演唱會票被騙 3000 元", "買到假的演唱會門票", "我在臉書跟人買票,匯款後被封鎖", "IG 買鞋子匯款後賣家消失",
                                  "網友騙我投資 50 萬", "被假投資詐騙 20 萬", "我賣二手相機,買家用假匯款截圖騙我寄出",
                                  "投資群組叫我入金,現在領不出來", "我媽接到假檢察官電話匯了錢", "我在賣場買到假票",
                                  "我被假網拍騙了三萬", "接到假冒銀行的電話,照做後錢被轉走", "網路交友對方跟我借錢,匯過去就不見了",
                                  "投資平台說要繳保證金才能提領", "有人假冒我兒子借錢,我匯了五萬", "假房東收了我訂金就消失",
                                  "賣東西被假買家騙,點連結後錢被轉走", "求職被騙繳了保證金", "我是賣家,被買家的假匯款單騙了貨"])
def test_someone_cheated_reads_165_first(text):
    answer = cards.with_165(cards.Answer([[A]]), text)
    assert answer.cards[0].situation == cards.CHEATED and "165" in answer.cards[0].text and answer.cards[1] is A


@pytest.mark.parametrize("text", ["我把演唱會門票加價賣掉會怎樣", "我騙朋友借錢沒還", "我在網路賣東西被告詐欺", "我幫朋友領錢變成車手", "我的帳戶被拿去詐騙",
                                  "老闆騙我說試用期不用給薪水", "我網拍騙了別人錢", "收到假的發票", "房東不退押金",
                                  "我在網路上賣假的演唱會票,會怎樣", "買家說被騙要我退錢,我在臉書賣東西", "客人付款後就失聯,貨要怎麼辦",
                                  "我被誤認詐騙,網拍帳號被停", "朋友用假支票付我錢", "我被人檢舉網路詐騙", "我假冒別人賣票",
                                  "前男友騙我感情還借錢,網路認識"])
def test_the_other_side_and_other_matters_do_not(text):
    before = cards.Answer([[A]])
    assert cards.with_165(before, text) is before


def test_without_a_pick_no_card_is_the_answer():
    """The vector of a card itself: as near as anything can be, and still only offered."""
    from types import SimpleNamespace

    d = cards.deck()
    real = d.rows[0] / np.linalg.norm(d.rows[0])
    p = cards.prepared_mod.prepared()
    vec = np.linalg.lstsq(p.turn.T, real, rcond=None)[0] + p.centre
    answer = cards.nearest(SimpleNamespace(vec=vec, far=False))
    assert not answer.cards and answer.maybe[0] == d.cards[0] and len(answer.maybe) <= cards.NEAREST
    assert cards.nearest(SimpleNamespace(vec=vec, far=True)).maybe == []
