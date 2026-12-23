"""Rent, freelance fees, sales tax, and sole trader against company."""
from __future__ import annotations

from .params import (
    PROFESSIONS,
    RENT_COST_PCT,
    ROYALTY_EXEMPT,
    VAT_GOODS,
    VAT_INVOICE,
    VAT_SERVICES,
)

COMPANY_FREE = 120_000


def fee_income(receipts: int, profession: str) -> int:
    """Taxable part of professional fees when no books are kept."""
    if profession == "著作人":      # 稿費: the first 180,000 a year is free (§4 I 23)
        receipts = max(0, receipts - ROYALTY_EXEMPT)
    return receipts - receipts * PROFESSIONS[profession] // 100


def rent_income(monthly: int, months: int = 12) -> int:
    return monthly * months * (100 - RENT_COST_PCT) // 100


def rent_income_managed(monthly: int, months: int = 12) -> int:
    """租賃條例 §17: let through a licensed manager for a year or more."""
    middle = max(0, min(monthly, 20_000) - 6_000)
    top = max(0, monthly - 20_000)
    return (middle * 47 // 100 + top * (100 - RENT_COST_PCT) // 100) * months


def rent_income_public(monthly: int, months: int = 12) -> int:
    """住宅法 §15: tenant draws a rent subsidy, 15,000 a month is free."""
    return max(0, monthly - 15_000) * months * (100 - RENT_COST_PCT) // 100


def rent_income_social(monthly: int, months: int = 12) -> int:
    """住宅法 §23: social housing, 15,000 a month free and 60 % costs on the rest."""
    return max(0, monthly - 15_000) * months * 40 // 100


def vat_status(monthly_sales: int, goods: bool) -> str:
    floor = VAT_GOODS if goods else VAT_SERVICES
    if monthly_sales < floor:
        return "免"
    return "1%" if monthly_sales < VAT_INVOICE else "5%"


def small_vat(monthly_sales: int, input_tax: int = 0, months: int = 3) -> int:
    """1 % assessed by the office, less a tenth of the tax on proven purchases (§25)."""
    return max(0, monthly_sales * months // 100 - input_tax * 10 // 100)


def general_vat(sales: int, input_tax: int) -> int:
    return sales * 5 // 100 - input_tax


def company_tax(profit: int) -> int:
    """所得稅法 §5 V: free to 120,000; never more than half of what exceeds it."""
    if profit <= COMPANY_FREE:
        return 0
    return min(profit * 20 // 100, (profit - COMPANY_FREE) // 2)


def company_undistributed(profit: int) -> int:
    """§66-9: 5 % on what is left in the company (legal reserve ignored)."""
    return (profit - company_tax(profit)) * 5 // 100
