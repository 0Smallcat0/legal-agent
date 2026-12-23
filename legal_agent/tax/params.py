"""Every figure the tax calculator uses, by year, with the page it came from.

Income tax goes by INCOME year (ROC 115 = 2026, filed in May 2027). Estate and
gift tax go by the DATE of the death or the gift, so they have their own table.
A new year is a new entry here; no other module holds a yearly amount.
"""
from __future__ import annotations

from dataclasses import dataclass

MOF = "https://www.mof.gov.tw/singlehtml/384fb3077bb349ea973e7fc6f13b6974?cntId="
ETAX = "https://www.etax.nat.gov.tw/etwmain/tax-info/understanding/"

SOURCES = {
    "income115": ("財政部 114-11-27 公告:115 年度綜合所得稅免稅額、扣除額、課稅級距", MOF + "34b463dc8f1b49f29d440d92a6fd5139"),
    "living115": ("財政部 115-12-01 新聞稿:115 年度每人基本生活所需費用 22 萬元、未成年子女免稅額與保險費新制", MOF + "eaa048b49f3e42b6a31f9851fc907866"),
    "estate": ("財政部稅務入口網:遺產稅簡介(115、116 年免稅額、扣除額、級距)", ETAX + "tax-saving-manual/national/estate-and-gift-tax/QbA7Lqp"),
    "gift": ("財政部稅務入口網:贈與稅簡介(115、116 年免稅額、級距)", ETAX + "tax-saving-manual/national/estate-and-gift-tax/Zk0M2Ba"),
    "vat": ("財政部稅務入口網:網路交易課稅問答(起徵點貨物 10 萬、勞務 5 萬,每月 20 萬改用發票)", "https://www.etax.nat.gov.tw/etwmain/tax-info/network-transaction-taxtation-area/q-and-a"),
    "expense": ("財政部:114 年度執行業務者費用標準(115 年度的明年初才公告)", "https://law-out.mof.gov.tw/LawContent.aspx?id=GL011721"),
    "resident": ("財政部稅務入口網:居民和非居民怎麼分(31 天)", "https://www.etax.nat.gov.tw/etwmain/tax-info/understanding/tax-q-and-a/national/individual-income-tax/taxation-scope/filing/kEv9wMB"),
    "inherit": ("財政部:個人出售繼承取得的房地,新制和舊制怎麼分", "https://www.mof.gov.tw/singlehtml/384fb3077bb349ea973e7fc6f13b6974?cntId=6d27fbf173364c3aa0d3e9f0d25e57ca"),
    "rent": ("財政部:114 年度財產租賃必要損耗及費用標準 43%(115 年度的明年初才公告)", "https://law-out.mof.gov.tw/LawContent.aspx?id=GL011699"),
}


@dataclass(frozen=True)
class IncomeYear:
    roc: int
    exemption: int
    exemption_70: int
    exemption_minor_child: int      # +50% only from ROC 115 (所得稅法 §17, 2026-09-11)
    standard: int                   # single; a couple gets twice this
    salary_deduction: int
    disability: int
    brackets: tuple[tuple[int | None, int, int], ...]   # (top, rate %, quick deduction)
    basic_living: int
    labour_premium_capped: bool     # before ROC 115 勞保 etc. shared the 24,000 cap
    amt_exempt: int = 7_500_000
    amt_insurance_exempt: int = 37_400_000
    savings_cap: int = 270_000
    mortgage_cap: int = 300_000
    insurance_cap: int = 24_000
    tuition: int = 25_000
    preschool_first: int = 150_000
    preschool_next: int = 225_000
    care: int = 180_000
    rent: int = 180_000
    dividend_credit_pct10: int = 85     # 8.5 %
    dividend_credit_cap: int = 80_000
    dividend_flat: int = 28


INCOME = {
    114: IncomeYear(
        roc=114, exemption=97_000, exemption_70=145_500, exemption_minor_child=97_000,
        standard=131_000, salary_deduction=218_000, disability=218_000,
        brackets=((590_000, 5, 0), (1_330_000, 12, 41_300), (2_660_000, 20, 147_700),
                  (4_980_000, 30, 413_700), (None, 40, 911_700)),
        basic_living=213_000, labour_premium_capped=True,
    ),
    115: IncomeYear(
        roc=115, exemption=101_000, exemption_70=151_500, exemption_minor_child=151_500,
        standard=136_000, salary_deduction=227_000, disability=227_000,
        brackets=((610_000, 5, 0), (1_380_000, 12, 42_700), (2_770_000, 20, 153_100),
                  (5_190_000, 30, 430_100), (None, 40, 949_100)),
        basic_living=220_000, labour_premium_capped=False,
    ),
}


@dataclass(frozen=True)
class TransferYear:
    estate_exempt: int
    gift_exempt: int
    spouse: int = 5_530_000
    child: int = 560_000
    parent: int = 1_380_000
    disabled: int = 6_930_000
    dependant_sibling: int = 560_000
    funeral: int = 1_380_000
    marriage_gift: int = 1_000_000
    estate_brackets: tuple = ((56_210_000, 10, 0), (112_420_000, 15, 2_810_500), (None, 20, 8_431_500))
    gift_brackets: tuple = ((28_110_000, 10, 0), (56_210_000, 15, 1_405_500), (None, 20, 4_216_000))


# Key = ROC year of the death / the gift.
TRANSFER = {
    114: TransferYear(13_330_000, 2_440_000),
    115: TransferYear(13_330_000, 2_440_000),
    116: TransferYear(14_920_000, 2_730_000),
}

# 執行業務者費用標準 (ROC 114): share of the receipts deductible without books.
PROFESSIONS = {
    "程式設計師": 20, "著作人": 30, "表演人": 45, "律師": 30, "會計師": 35, "記帳士": 35,
    "建築師": 35, "地政士": 30, "技師": 35, "書畫家": 30, "工匠": 20, "美術工藝": 20,
    "一般經紀人": 20, "保險經紀人": 26, "心理師": 20, "營養師": 20, "專利師": 30,
    "不動產估價師": 35, "物理治療師": 43, "節目製作人": 45, "命理": 20,
}
ROYALTY_EXEMPT = 180_000        # 所得稅法 §4 I 23: 稿費、版稅、講演鐘點費 etc.
RENT_COST_PCT = 43

VAT_GOODS, VAT_SERVICES, VAT_INVOICE = 100_000, 50_000, 200_000     # per month
OVERSEAS_FLOOR = 1_000_000      # 所得基本稅額條例 §12: a household below it counts nothing
PENSION_WAGE_CAP = 150_000      # 勞退月提繳工資最高一級


def bracket_tax(net: int, brackets) -> int:
    """Quick formula; amounts under one dollar are dropped, as on the return."""
    if net <= 0:
        return 0
    for top, rate, minus in brackets:
        if top is None or net <= top:
            return net * rate // 100 - minus
    raise AssertionError("last bracket has no top")


def bracket_rate(net: int, brackets) -> int:
    for top, rate, _ in brackets:
        if top is None or net <= top:
            return rate
    raise AssertionError("last bracket has no top")
