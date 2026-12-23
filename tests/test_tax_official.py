"""The tax sums against the Ministry of Finance's own worked examples.

Every expected number below is printed on a ministry page; none was computed
here first. Pages were read on 2026-12-23.
"""
from __future__ import annotations

import pytest

from legal_agent.tax import business, property, transfer
from legal_agent.tax.income import (
    CHILD,
    PARENT,
    SELF,
    SPOUSE,
    Person,
    Return,
    amt_extra,
    best,
    one_way,
)
from legal_agent.tax.params import INCOME, bracket_tax
from legal_agent.tax.transfer import Estate, estate_tax, gift_tax

ETAX = "https://www.etax.nat.gov.tw/etwmain/tax-info/understanding/"


def couple(his_salary: int, her_salary: int) -> Return:
    return Return(year=114, withheld=210_000, people=(
        Person("夫", SELF, 45, salary=his_salary, dividends=1_000_000, interest=150_000, other=400_000),
        Person("妻", SPOUSE, 44, salary=her_salary, dividends=600_000, interest=100_000, other=200_000),
        Person("子", CHILD, 20, interest=100_000),
    ))


@pytest.mark.parametrize("salaries, flat, payable", [
    # tax-saving-secret/GYvNwBz: five methods, dividends merged, then at 28 %
    ((2_018_000, 1_518_000), False, (744_400, 426_400, 486_560, 432_300, 388_400)),
    ((2_018_000, 1_518_000), True, (792_400, 588_000, 598_160, 610_880, 588_000)),
    # tax-q-and-a/.../exemption-scope/rule/LE0K8lg
    ((2_000_000, 1_500_000), False, (733_600, 417_400, 479_000, 423_300, 379_400)),
    ((2_000_000, 1_500_000), True, (781_600, 580_800, 592_400, 605_120, 580_800)),
])
def test_five_methods_two_dividend_ways(salaries, flat, payable):
    r = couple(*salaries)
    got = tuple(one_way(r, m, flat, itemise=False).tax - r.withheld for m in range(5))
    assert got == payable
    assert best(r).tax - r.withheld == 379_400 + (9_000 if salaries[0] == 2_018_000 else 0)


@pytest.mark.parametrize("people, exemptions_and_deductions, gap", [
    # 財政部 115-12-01 basic-living release, attached examples (ROC 115)
    ((Person("夫"), Person("妻", SPOUSE), Person("大", CHILD, 5), Person("小", CHILD, 3)), 1_332_000, 0),
    ((Person("夫"), Person("妻", SPOUSE), Person("女", CHILD, 20, college=True),
      Person("父", PARENT, 66), Person("母", PARENT, 64)), 802_000, 298_000),
])
def test_basic_living_difference(people, exemptions_and_deductions, gap):
    r = Return(people, rent=180_000 if gap == 0 else 0)
    got = one_way(r, 0, False, itemise=False)
    assert got.exemptions + got.deduction + got.special == exemptions_and_deductions
    assert got.living_gap == gap


@pytest.mark.parametrize("people, salary", [
    # The incomes at which renters pay nothing for ROC 115 (財政部 / 中央社 115-02-03;
    # the two rows with children use the exemption the 2026-09-11 amendment raised).
    ((Person("我", salary=644_000),), 644_000),
    ((Person("夫", salary=554_000), Person("妻", SPOUSE, salary=554_000)), 1_108_000),
    ((Person("夫", salary=700_000), Person("妻", SPOUSE, salary=709_500), Person("子", CHILD, 3)), 1_409_500),
    ((Person("夫", salary=893_000), Person("妻", SPOUSE, salary=893_000),
      Person("大", CHILD, 5), Person("小", CHILD, 3)), 1_786_000),
])
def test_tax_free_thresholds(people, salary):
    assert sum(p.salary for p in people) == salary
    joint = one_way(Return(people, rent=180_000), 0, False, itemise=False)
    assert joint.tax == 0
    richer = (Person("我", salary=people[0].salary + 1_000), *people[1:])
    assert one_way(Return(richer, rent=180_000), 0, False, itemise=False).tax == 50


