"""Search the lawful choices open to one case and price each on its own numbers."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field, replace
from itertools import product

from . import business, property
from .case import Case
from .income import CHILD, PARENT, SIBLING, Person, Result, Return, best, one_way
from .params import INCOME, OVERSEAS_FLOOR, PENSION_WAGE_CAP, PROFESSIONS, TRANSFER, VAT_INVOICE
from .transfer import Estate, estate_net, estate_tax, gift_plan, gift_tax, spouse_claim
from .ways import BY_ID, MAY, WAYS, YEAR_END, Way, lump_taxable, sole_and_company


@dataclass
class Finding:
    way: Way
    saving: int | None          # None: no amount for this case
    text: str
    auto: bool = False          # the filing software already does it
    useless: bool = False       # lawful, but worth nothing here


@dataclass
class Advice:
    headline: str = ""
    before: int | None = None
    after: int | None = None
    findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    topics: list[Way] = field(default_factory=list)     # shown with their examples


def n(x: int) -> str:
    return f"{x:,}"


def _other_income(c: Case, rent_way=business.rent_income) -> int:
    total = c.prize
    if c.fee:
        total += business.fee_income(c.fee, c.profession)
    if c.royalty:
        total += business.fee_income(c.royalty, "著作人")
    if c.rent_in:
        total += rent_way(c.rent_in)
    return total + c.profit


def household(c: Case, parents: list[Person], *, rent=True, itemise=True, care=True, other: int | None = None) -> Return:
    me = c.me()
    if "pension" in c.flags:            # already paying in 6 %
        me = replace(me, salary=me.salary - min(me.salary // 12, PENSION_WAGE_CAP) * 6 // 100 * 12)
    me = replace(me, other=me.other + (_other_income(c) if other is None else other))
    people = [me, *(p for p in c.people[1:] if p.rel not in (PARENT, SIBLING)), *parents]
    if not care:
        people = [replace(p, care=False) for p in people]
    if not itemise:
        people = [replace(p, insurance=0, health=0, labour=0, medical=0) for p in people]
    return Return(tuple(people), rent=max(0, c.rent - c.rent_subsidy) if rent else 0, owns_home=c.owns_home,
                  mortgage_interest=c.mortgage if itemise else 0, donation=c.donation if itemise else 0,
                  withheld=c.withheld, overseas=c.overseas, year=c.year)


def alone(people: list[Person], year: int) -> int:
    """Tax of relatives nobody claims; a father and mother file together."""
    pair = [p for p in people if p.name in ("爸爸", "媽媽")]
    if len(pair) == 2:
        rest = [p for p in people if p not in pair]
        both = Return((replace(pair[0], rel="self"), replace(pair[1], rel="spouse")), year=year)
        return best(both).tax + alone(rest, year)
    return sum(best(Return((replace(p, rel="self"),), year=year)).tax for p in people)


def advise(c: Case, question: str = "", today: dt.date | None = None) -> Advice:
    today = today or dt.date.today()
    a = Advice()
    if c.foreign:
        a.topics = match(question)
        return a
    if c.blocked:
        a.headline = c.blocked
    elif (any(p.salary or p.dividends or p.interest or p.other for p in [*c.people, *c.siblings]) or _other_income(c)
          or c.overseas >= OVERSEAS_FLOOR):
        _income(c, a)
    if c.gift:
        _gift(c, a, today)
    if c.estate:
        _estate(c, a, today)
    if c.sell:
        _house(c, a, today)
    elif c.house_gain:
        _house_gain(c, a)
    if c.rent_in:
        _letting(c, a)
    if c.fee or c.royalty:
        _fees(c, a)
    if c.sales or c.profit:
        _shop(c, a)
    if c.overseas:
        _overseas(c, a)
    if c.lump:
        _lump(c, a)
    if "abroad" in c.flags:
        a.findings.append(Finding(BY_ID["residence"], None, "出國那年要先確認身分,兩種身分的算法完全不同。"))
    done = {f.way.id for f in a.findings}
    a.findings.sort(key=lambda f: (f.useless, f.auto, -(f.saving or 0)))
    if not a.headline:
        a.headline = _plain_headline(c)
    a.topics = [w for w in match(question) if w.id not in done]
    if not a.headline:
        best_one = next((f for f in a.findings if f.saving), None)
        if best_one:
            a.headline = f"最多可以少繳 {n(best_one.saving)} 元"
    return a


def _plain_headline(c: Case) -> str:
    """Cases with an answer but no household income to compute."""
    if c.overseas:
        return f"海外所得 {n(c.overseas)} 元,全家一年不到 100 萬,不用報"
    if c.sales:
        goods = "goods" in c.flags or "services" not in c.flags
        kind = business.vat_status(c.sales, goods)
        return {"免": "不用繳營業稅", "1%": f"要辦稅籍登記,營業稅一季約 {n(business.small_vat(c.sales))} 元",
                "5%": "要開發票,營業稅 5%,進貨的稅可以抵"}[kind]
    if c.lump and c.service_years:
        taxable = lump_taxable(c.lump, c.service_years)
        return f"一次領 {n(c.lump)} 元," + (f"其中 {n(taxable)} 元要算所得" if taxable else "全部免稅")
    if c.gift and not gift_tax(c.gift, 115):
        return f"{n(c.gift)} 元不用繳贈與稅"
    return ""


def match(question: str) -> list[Way]:
    """Ways whose keywords the question mentions, best first."""
    scored = [(sum(len(k) for k in w.keywords.split() if k in question), w) for w in WAYS]
    return [w for s, w in sorted(scored, key=lambda x: -x[0]) if s >= 2][:6]


def _describe(r: Result) -> str:
    bits = [r.method, "列舉扣除" if r.itemised else "標準扣除"]
    if r.flat_dividends:
        bits.append("股利 28% 分開計稅")
    return "、".join(bits)


def _income(c: Case, a: Advice) -> None:
    y = INCOME[c.year]
    parents = [p for p in c.people if p.rel in (PARENT, SIBLING)]
    claimable = [p for p in parents if p.rel == SIBLING or p.age >= 60 or "jobless" in c.flags or p.disabled or p.care]
    base = household(c, [], rent=False, itemise=False, care=False)
    sib_alone = alone(c.siblings, c.year)
    before = best(base).tax + alone(parents, c.year) + sib_alone

    # Every way to hand the parents to someone who may claim them.
    claimers = len(c.siblings) + 1
    table = {}
    for pick in product(range(claimers + 1), repeat=min(len(claimable), 4)):
        mine = [p for p, k in zip(claimable, pick, strict=False) if k == 1]
        total = best(household(c, mine)).tax
        for i, s in enumerate(c.siblings):
            theirs = [p for p, k in zip(claimable, pick, strict=False) if k == i + 2]
            total += best(Return((replace(s, rel="self"), *theirs), year=c.year)).tax
        total += alone([p for p, k in zip(claimable, pick, strict=False) if k == 0]
                       + [p for p in parents if p not in claimable] + claimable[4:], c.year)
        table[pick] = total
    choice = min(table, key=lambda k: (table[k], [x != 1 for x in k]))
    after = table[choice]
    mine = [p for p, k in zip(claimable, choice, strict=False) if k == 1]
    full = household(c, mine)
    result = best(full)

    # Parents nobody claims file for themselves; what they get back is theirs, not the household's.
    left = [p for p, k in zip(claimable, choice, strict=False) if k == 0]
    theirs = 0 if c.siblings else alone(left, c.year)
    before, after = before - theirs, after - theirs
    a.before, a.after = before, after
    who = "全家(含兄弟姊妹)" if c.siblings else "你家" if len(full.people) > 1 else "你"
    if before > after:
        a.headline = (f"{who} {c.year} 年度的所得稅,什麼都沒多報要繳 {n(before)} 元;該報的都報,"
                      + (f"只要繳 {n(after)} 元" if after >= 0 else f"可以退 {n(-after)} 元") + f",少 {n(before - after)} 元")
    else:
        a.headline = f"{who} {c.year} 年度的所得稅" + (
            f"是 {n(after)} 元" if after > 0 else f"不用繳,還可以退 {n(-after)} 元" if after < 0 else "不用繳")
    if c.siblings and claimable:
        a.notes.append(f"你和{'、'.join(s.name for s in c.siblings)}各自申報,{_where(c, claimable, choice)}下面是你這一戶:")
    how = _describe(result) if full.spouse else _describe(result).split("、", 1)[1]
    a.notes.append(f"最省的報法:{how};所得淨額 {n(result.net_main + result.net_apart)} 元,最高稅率 {result.rate}%。"
                   + (f"基本生活費差額另外減 {n(result.living_gap)} 元,報稅軟體會自動帶入。" if result.living_gap else ""))

    if "allowance" in c.flags:
        a.notes.append("給爸媽的錢本身不能扣,但每個月的轉帳紀錄,就是「有在扶養」的證明。")
    if "pension" in c.flags:
        a.notes.append("你已經自提 6%,上面的稅已經扣掉這一部分。")
    if "couple_to_be" in c.flags and full.spouse and not any(p.rel == CHILD for p in full.people):
        apart = sum(best(Return((replace(p, rel="self"),), year=c.year)).tax for p in full.people[:2])
        together = best(household(c, [])).tax
        a.notes.insert(0, f"沒結婚、各報各的合計 {n(apart)} 元;結婚後一起報 {n(together)} 元。"
                       + ("結婚不會多繳,薪水本來就可以分開計稅。" if together <= apart else f"一起報多 {n(together - apart)} 元。"))

    def add(way: str, saving: int, text: str, zero: str = "", auto: bool = False) -> None:
        if saving > 0:
            a.findings.append(Finding(BY_ID[way], saving, text, auto=auto))
        elif zero:
            a.findings.append(Finding(BY_ID[way], 0, zero, useless=True))

    def why_zero(without: Result) -> str:
        if result.tax <= 0:
            return "你本來就不用繳稅,多報這一項不會再少。"
        if result.rent_or_care_denied:
            return f"你家的稅率到了 {result.rate}%(或股利選了 28%),這一項依法不能用。"
        if without.living_gap:
            return f"沒報這一項時,基本生活費差額就會自動補上 {n(without.living_gap)} 元,所以多報不會再少。"
        return "有報沒報,稅算出來一樣多。"

    if claimable:
        none = best(household(c, []))
        names = "、".join(p.name for p in claimable)
        nobody = table[tuple(0 for _ in choice)]
        where = _where(c, claimable, choice)
        gain = nobody - after - theirs
        everyone = best(household(c, claimable)).tax
        if gain <= 0 and left and everyone > result.tax + alone(left, c.year):
            worse, own = everyone - result.tax - alone(left, c.year), alone(left, c.year)
            who_left = "、".join(p.name for p in left)
            refund = f"自己申報可以退 {n(-own)} 元" if own < 0 else f"自己申報要繳 {n(own)} 元" if own else "自己申報不用繳"
            a.findings.append(Finding(BY_ID["parent"], 0, f"不要報{who_left}。{who_left}{refund};報進來,全家反而多繳 {n(worse)} 元。", useless=True))
            a.notes.append(f"{who_left}不要報進來,讓{who_left}{refund}。")
        else:
            add("parent", gain, f"報扶養{names}:少 {n(gain)} 元。{where}", why_zero(none))
        if c.siblings:
            options = {}
            for k in range(1, claimers + 1):
                name = "你" if k == 1 else c.siblings[k - 2].name
                options[name] = table[tuple(k for _ in choice)]
            worst = max(options.values())
            listing = ";".join(f"{name}報,兩邊合計 {n(v)} 元" for name, v in options.items())
            add("who_claims", worst - after, f"{listing}。最省的是:{where}", "誰報都一樣。")
    for p in parents:
        if p not in claimable:
            a.notes.append(f"{p.name} {p.age} 歲,不到 60 歲要有「無謀生能力」的證明才能報扶養,這裡先沒算。")
    kids = [p for p in full.people if p.rel == CHILD]
    if kids:
        w = best(replace(full, people=tuple(p for p in full.people if p.rel != CHILD))).tax + alone(kids, c.year)
        add("kids", w - result.tax, f"{len(kids)} 個小孩有報進來,比沒報少 {n(w - result.tax)} 元。", auto=True)
    if any(p.disabled for p in full.people):
        w = best(replace(full, people=tuple(replace(p, disabled=False) for p in full.people)))
        add("disabled", w.tax - result.tax, f"身心障礙扣除額:少 {n(w.tax - result.tax)} 元(已經包含在上面的總數裡)。", why_zero(w))
    if any(p.care for p in full.people):
        w = best(household(c, mine, care=False))
        add("care", w.tax - result.tax, f"長照扣除額:少 {n(w.tax - result.tax)} 元(已經包含在上面的總數裡)。", why_zero(w))
    if c.rent:
        if c.owns_home:
            a.findings.append(Finding(BY_ID["rent"], 0, "你或家人名下有房子,房租扣除額不能用。", useless=True))
        else:
            w = best(household(c, mine, rent=False))
            add("rent", w.tax - result.tax, f"報房租 {n(min(full.rent, y.rent))} 元:少 {n(w.tax - result.tax)} 元。", why_zero(w))
    if c.mortgage or c.donation or any(p.insurance or p.health or p.labour or p.medical for p in full.people):
        w = best(household(c, mine, itemise=False))
        add("itemise", w.tax - result.tax, f"改用列舉扣除,合計 {n(result.deduction)} 元:少 {n(w.tax - result.tax)} 元。",
            "你寫的這些加起來沒有比標準扣除額多,用標準的就好,收據不用找。")
    if full.spouse:
        joint = one_way(full, 0, result.flat_dividends, result.itemised)
        add("spouse", joint.tax - result.tax, f"「{result.method}」比全部合併少 {n(joint.tax - result.tax)} 元。", auto=True)
    if any(p.dividends for p in full.people):
        other = min(one_way(full, m, not result.flat_dividends, i).tax
                    for m in (range(5) if full.spouse else range(1)) for i in (False, True))
        pick = "28% 分開計稅" if result.flat_dividends else "合併計稅、拿 8.5% 抵稅"
        add("dividend", other - result.tax, f"你家選「{pick}」,比另一種少 {n(other - result.tax)} 元。", auto=True)

    # Next year's move: 6 % of the wage into one's own pension account.
    saved, put = 0, 0
    people = list(full.people)
    for i, p in enumerate(full.people):
        if p.salary > y.salary_deduction and p.rel in ("self", "spouse") and not (i == 0 and "pension" in c.flags):
            wage = min(p.salary // 12, PENSION_WAGE_CAP)
            people[i] = replace(p, salary=p.salary - wage * 6 // 100 * 12)
            put += wage * 6 // 100 * 12
    if put:
        saved = result.tax - best(replace(full, people=tuple(people))).tax
        add("pension", saved, f"薪水不變的話,自提 6% 一年存 {n(put)} 元,每年少 {n(saved)} 元稅。這是申請之後才開始省的,沒算進上面的總數。")
    if c.withheld:
        back = c.withheld - result.tax
        if not c.siblings:
            a.headline = (f"報稅可以退 {n(back)} 元" if back > 0 else f"還要補繳 {n(-back)} 元" if back < 0 else "剛好不用補也不用退") + (
                f":{who}該繳 {n(max(0, result.tax))} 元,已經先扣 {n(c.withheld)} 元")
        add("withheld", back, f"已經先扣 {n(c.withheld)} 元,你該繳 {n(max(0, result.tax))} 元,申報可以退 {n(back)} 元。",
            f"先扣的 {n(c.withheld)} 元可以抵,還要補 {n(-back)} 元。")
    elif c.prize and "foreign_prize" not in c.flags:
        a.findings.append(Finding(BY_ID["withheld"], None, "比賽獎金通常先扣了 10%。把扣繳憑單上的金額寫進來,就能算出可以退多少;參賽花的錢可以先減。"))
    if c.scholarship:
        a.notes.append(f"獎學金 {n(c.scholarship)} 元沒有算進所得:不是替給錢的單位做事換來的,依所得稅法第 4 條免稅。如果要當助教、交研究成果才能領,就要算薪資。")
    if "student" in c.flags:
        _student(c, a, result)


def _where(c: Case, claimable: list[Person], choice: tuple[int, ...]) -> str:
    if not c.siblings:
        return ""
    names = {1: "你", 0: "自己"} | {i + 2: s.name for i, s in enumerate(c.siblings)}
    if len(set(choice)) == 1 and len(choice) > 1:
        return f"{'、'.join(p.name for p in claimable)}都給{names[choice[0]]}報。"
    return "、".join(f"{p.name}給{names[k]}報" for p, k in zip(claimable, choice, strict=False)) + "。"


def _student(c: Case, a: Advice, own: Result) -> None:
    """Own return, or on the parents' return: depends only on the parents' rate."""
    y = INCOME[c.year]
    me = household(c, []).people[0]
    taxable = max(0, me.salary - y.salary_deduction) + me.other + me.interest + me.dividends
    relief = (y.exemption_minor_child if me.age < 18 else y.exemption) + y.tuition
    if c.folks:
        f = [replace(p, rel=r, age=50) for p, r in zip(c.folks, ("self", "spouse"), strict=False)]
        apart = best(Return(tuple(f), year=c.year)).tax + max(0, own.tax)
        kid = replace(me, rel=CHILD, name="你", age=20 if me.age == 40 else me.age, college=True)
        joined = best(Return((*f, kid), year=c.year)).tax
        pick = "你自己報" if apart <= joined else "讓爸媽報你"
        a.notes.insert(0, f"你自己報,全家合計 {n(apart)} 元;讓爸媽報你,全家合計 {n(joined)} 元。{pick}比較省,差 {n(abs(apart - joined))} 元。")
        return
    parts = []
    for rate in (5, 12, 20, 30):
        diff = (relief - taxable) * rate // 100 + max(0, own.tax)
        parts.append(f"爸媽稅率 {rate}%:" + (f"讓他們報,全家少 {n(diff)} 元" if diff > 0 else f"你自己報,全家少 {n(-diff)} 元"))
    a.notes.append("你還是學生,可以自己報,也可以給爸媽報(二選一)。" + ";".join(parts) + "。(沒有算基本生活費差額)")


def _gift(c: Case, a: Advice, today: dt.date) -> None:
    roc = min(max(today.year - 1911, min(TRANSFER)), max(TRANSFER))
    couple = c.givers == 2
    y = TRANSFER[roc]
    marry = y.marriage_gift * 2 if "marry" in c.flags else 0
    left = max(0, c.gift - marry)
    one = gift_tax(c.gift, roc)
    plan = gift_plan(left, 2, roc)
    days = (dt.date(today.year, 12, 31) - today).days
    steps = "、".join(f"{yr} 年給 {n(amt)} 元(兩人各 {n((amt + 1) // 2)})" for yr, amt in plan["steps"][:6])
    text = f"一個人一次給 {n(c.gift)} 元要繳贈與稅 {n(one)} 元。爸媽兩人分開給:{steps},一毛都不用繳。"
    if plan["years"] > 6:
        text = f"一個人一次給 {n(c.gift)} 元要繳贈與稅 {n(one)} 元。爸媽兩人每年用滿免稅額,要分 {plan['years']} 年給完。"
    elif plan["years"] == 2:
        text += "最快元旦過後就給完" + (f",離年底還有 {days} 天。" if days < 60 else "。")
    if one and not marry and plan["years"] <= 6:
        a.headline = "爸媽兩人分開給就不用繳:" + "、".join(
            f"{yr} 年各給 {n((amt + 1) // 2)}" for yr, amt in plan["steps"]) + f" 元。一個人一次給要繳 {n(one)} 元"
    if one:
        a.findings.append(Finding(BY_ID["yearly_gift"], one, text))
    else:
        a.findings.append(Finding(BY_ID["yearly_gift"], None, f"{n(c.gift)} 元在一個人一年的免稅額 {n(y.gift_exempt)} 元以內,不用繳也不用申報。"))
    if marry:
        a.findings.append(Finding(BY_ID["marry"], gift_tax(y.gift_exempt + 1_000_000, roc) * 2, f"孩子結婚,爸媽可以再各給 100 萬,上面的分次給法已經先扣掉這 {n(marry)} 元。"))
    if one:
        a.findings.append(Finding(BY_ID["spouse_gift"], None, "錢都在一個人名下時,先轉一部分給配偶,兩人的額度才用得到。轉過去的錢要讓配偶真的能自己用;馬上原封不動轉給孩子,國稅局會當成都是你一個人給的,照樣課稅。" + ("" if couple else "只有一個人能給的話,每年的免稅額是上面的一半。")))
    a.findings.append(Finding(BY_ID["transfer_tax"], None, "如果給的是房子不是現金,先看這一條,孩子以後賣房的稅會差很多。"))


def _estate(c: Case, a: Advice, today: dt.date) -> None:
    living = c.dead == "你"
    roc = min(max(today.year - 1911, min(TRANSFER)), max(TRANSFER))
    e = Estate(c.estate, roc, spouse=c.heir_spouse, children=c.heir_children, parents=c.heir_parents, disabled=c.heir_disabled)
    now = estate_tax(e)
    y = TRANSFER[roc]
    a.notes.append(f"遺產 {n(c.estate)} 元,減免稅額 {n(y.estate_exempt)}、喪葬費 {n(y.funeral)} 和繼承人的扣除額之後,要課稅的是 {n(estate_net(e))} 元,"
                   f"遺產稅 {n(now)} 元。" + ("過世日在 116/1/1 以後,免稅額是 1,492 萬。" if roc < 116 else "115 年底以前過世的,免稅額是 1,333 萬。"))
    if not now:
        a.headline = f"遺產 {n(c.estate)} 元不用繳遺產稅,但還是要在 6 個月內申報"
        return
    if not living:
        a.headline = f"遺產稅大約 {n(now)} 元"
    if c.heir_spouse:
        claim = spouse_claim(c.estate, c.spouse_assets)
        less = now - estate_tax(replace(e, spouse_claim=claim))
        if not living:
            a.headline = f"遺產稅大約 {n(now)} 元;配偶先請求剩餘財產差額,最多可以降到 {n(now - less)} 元"
        name = f"配偶名下 {n(c.spouse_assets)} 元" if c.spouse_assets else "配偶名下先當 0(把金額寫進來會重算)"
        a.findings.append(Finding(BY_ID["claim"], less, f"如果這些都是婚後賺的、{name},配偶可以先請求 {n(claim)} 元,遺產稅少 {n(less)} 元。"))
        a.notes.append(f"降到 {n(now - less)} 元要成立,財產得都是結婚後賺的。配偶拿到的這一筆,將來過世時會再算一次遺產稅。")
        c.assumed.append(f"{c.dead}的財產都是婚後賺的")
        if not c.spouse_assets:
            c.assumed.append("配偶名下沒有財產")
    if c.heir_children + c.heir_spouse > 1:
        only = estate_tax(Estate(c.estate, roc, children=1))
        a.findings.append(Finding(BY_ID["renounce"], only - now, f"只留一個孩子繼承、其他人都拋棄,遺產稅會變成 {n(only)} 元,多繳 {n(only - now)} 元。大家都繼承再協議分割就好。"))
    if living:
        a.headline = a.headline or f"照 {roc} 年的規定,遺產稅大約 {n(now)} 元;現在開始分年給、把夫妻財產平衡,可以大幅降低"
        room = TRANSFER[max(TRANSFER)].gift_exempt * (2 if c.heir_spouse else 1)
        ten = estate_tax(replace(e, assets=max(0, c.estate - room * 10)))
        a.findings.append(Finding(BY_ID["early"], now - ten, f"{'夫妻兩人' if c.heir_spouse else '你'}每年用滿贈與免稅額給孩子,十年共 {n(room * 10)} 元,遺產稅少 {n(now - ten)} 元(過世前兩年內給的會加回來)。"))
        a.findings.append(Finding(BY_ID["insurance"], None, "想留給特定家人、也讓他們有現金繳稅,可以考慮早一點買壽險。"))
    else:
        a.findings.append(Finding(BY_ID["inherited"], None, "先查過世的人 9 年內有沒有繼承過已繳遺產稅的財產。"))


def _house(c: Case, a: Advice, today: dt.date) -> None:
    since_2016 = (today.year - 2016) * 12 + today.month - 1
    if c.held_months > since_2016:
        a.headline = a.headline or "這間房子不用繳房地合一稅,適用舊制"
        a.notes.append("104 年底以前買的房子不適用房地合一稅,是舊制:土地只繳土地增值稅,房屋的獲利併入綜合所得。這裡先不算。")
        return
    if not c.buy or not c.held_months:
        a.notes.append("要算房地合一稅,請寫:多少錢買、多少錢賣、買幾年了。")
        return
    s = property.Sale(c.sell, c.buy, c.held_months)
    now = property.sale_tax(s)
    if not now:
        a.headline = a.headline or "照你寫的價錢沒有獲利,不用繳房地合一稅,但 30 天內還是要申報"
        a.notes.append("賠錢賣也要申報:虧損可以在三年內抵別的房地獲利。")
        return
    a.headline = a.headline or f"現在賣,房地合一稅大約 {n(now)} 元(稅率 {property.rate(c.held_months)}%)"
    a.notes.append(f"獲利 {n(property.gain(s))} 元 = 賣價 − 買價 − 費用(沒單據按 3% 算 {n(property.presumed_fees(c.sell))} 元)。土地漲價總數額沒寫,實際會再少一點。")
    if "inherited" in c.flags:
        ten = property.sale_tax(replace(s, months=121))
        a.findings.append(Finding(BY_ID["inherited_home"], None, "先查過世的人哪一年買的。104 年底以前:用舊制,土地的獲利不用繳所得稅,只有房屋那一小部分併入綜合所得。"
                                  f"105 年以後:他持有的時間可以加進來算,加起來超過 10 年的話,稅是 {n(ten)} 元。"))
    wait = property.months_to_next_rate(c.held_months)
    if wait:
        later = property.sale_tax(replace(s, months=c.held_months + wait))
        a.findings.append(Finding(BY_ID["hold"], now - later, f"再等大約 {wait} 個月,稅率從 {property.rate(c.held_months)}% 變 {property.rate(c.held_months + wait)}%,少 {n(now - later)} 元。"))
    own = property.sale_tax(replace(s, self_use=True))
    if c.held_months >= 72:
        a.findings.append(Finding(BY_ID["self_use"], now - own, f"如果你或配偶設籍實際住滿 6 年、沒有出租:只要繳 {n(own)} 元,少 {n(now - own)} 元。"))
    else:
        a.findings.append(Finding(BY_ID["self_use"], now - own, f"自住滿 6 年才有 400 萬免稅,你還差 {72 - c.held_months} 個月;到時候" + (f"只要繳 {n(own)} 元。" if own else "一毛都不用繳。")))
    if c.rebuy:
        back = property.repurchase_refund(now, c.sell, c.rebuy)
        a.findings.append(Finding(BY_ID["rebuy"], back, f"兩年內買 {n(c.rebuy)} 元的自住房,可以退 {n(back)} 元。"))
    else:
        a.findings.append(Finding(BY_ID["rebuy"], now, f"賣的是自住房,而且兩年內再買自住房,價錢不低於 {n(c.sell)} 元,{n(now)} 元可以全部退回。"))
    fee = 100_000 * property.rate(c.held_months) // 100
    a.findings.append(Finding(BY_ID["receipts"], None, f"買進時的契稅、代書、仲介和裝潢,每找到 10 萬元的單據就少 {n(fee)} 元。賣出的費用沒有單據,已經先扣了 {n(property.presumed_fees(c.sell))} 元。"))


def _house_gain(c: Case, a: Advice) -> None:
    g = c.house_gain
    rows = [f"{label} {pct}%,{n(g * pct // 100)} 元" for label, pct in
            (("持有 2 年內", 45), ("2 到 5 年", 35), ("5 到 10 年", 20), ("超過 10 年", 15))]
    own = max(0, g - property.SELF_USE_EXEMPT) * 10 // 100
    if c.held_months:
        pct = property.rate(c.held_months)
        a.headline = f"房子獲利 {n(g)} 元,房地合一稅大約 {n(g * pct // 100)} 元(稅率 {pct}%)"
    else:
        a.headline = f"房子獲利 {n(g)} 元,稅看你持有多久:" + ";".join(rows)
    a.notes.append("把「多少錢買、多少錢賣、買幾年了」寫進來,會算得更準。過戶登記隔天起 30 天內要申報。")
    a.findings.append(Finding(BY_ID["self_use"], None, f"自己設籍住滿 6 年、沒有出租過的話,只要繳 {n(own)} 元。"))
    for way, text in (("rebuy", "兩年內買回自住房,繳過的稅可以全退或按比例退。"), ("receipts", "裝潢、仲介、代書的單據可以把獲利往下減。")):
        a.findings.append(Finding(BY_ID[way], None, text))


def _letting(c: Case, a: Advice) -> None:
    def tax(way) -> int:
        return best(household(c, [], other=_other_income(c, way))).tax

    now = tax(business.rent_income)
    has_income = any(p.salary for p in c.people)
    for way, fn, what in (("public", business.rent_income_public, "租給領租金補貼的房客"),
                          ("managed", business.rent_income_managed, "交給合法代管業管理一年以上")):
        less = now - tax(fn)
        drop = business.rent_income(c.rent_in) - fn(c.rent_in)
        text = f"月租 {n(c.rent_in)} 元,{what},要算的所得一年少 {n(drop)} 元"
        a.findings.append(Finding(BY_ID[way], less if less > 0 else None,
                                  text + (f",稅少 {n(less)} 元。" if less > 0 else "。" + ("" if has_income else "把你的年薪寫進來就能算出少多少稅。"))))


def _fees(c: Case, a: Advice) -> None:
    if c.fee:
        pct = PROFESSIONS[c.profession]
        std = c.fee * pct // 100
        a.findings.append(Finding(BY_ID["fee"], None, f"接案 {n(c.fee)} 元,先用「{c.profession}」的標準費用率 {pct}% 扣掉 {n(std)} 元,剩 {n(c.fee - std)} 元算所得。一年真的花超過 {n(std)} 元,就記帳照實扣。"))
        rate = best(household(c, [])).rate
        if rate <= 5:
            a.findings.append(Finding(BY_ID["cash"], 0, "你的稅率已經是最低的 5%,案子拖到明年才收款不會比較省。", useless=True))
        else:
            a.findings.append(Finding(BY_ID["cash"], None, f"你的稅率是 {rate}%。年底還沒完成的案子排到一月交件、一月收款,就算明年的所得;今年稅率比明年高才划算。"))
        if "foreign_client" in c.flags:
            a.findings.append(Finding(BY_ID["foreign_client"], None, "你人在台灣做的,外國客戶付的錢也是國內所得,上面已經照接案所得算進去。"))
    if c.royalty:
        rest = business.fee_income(c.royalty, "著作人")
        base = household(c, [])
        me = base.people[0]
        less = best(replace(base, people=(replace(me, other=me.other + c.royalty - rest), *base.people[1:]))).tax - best(base).tax
        a.findings.append(Finding(BY_ID["royalty"], less or None, f"稿費或講演費 {n(c.royalty)} 元,只有 {n(rest)} 元要算所得" + (f",比全額算少 {n(less)} 元。" if less else "。")))


def _shop(c: Case, a: Advice) -> None:
    if c.sales:
        goods = "goods" in c.flags or "services" not in c.flags
        kind = "賣東西" if goods else "賣服務"
        status = business.vat_status(c.sales, goods)
        floor = 100_000 if goods else 50_000
        text = {
            "免": f"每月 {n(c.sales)} 元,{kind}的起徵點是 {n(floor)} 元,不用繳營業稅。",
            "1%": f"每月 {n(c.sales)} 元,超過{kind}的起徵點 {n(floor)} 元,由國稅局按 1% 算,一季約 {n(business.small_vat(c.sales))} 元。要去辦稅籍登記。",
            "5%": f"每月 {n(c.sales)} 元,到了 {n(VAT_INVOICE)} 元就要開發票,稅率 5%,進貨的稅可以全額抵。",
        }[status]
        a.findings.append(Finding(BY_ID["vat"], None, text))
    if c.profit:
        sole, half = sole_and_company(c.profit, 50)
        _, kept = sole_and_company(c.profit, 0)
        text = f"一年淨賺 {n(c.profit)} 元(只看這筆生意):行號繳 {n(sole)} 元;開公司、分一半出來繳 {n(half)} 元,全部留公司繳 {n(kept)} 元。"
        less = sole - kept
        a.findings.append(Finding(BY_ID["company"], less if less > 0 else 0, text + ("" if less > 0 else "只看稅,現在不用開公司。"), useless=less <= 0))


def _overseas(c: Case, a: Advice) -> None:
    if c.overseas < OVERSEAS_FLOOR:
        a.findings.append(Finding(BY_ID["overseas"], None, f"海外所得 {n(c.overseas)} 元,全家一年不到 100 萬,完全不用計入。還有 {n(OVERSEAS_FLOOR - 1 - c.overseas)} 元的空間。"))
        return
    full = household(c, [])
    now = best(full)
    half = best(replace(full, overseas=c.overseas // 2))
    if now.amt_extra:
        less = now.tax - best(replace(full, overseas=0)).tax - 2 * (half.tax - best(replace(full, overseas=0)).tax)
        a.findings.append(Finding(BY_ID["overseas"], less or None, f"海外所得 {n(c.overseas)} 元讓你多繳最低稅負 {n(now.amt_extra)} 元。分兩年各實現一半,合計少 {n(less)} 元。"))
    else:
        a.findings.append(Finding(BY_ID["overseas"], None, f"海外所得 {n(c.overseas)} 元超過 100 萬,要全部計入基本所得額;你的基本所得額是 {n(now.basic_income)} 元,沒超過 750 萬,所以不用多繳。"))


def _lump(c: Case, a: Advice) -> None:
    if not c.service_years:
        a.findings.append(Finding(BY_ID["lump"], None, f"一次領 {n(c.lump)} 元,免稅的部分是年資乘 206,000 元。把年資寫進來就能算。"))
        return
    taxable = lump_taxable(c.lump, c.service_years)
    text = f"一次領 {n(c.lump)} 元、年資 {c.service_years} 年:免稅額 {n(206_000 * c.service_years)} 元,要算所得的是 {n(taxable)} 元。"
    base = household(c, [])
    me = base.people[0]
    same = best(replace(base, people=(replace(me, other=me.other + taxable), *base.people[1:]))).tax
    apart = best(base).tax + best(Return((Person("你", age=me.age, other=taxable),), year=c.year)).tax
    less = same - apart
    if less > 0:
        text += f"和薪水同一年領要繳 {n(same)} 元,錯開到沒有薪水的那一年,兩年合計 {n(apart)} 元,少 {n(less)} 元。"
    a.findings.append(Finding(BY_ID["lump"], less if less > 0 else None, text))


__all__ = ["MAY", "SIBLING", "YEAR_END", "Advice", "Finding", "advise", "match"]
