"""The tax tab: reading a typed description, and choosing the cheaper lawful way."""
from __future__ import annotations

import datetime as dt
import random

import pytest

from legal_agent.tax import laws
from legal_agent.tax.advise import advise
from legal_agent.tax.case import parse
from legal_agent.tax.income import CHILD, PARENT, SPOUSE, Person, Return, all_ways, best, one_way
from legal_agent.tax.view import EXAMPLES, answer
from legal_agent.tax.ways import WAYS, sole_and_company

TODAY = dt.date(2026, 12, 23)


def people(text):
    return [(p.name, p.age, p.salary) for p in parse(text).people]


def finding(text, way):
    return next(f for f in advise(parse(text), text, TODAY).findings if f.way.id == way)


# ── reading ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("text", "want"), [
    ("我一個月賺6萬,太太一個月賺5萬", [("你", 40, 720_000), ("配偶", 40, 600_000)]),
    ("我年薪 150 萬,太太 90 萬", [("你", 40, 1_500_000), ("配偶", 40, 900_000)]),
    ("年薪100萬,兩個小孩一個5歲一個8歲", [("你", 40, 1_000_000), ("小孩一", 5, 0), ("小孩二", 8, 0)]),
    ("兼職家教一個月2萬,正職月薪5萬", [("你", 40, 840_000)]),
    ("今年年薪180萬,明年可能只有80萬", [("你", 40, 1_800_000)]),
    ("我和女友沒結婚,我年薪150萬她50萬", [("你", 40, 1_500_000), ("配偶", 40, 500_000)]),
    ("我年薪120萬,我姊年薪80萬,爸媽都70幾歲", [("你", 40, 1_200_000), ("爸爸", 75, 0), ("媽媽", 75, 0)]),
    ("我阿公阿嬤都八十幾歲,爸爸年薪100萬,我學生", [("爸爸", 50, 1_000_000), ("你", 20, 0), ("阿公", 85, 0), ("阿嬤", 85, 0)]),
    ("我年薪100萬,爸爸70媽媽68", [("你", 40, 1_000_000), ("爸爸", 70, 0), ("媽媽", 68, 0)]),
])
def test_reads_who_earns_what(text, want):
    assert people(text) == want


@pytest.mark.parametrize(("text", "field", "want"), [
    ("年薪100萬 房租每月20000 有領租金補貼每月4000", "rent_subsidy", 48_000),
    ("接案一年賺40萬", "fee", 400_000),
    ("去年賣房子賺了300萬要繳多少稅", "house_gain", 3_000_000),
    ("媽媽給我500萬買房,要繳稅嗎", "gift", 5_000_000),
    ("爸媽想給我 1000 萬買房", "gift", 10_000_000),
    ("我財產有8000萬,太太名下1000萬,兩個小孩都成年了", "spouse_assets", 10_000_000),
    ("爸爸過世,土地值3000萬,存款500萬", "estate", 35_000_000),
    ("我是學生,接案收入30萬,比賽獎金12萬被扣1.2萬", "withheld", 12_000),
    ("我是學生,接案收入30萬,比賽獎金12萬被扣1.2萬", "fee", 300_000),
    ("我是自由工作者,一年120萬", "fee", 1_200_000),
    ("我當Youtuber一年收入150萬", "fee", 1_500_000),
    ("阿公想把5000萬給三個孫子", "gift", 50_000_000),
    ("媽媽名下的房子想過戶給我,公告現值600萬", "gift", 6_000_000),
    ("爸爸走了,存款1200萬,一間房子公告現值800萬,媽媽70歲", "estate", 20_000_000),
    ("想賣掉媽媽留給我的房子,2020年繼承,當時公告現值400萬,現在賣1800萬", "buy", 4_000_000),
    ("我賣掉一間房子,賺了500萬,住了8年", "house_gain", 5_000_000),
    ("美股賺了80萬要報稅嗎", "overseas", 800_000),
])
def test_reads_the_amounts(text, field, want):
    assert getattr(parse(text), field) == want


def test_care_goes_to_the_person_it_describes():
    c = parse("我爸爸75歲失智請外勞看護,我年薪250萬,妹妹年薪90萬")
    assert [(p.name, p.care) for p in c.people] == [("你", False), ("爸爸", True)]
    assert [s.name for s in c.siblings] == ["妹妹"]


@pytest.mark.parametrize("text", ["", "你好", "asdf", "???"])
def test_nothing_to_read_shows_how_to_write(text):
    assert "可以這樣寫" in answer(text) or not text