@pytest.mark.parametrize("basic, regular, overseas, added, foreign, extra", [
    # tax-saving-manual/.../6xKrvGR, examples 1 to 3
    (5_500_000, 0, 0, 0, 0, 0),
    (11_500_000, 1_170_400, 0, 6_500_000, 0, 0),
    (13_800_000, 1_170_400, 5_800_000, 8_800_000, 130_000, 30_545),
])
def test_minimum_tax(basic, regular, overseas, added, foreign, extra):
    assert amt_extra(basic, regular, overseas, added, foreign, INCOME[115]) == extra


HEIRS = {"spouse": True, "children": 4, "disabled": 1}


@pytest.mark.parametrize("estate, tax", [
    # estate-and-gift-tax/3nMMRxw: one son inherits, or nobody renounces
    (Estate(75_100_000, 114, children=1), 6_164_000),
    (Estate(75_100_000, 114, **HEIRS), 4_569_000),
    # n7QmRkM: a road (left out) and land reserved for a park (deducted)
    (Estate(75_100_000, 114, exempt_property=23_000_000, **HEIRS), 2_269_000),
    # 8Pz2NJA: the same with farmland; 68.2 million counted, 37.1 million deducted
    (Estate(68_200_000, 114, exempt_property=37_100_000, **HEIRS), 169_000),
    # 97glExl: before and after giving the wife 76 million more than two years earlier
    (Estate(126_000_000, 114, spouse=True, children=4), 12_717_500),
    (Estate(50_000_000, 114, spouse=True, children=4), 2_752_000),
    # BPBz9Bl: 30 of 42 million was itself inherited 3, 6, 7, 8, 9 years earlier
    *[(Estate(42_000_000, 114, spouse=True, children=2, inherited=30_000_000, inherited_years=n), t)
      for n, t in ((3, 0), (6, 0), (7, 264_000), (8, 864_000), (9, 1_464_000))],
])
def test_estate_tax(estate, tax):
    assert estate_tax(estate) == tax


def test_gift_tax_with_transfer_taxes():
    # estate-and-gift-tax/6e19YRQ: the child pays the 350,000 of transfer taxes, or the parent does
    assert gift_tax(5_000_000, 114, burden=350_000) == 221_000
    assert gift_tax(5_350_000, 114, burden=350_000) == 256_000


@pytest.mark.parametrize("net, tax", [
    # ROC 115 quick table (財政部 114-11-27): each bracket top meets the next formula
    (610_000, 30_500), (1_380_000, 122_900), (2_770_000, 400_900), (5_190_000, 1_126_900),
])
def test_bracket_tops_join(net, tax):
    b = INCOME[115].brackets
    assert bracket_tax(net, b) == tax
    assert bracket_tax(net + 100, b) - tax in (12, 20, 30, 40)


def test_house_sale_examples():
    # 中區國稅局, on etax.nat.gov.tw/etwmain/web/ETW118W/CON/417/7377958374493469041: sold 25.00m, cost 15.00m, fees 1.00m, land increase 0.10m, own home
    assert property.sale_tax(property.Sale(25_000_000, 15_000_000, 80, 1_000_000, 100_000, True)) == 490_000
    # 高雄國稅局: 5 million of gain on a home of one's own
    assert property.sale_tax(property.Sale(15_000_000, 10_000_000, 80, 0, 0, True)) == 100_000
    # repurchase: sold 15m, bought 12m, 300,000 paid, 240,000 back
    assert property.repurchase_refund(300_000, 15_000_000, 12_000_000) == 240_000


def test_sales_tax_examples():
    # tax-saving-manual, business tax, 6opmkDW
    assert business.general_vat(300_000, 10_000) == 5_000
    assert business.small_vat(100_000, input_tax=10_000) == 2_000


def test_gift_brackets_and_next_year():
    assert transfer.gift_tax(2_440_000, 115) == 0
    assert transfer.gift_tax(2_730_000, 116) == 0
    assert transfer.gift_tax(2_730_000, 115) == 29_000
