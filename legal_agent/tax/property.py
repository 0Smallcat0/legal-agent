"""House-and-land gains tax for resident individuals (所得稅法 §4-5, §14-4 to §14-8)."""
from __future__ import annotations

from dataclasses import dataclass

RATES = ((24, 45), (60, 35), (120, 20), (None, 15))     # months held, up to and including
SELF_USE_EXEMPT = 4_000_000


@dataclass(frozen=True)
class Sale:
    price: int
    cost: int                       # purchase price; for an inheritance or gift the indexed official value
    months: int                     # months held, including the deceased's or the spouse's
    fees: int | None = None         # proven costs; None = 3 % of the price, at most 300,000
    land_value_increase: int = 0    # 土地漲價總數額
    self_use: bool = False          # six years' registration, ownership and residence, never let


def rate(months: int) -> int:
    return next(r for top, r in RATES if top is None or months <= top)


def presumed_fees(price: int) -> int:
    return min(price * 3 // 100, 300_000)


def gain(s: Sale) -> int:
    fees = presumed_fees(s.price) if s.fees is None else s.fees
    return max(0, s.price - s.cost - fees - s.land_value_increase)


def sale_tax(s: Sale) -> int:
    g = gain(s)
    if s.self_use:
        return max(0, g - SELF_USE_EXEMPT) * 10 // 100
    return g * rate(s.months) // 100


def months_to_next_rate(months: int) -> int | None:
    """How many more months until a lower rate starts (None: already the lowest)."""
    for top, _ in RATES:
        if top is not None and months <= top:
            return top - months + 1
    return None


def repurchase_refund(tax: int, sold: int, bought: int) -> int:
    """§14-8: tax back in proportion, all of it when the new home costs as much."""
    return tax if bought >= sold else tax * bought // sold