# ── the naive choice costs more ──────────────────────────────────────────────
def test_disabled_mother_goes_to_the_brother_who_earns_less():
    text = "哥哥年薪 270 萬,我年薪 210 萬,媽媽 76 歲失能請外籍看護,給誰報比較省?"
    f = finding(text, "who_claims")
    assert f.saving == 427_600 - 407_940
    assert "媽媽給你報" in f.text


def test_renouncing_an_inheritance_costs_more():
    f = finding("爸爸過世,遺產 6000 萬,媽媽還在,三個小孩,有人說要拋棄繼承", "renounce")
    assert f.saving == 665_000


def test_care_relief_worth_nothing_is_said_so():
    f = finding("我年薪600萬,媽媽76歲失能請外籍看護", "care")
    assert f.useless and "依法不能用" in f.text


def test_joint_filing_is_never_forced_on_a_two_income_couple():
    r = Return((Person("你", salary=2_500_000), Person("配偶", SPOUSE, salary=1_800_000, interest=300_000)))
    assert best(r).tax < one_way(r, 0, False, False).tax


def test_flat_dividends_lose_for_an_ordinary_salary():
    r = Return((Person("你", salary=1_200_000, dividends=500_000),))
    assert one_way(r, 0, False, False).tax < one_way(r, 0, True, False).tax


def test_a_company_costs_a_small_owner_more():
    sole, half = sole_and_company(2_000_000, 50)
    _, kept = sole_and_company(2_000_000, 0)
    assert sole < half and sole < kept


def test_best_is_the_cheapest_of_every_way():
    rng = random.Random(7)
    for _ in range(200):
        family = [Person("你", salary=rng.randrange(0, 6_000_000), dividends=rng.randrange(0, 2_000_000)),
                  Person("配偶", SPOUSE, salary=rng.randrange(0, 3_000_000), interest=rng.randrange(0, 400_000))]
        family += [Person("小孩", CHILD, rng.randrange(0, 20)) for _ in range(rng.randrange(0, 3))]
        family += [Person("媽媽", PARENT, rng.randrange(60, 90), care=rng.random() < 0.5)]
        r = Return(tuple(family), rent=rng.choice((0, 240_000)))
        assert best(r).tax == min(x.tax for x in all_ways(r))


# ── gifts and property by date ───────────────────────────────────────────────
def test_ten_million_across_new_year_is_free():
    f = finding("爸媽想給我 1000 萬買房,要怎麼給才不用繳贈與稅?", "yearly_gift")
    assert f.saving == 756_000
    assert "115 年給 4,880,000" in f.text and "116 年給 5,120,000" in f.text


def test_waiting_for_the_five_year_rate():
    f = finding("房子 4 年半前買 1000 萬,現在要賣 1500 萬,自住", "hold")
    assert f.saving == 1_645_000 - 940_000


# ── the catalogue ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("way", WAYS, ids=lambda w: w.id)
def test_every_way_is_complete(way):
    assert all((way.who, way.do, way.papers, way.date, way.line, way.laws))
    for law, number, phrase in way.laws:
        assert phrase in laws.quote(law, number, phrase)
        assert laws.link(law, number).startswith("https://law.moj.gov.tw/")
    if way.example:
        text, saving = way.example()
        assert text and saving > 0


def test_ids_are_unique():
    assert len({w.id for w in WAYS}) == len(WAYS)


@pytest.mark.parametrize("text", EXAMPLES)
def test_the_examples_on_the_page_answer(text):
    a = advise(parse(text), text, TODAY)
    assert a.headline and a.findings and not parse(text).unclear
    assert "少" in answer(text, TODAY)


def test_typed_markup_is_escaped():
    assert "<script>" not in answer("我年薪100萬<script>alert(1)</script>爸爸<b>70歲</b>")


def test_a_clinic_gets_no_made_up_number():
    a = advise(parse("我是牙醫,診所一年收入500萬"), "", TODAY)
    assert "算不出來" in a.headline and not a.findings


def test_a_father_with_dividends_is_better_off_filing_himself():
    text = "我年薪120萬,爸爸70歲股利50萬"
    a = advise(parse(text), text, TODAY)
    alone = best(Return((Person("爸爸", age=70, dividends=500_000),))).tax
    both = best(Return((Person("你", salary=1_200_000), Person("爸爸", PARENT, 70, dividends=500_000)))).tax
    mine = best(Return((Person("你", salary=1_200_000),))).tax
    f = finding(text, "parent")
    assert alone < 0 and f.useless
    assert f"多繳 {both - mine - alone:,} 元" in f.text and f"退 {-alone:,} 元" in f.text
    assert f"{mine:,} 元" in a.headline


