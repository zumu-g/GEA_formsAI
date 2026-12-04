"""Normalise contract-of-sale particulars. Pure: no PDF, no HTTP."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from ..errors import MissingParticularsError

CONTRACT_CONFIRM_ITEMS: tuple[str, ...] = (
    "purchaser_name", "purchaser_address", "purchaser_email", "conveyancer",
    "price", "deposit", "settlement", "finance", "building_pest", "special_conditions",
)
TBA = "To be advised"
_CENTS = Decimal("0.01")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_NONE = {"none", "no", "false", "n/a"}


@dataclass(frozen=True)
class Finance:
    approval_days: int
    lender: str = TBA
    loan_amount: str = TBA


@dataclass(frozen=True)
class Particulars:
    purchaser_name: str
    purchaser_address: str
    purchaser_email: str
    conveyancer: str
    price: Decimal
    deposit: Decimal
    deposit_percent: Decimal | None
    balance: Decimal
    settlement: str
    finance: Finance | None
    building_pest: int | None
    special_conditions: str | None


def format_money(value: Decimal) -> str:
    return f"{value.quantize(_CENTS):,.2f}"


def _money(raw) -> Decimal | None:
    s = str(raw).strip().lower().replace("$", "").replace(",", "")
    mult = 1
    if s.endswith("k"):
        s, mult = s[:-1], 1000
    try:
        v = Decimal(s) * mult
    except InvalidOperation:
        return None
    return v if v.is_finite() else None


def _text(raw) -> str | None:
    s = str(raw or "").strip()
    return s or None


def _days(raw) -> int | None:
    try:
        n = int(str(raw).strip())
    except ValueError:
        return None
    return n if n > 0 else None


def _is_none(raw) -> bool:
    return raw is None or raw is False or str(raw).strip().lower() in _NONE


def _deposit(raw, price: Decimal) -> tuple[Decimal, Decimal | None] | None:
    s = str(raw).strip()
    if s.endswith("%"):
        pct = _money(s[:-1])
        if pct is None:
            return None
        amount, percent = (price * pct / 100).quantize(_CENTS), pct
    else:
        amount, percent = _money(s), None
        if amount is None:
            return None
        amount = amount.quantize(_CENTS)
    return (amount, percent) if 0 < amount < price else None


def _settlement(data: dict) -> str | None:
    if data.get("settlement_days") is not None:
        n = _days(data["settlement_days"])
        return f"{n} days from contract date" if n else None
    raw = _text(data.get("settlement_date"))
    if raw:
        try:
            return date.fromisoformat(raw).isoformat()
        except ValueError:
            return None
    return None


def _finance(raw) -> Finance | None:
    if not isinstance(raw, dict):
        return None
    days = _days(raw.get("approval_days"))
    if days is None:
        raise ValueError
    return Finance(days, _text(raw.get("lender")) or TBA, _text(raw.get("loan_amount")) or TBA)


def parse_particulars(data: dict) -> Particulars:
    bad: set[str] = set()
    vals: dict = {}

    for k in ("purchaser_name", "purchaser_address"):
        vals[k] = _text(data.get(k))
        if not vals[k]:
            bad.add(k)
    email = _text(data.get("purchaser_email"))
    vals["purchaser_email"] = email
    if not email or not _EMAIL.match(email):
        bad.add("purchaser_email")
    conv = _text(data.get("conveyancer"))
    if not conv:
        bad.add("conveyancer")
    vals["conveyancer"] = TBA if conv and conv.lower() in {"tba", "to be advised"} else conv

    price = _money(data["price"]) if _text(data.get("price")) else None
    if price is None or price <= 0:
        bad.add("price")
    dep = _deposit(data["deposit"], price) if price and _text(data.get("deposit")) else None
    # A bad price already blocks the deposit check; report only the price then.
    if dep is None and (price and price > 0 or not _text(data.get("deposit"))):
        bad.add("deposit")

    vals["settlement"] = _settlement(data)
    if not vals["settlement"]:
        bad.add("settlement")

    # Absent key = missing: the agent must decide, even if the answer is "none".
    if "finance" not in data:
        bad.add("finance")
    elif _is_none(data["finance"]):
        vals["finance"] = None
    else:
        try:
            vals["finance"] = _finance(data["finance"])
        except ValueError:
            bad.add("finance")
        else:
            if vals["finance"] is None:
                bad.add("finance")

    if "building_pest" not in data:
        bad.add("building_pest")
    elif _is_none(data["building_pest"]):
        vals["building_pest"] = None
    else:
        vals["building_pest"] = _days(data["building_pest"])
        if vals["building_pest"] is None:
            bad.add("building_pest")

    if "special_conditions" not in data:
        bad.add("special_conditions")
    elif _is_none(data["special_conditions"]):
        vals["special_conditions"] = None
    else:
        vals["special_conditions"] = _text(data["special_conditions"])
        if vals["special_conditions"] is None:
            bad.add("special_conditions")

    if bad:
        raise MissingParticularsError([i for i in CONTRACT_CONFIRM_ITEMS if i in bad])
    deposit, percent = dep
    return Particulars(
        price=price, deposit=deposit, deposit_percent=percent,
        balance=(price - deposit).quantize(_CENTS), **vals,
    )
