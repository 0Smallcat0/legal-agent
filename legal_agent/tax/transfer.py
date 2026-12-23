"""Estate tax and gift tax (遺產及贈與稅法)."""
from __future__ import annotations

from dataclasses import dataclass

from .params import TRANSFER, TransferYear, bracket_tax


@dataclass(frozen=True)
class Estate:
    assets: int                             # official values, debts not yet taken off
    year: int = 115                         # ROC year of the death
    spouse: bool = False
    children: int = 0
    children_years_to_18: int = 0           # total years, each part year counted as one
    parents: int = 0
    disabled: int = 0                       # heirs with severe disability
    debts: int = 0
    exempt_property: int = 0                # §16 items and land free of estate tax
    spouse_claim: int = 0                   # 剩餘財產差額分配請求權, see `spouse_claim`
    inherited: int = 0                      # part of `assets` that already bore estate tax
    inherited_years: int = 0                # whole years since that inheritance


def estate_net(e: Estate) -> int:
    y = TRANSFER[e.year]
    total = e.assets - e.exempt_property
    earlier = 0
    if e.inherited:
        if e.inherited_years <= 5:          # §16(10): left out altogether
            total -= e.inherited
        elif e.inherited_years <= 9:        # §17(7): 80, 60, 40, 20 %
            earlier = e.inherited * (80 - 20 * (e.inherited_years - 6)) // 100
    minus = y.estate_exempt + y.funeral + e.debts + e.spouse_claim + earlier
    minus += y.spouse if e.spouse else 0
    minus += y.child * (e.children + e.children_years_to_18)
    minus += y.parent * e.parents + y.disabled * e.disabled
    return max(0, total - minus)


def estate_tax(e: Estate) -> int:
    return bracket_tax(estate_net(e), TRANSFER[e.year].estate_brackets)


def spouse_claim(own_marital: int, spouse_marital: int) -> int:
    """民法 §1030-1: half the difference of what each earned during the marriage."""
    return max(0, (own_marital - spouse_marital) // 2)


def gift_tax(total_in_year: int, year: int = 115, burden: int = 0) -> int:
    """Tax on ONE giver's gifts of a calendar year.

    `burden`: what the receiver takes over, including the transfer taxes that
    施行細則 §19 lets come off.
    """
    y: TransferYear = TRANSFER[year]
    return bracket_tax(max(0, total_in_year - y.gift_exempt - burden), y.gift_brackets)


def gift_plan(amount: int, givers: int, start_year: int = 115) -> dict:
    """Move `amount` tax free by splitting it over givers and calendar years.

    The first slice goes before 31 December, the next right after New Year.
    """
    at_once = gift_tax(amount, start_year)
    left, year, steps = amount, start_year, []
    while left > 0 and len(steps) < 30:
        room = TRANSFER[min(year, max(TRANSFER))].gift_exempt * givers
        give = min(left, room)
        steps.append((year, give))
        left -= give
        year += 1
    return {"tax_at_once": at_once, "steps": steps, "years": len(steps)}