def test_the_headline_answers_how_to_give():
    text = "爸媽想給我 1000 萬買房,要怎麼給才不用繳贈與稅?"
    a = advise(parse(text), text, TODAY)
    assert "115 年各給 2,440,000" in a.headline and "116 年各給 2,560,000" in a.headline


def test_money_back_is_the_headline_for_a_student_with_withholding():
    text = "我是學生,接案一年40萬,比賽獎金20萬被扣2萬"
    a = advise(parse(text), text, TODAY)
    assert a.headline.startswith("報稅可以退 5,850 元")


def test_deferring_income_is_not_sold_to_the_lowest_bracket():
    assert finding("我接案寫程式一年 80 萬", "cash").useless
    assert not finding("我接案寫程式一年 200 萬", "cash").useless


def test_the_estate_answer_states_what_it_assumed():
    text = "爸爸過世,遺產 6000 萬,媽媽還在,三個小孩"
    c = parse(text)
    advise(c, text, TODAY)
    assert "爸爸的財產都是婚後賺的" in c.assumed and "配偶名下沒有財產" in c.assumed


def test_the_page_says_who_is_claimed_by_whom():
    text = "我年薪 80 萬,爸爸 71 歲沒有收入,媽媽 66 歲,有一個姊姊年薪 130 萬"
    a = advise(parse(text), text, TODAY)
    assert "爸爸、媽媽都給姊姊報" in a.notes[0]


@pytest.mark.parametrize("money", [
    "1500(美金)", "1500(USD)", "1500元(美金)", "1500,單位是美元", "1500 U.S. dollars", "8000 euros", "50萬yen", "3000 pounds", "ＵＳＤ 1500",
    "US＄1500", "1500 US", "20000 HK", "1500 美圓", "2000 菲律賓披索", "美金大概1500元", "0.5 BTC", "100 million won",
    "20000 新加坡元", "2000 新元", "1500 in USD", "1500/USD", "壹仟伍佰美元", "300000,客戶付的是美金", "300000,對方用美金付款",
    "US$1,500", "USD 1,500", "1500usd", "$1,500 USD", "1,500 美元", "1500美金", "一千五百美元", "3 萬美元", "US$ 1.5萬", "5k usd",
    "1500 鎂", "50 萬日圓", "JPY 500000", "¥500,000", "€8,000", "8000 歐元", "£5000", "HK$200,000", "港幣 20 萬",
    "人民幣 10 萬", "RMB 100000", "S$5,000", "9000 澳幣", "韓元 300 萬"])
@pytest.mark.parametrize("before", ["我年薪 60 萬,國外比賽獎金 ", "接案收入"])
def test_foreign_money_is_never_computed(before, money):
    page = answer(before + money)
    assert "是外幣" in page and "換成新台幣" in page
    assert "年度的所得稅" not in page and "我讀到的" not in page


@pytest.mark.parametrize("money", ["48,000 元", "48000元", "$48,000", "NT$48,000", "NTD 48000", "新台幣 48,000 元", "4 萬 8",
                                   "US$1,500(約 48,000 元)", "48,000 元(US$1,500)", "US$1,500,折合台幣 48,000 元"])
def test_new_taiwan_dollars_are_read_as_before(money):
    c = parse("我年薪 60 萬,比賽獎金 " + money)
    assert not c.foreign and c.prize == 48000 and c.people[0].salary == 600_000


@pytest.mark.parametrize("text", ["美股賺了80萬要報稅嗎", "日本客戶接案一年 50 萬元", "我會 PHP 8 和 CSS 3,接案 80 萬", "我年薪100萬,在美國工作",
                                  "年薪 120 萬,買美元基金配息 3 萬元台幣"])
def test_a_foreign_country_is_not_foreign_money(text):
    assert not parse(text).foreign


def test_a_prize_from_abroad_says_what_was_assumed():
    page = answer("年薪 60 萬,國外比賽獎金 5 萬元")
    assert "在國外參加的不能照這樣算" in page and "通常先扣了" not in page
    assert "通常先扣了" in answer("年薪 60 萬,比賽獎金 5 萬元")
