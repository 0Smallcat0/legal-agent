"""Individual income tax for one return: five filing methods times two ways to
tax dividends (所得稅法 §15), the reliefs of §17, the basic-living difference
(納稅者權利保護法 §4) and the alternative minimum tax (所得基本稅額條例).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from .params import INCOME, OVERSEAS_FLOOR, IncomeYear, bracket_rate, bracket_tax

SELF, SPOUSE, CHILD, PARENT, SIBLING, OTHER = "self", "spouse", "child", "parent", "sibling", "other"

METHODS = (
    "全部合併計稅",
    "本人薪資分開計稅",
    "配偶薪資分開計稅",
    "本人各類所得分開計稅",
    "配偶各類所得分開計稅",
)


@dataclass(frozen=True)
class Person:
    name: str
    rel: str = SELF
    age: int = 40
    salary: int = 0             # gross for the year
    dividends: int = 0
    interest: int = 0           # bank interest, the kind the 270,000 relief covers
    other: int = 0              # every other income, already net of its costs
    disabled: bool = False
    care: bool = False          # meets the ministry's long-term-care definition
    college: bool = False       # child in college (25,000)
    insurance: int = 0          # life / accident premiums, capped per person
    health: int = 0             # 健保 premiums
    labour: int = 0             # 勞保, 國保, 農保 premiums
    medical: int = 0

    @property
    def minor_child(self) -> bool:
        return self.rel == CHILD and self.age < 18


@dataclass(frozen=True)
class Return:
    """One household return. `people[0]` is the taxpayer."""

    people: tuple[Person, ...]
    rent: int = 0               # home rent paid, after subsidies
    owns_home: bool = False
    mortgage_interest: int = 0
    donation: int = 0           # capped at 20 % of gross income
    gov_donation: int = 0
    disaster: int = 0
    withheld: int = 0
    overseas: int = 0
    unlisted_gain: int = 0      # unlisted shares and private funds
    insurance_benefit: int = 0  # taxable part, after the death-benefit exemption
    noncash_donation: int = 0
    foreign_tax: int = 0
    year: int = 115

    @property
    def spouse(self) -> Person | None:
        return next((p for p in self.people if p.rel == SPOUSE), None)


@dataclass
class Result:
    tax: int                    # what the household owes for the year, after the dividend credit
    method: str
    flat_dividends: bool
    itemised: bool
    exemptions: int
    deduction: int
    special: int
    living_gap: int             # 基本生活費差額
    net_main: int
    net_apart: int
    rate: int                   # highest rate any part reaches
    rent_or_care_denied: bool
    amt_extra: int = 0
    basic_income: int = 0
    credit: int = 0
    steps: list[tuple[str, int]] = field(default_factory=list)


def exemption_of(p: Person, y: IncomeYear) -> int:
    if p.minor_child:
        return y.exemption_minor_child
    if p.age >= 70 and p.rel in (SELF, SPOUSE, PARENT):
        return y.exemption_70
    return y.exemption


def net_salary(p: Person, y: IncomeYear) -> int:
    return max(0, p.salary - y.salary_deduction)


def itemised_total(r: Return, y: IncomeYear, savings: int, gross: int) -> int:
    total = min(r.donation, gross // 5) + r.gov_donation + r.disaster
    for p in r.people:
        if p.rel in (SELF, SPOUSE, CHILD, PARENT):
            capped = p.insurance + (p.labour if y.labour_premium_capped else 0)
            total += min(capped, y.insurance_cap) + p.health
            total += 0 if y.labour_premium_capped else p.labour
        total += p.medical
    # §17: the savings relief already taken comes off the mortgage interest
    total += min(max(0, r.mortgage_interest - savings), y.mortgage_cap)
    return total


def _compute(r: Return, y: IncomeYear, method: int, flat: bool, itemise: bool, relief: bool) -> Result:
    """`relief`: claim rent and long-term care (both lost at 20 %, see `one_way`)."""
    people = r.people
    me, spouse = people[0], r.spouse
    apart = {1: me, 2: spouse, 3: me, 4: spouse}.get(method)
    whole = method in (3, 4)

    def income(p: Person) -> int:
        return net_salary(p, y) + p.interest + p.other + (0 if flat else p.dividends)

    # Savings relief: the joint part uses the 270,000 first, the separated part the rest.
    rest = [p for p in people if not (whole and p is apart)]
    sav_main = min(sum(p.interest for p in rest), y.savings_cap)
    sav_apart = min(apart.interest, y.savings_cap - sav_main) if whole else 0
    savings = sav_main + sav_apart

    exemptions = sum(exemption_of(p, y) for p in people)
    gross = sum(net_salary(p, y) + p.interest + p.other + p.dividends for p in people)
    standard = y.standard * (2 if spouse else 1)
    deduction = itemised_total(r, y, savings, gross) if itemise else standard

    special = savings + sum(y.disability for p in people if p.disabled)
    special += sum(y.tuition for p in people if p.rel == CHILD and p.college)
    small = sum(1 for p in people if p.rel == CHILD and p.age <= 6)
    if small:
        special += y.preschool_first + (small - 1) * y.preschool_next
    if relief:
        special += sum(y.care for p in people if p.care)
        special += 0 if r.owns_home else min(r.rent, y.rent)

    living_gap = max(0, y.basic_living * len(people) - exemptions - deduction - special)

    net_apart = 0
    apart_minus = 0
    if apart:
        own = exemption_of(apart, y)
        if whole:
            own += sav_apart + (y.disability if apart.disabled else 0)
            net_apart = max(0, income(apart) - own)
        else:
            net_apart = max(0, net_salary(apart, y) - own)
        apart_minus = own
    main_income = sum(income(p) for p in rest)
    if apart and not whole:
        main_income -= net_salary(apart, y)
    net_main = max(0, main_income - (exemptions + deduction + special + living_gap - apart_minus))

    dividends = sum(p.dividends for p in people)
    tax = bracket_tax(net_main, y.brackets) + bracket_tax(net_apart, y.brackets)
    credit = 0
    if flat:
        tax += dividends * y.dividend_flat // 100
    else:
        credit = min(dividends * y.dividend_credit_pct10 // 1000, y.dividend_credit_cap)
    rate = max(bracket_rate(net_main, y.brackets), bracket_rate(net_apart, y.brackets))

    # Alternative minimum tax: 20 % of basic income above 7.5 million.
    overseas = r.overseas if r.overseas >= OVERSEAS_FLOOR else 0
    basic = net_main + net_apart + (dividends if flat else 0)
    basic += overseas + r.unlisted_gain + r.insurance_benefit + r.noncash_donation
    added = overseas + r.unlisted_gain + r.insurance_benefit + r.noncash_donation
    extra = amt_extra(basic, tax - credit, overseas, added, r.foreign_tax, y)
    return Result(
        tax=tax - credit + extra, method=METHODS[method], flat_dividends=flat, itemised=itemise,
        exemptions=exemptions, deduction=deduction, special=special, living_gap=living_gap,
        net_main=net_main, net_apart=net_apart, rate=rate, rent_or_care_denied=False,
        amt_extra=extra, basic_income=basic, credit=credit,
    )


def amt_extra(basic: int, regular: int, overseas: int, added: int, foreign_tax: int, y: IncomeYear) -> int:
    """What the minimum tax adds on top of the regular tax (基本稅額條例 §4, §13).

    `added` is everything counted besides ordinary income: the foreign tax credit
    is capped at overseas income's share of it.
    """
    basic_tax = max(0, basic - y.amt_exempt) * 20 // 100
    gap = basic_tax - max(0, regular)
    if gap <= 0:
        return 0
    if foreign_tax and overseas and added:
        gap -= min(foreign_tax, round(gap * overseas / added))
    return gap


def one_way(r: Return, method: int, flat: bool, itemise: bool) -> Result:
    """One combination, with §17's rule that rent and care relief fall away."""
    y = INCOME[r.year]
    wants = (r.rent and not r.owns_home) or any(p.care for p in r.people)
    if not wants:
        return _compute(r, y, method, flat, itemise, relief=False)
    with_relief = _compute(r, y, method, flat, itemise, relief=True)
    if not flat and with_relief.rate < 20 and with_relief.basic_income <= y.amt_exempt:
        return with_relief
    return replace(_compute(r, y, method, flat, itemise, relief=False), rent_or_care_denied=True)


def all_ways(r: Return) -> list[Result]:
    methods = range(5) if r.spouse else range(1)
    flats = (False, True) if any(p.dividends for p in r.people) else (False,)
    return [one_way(r, m, f, i) for m in methods for f in flats for i in (False, True)]


def best(r: Return) -> Result:
    """The cheapest lawful combination, which is also what the filing software picks."""
    return min(all_ways(r), key=lambda x: (x.tax, x.flat_dividends, x.itemised))
