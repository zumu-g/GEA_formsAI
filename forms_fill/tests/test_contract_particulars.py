from decimal import Decimal

import pytest

from forms_fill.contract.particulars import (
    CONTRACT_CONFIRM_ITEMS,
    Finance,
    format_money,
    parse_particulars,
)
from forms_fill.errors import MissingParticularsError


def good(**over):
    d = {
        "purchaser_name": "Jane Citizen",
        "purchaser_address": "1 Smith St, Berwick VIC 3806",
        "purchaser_email": "jane@example.com",
        "conveyancer": "Acme Conveyancing",
        "price": "$430,000",
        "deposit": "10%",
        "settlement_days": 60,
        "finance": "none",
        "building_pest": "none",
        "special_conditions": "none",
    }
    d.update(over)
    return d


def missing(data):
    with pytest.raises(MissingParticularsError) as e:
        parse_particulars(data)
    return e.value.items


def test_happy_path_percent_deposit():
    p = parse_particulars(good())
    assert p.deposit == Decimal("43000.00")
    assert p.deposit_percent == Decimal("10")
    assert p.balance == Decimal("387000.00")
    assert p.settlement == "60 days from contract date"
    assert p.finance is None and p.building_pest is None and p.special_conditions is None
    assert format_money(p.balance) == "387,000.00"


@pytest.mark.parametrize("item", CONTRACT_CONFIRM_ITEMS)
def test_each_missing_item_named(item):
    d = good()
    d.pop("settlement_days" if item == "settlement" else item)
    assert missing(d) == [item]


def test_all_missing_in_order():
    assert missing({}) == list(CONTRACT_CONFIRM_ITEMS)


@pytest.mark.parametrize("raw", ["$430k", "430000", "430,000.00", "$430,000"])
def test_money_forms(raw):
    assert parse_particulars(good(price=raw)).price == Decimal("430000")


def test_amount_deposit():
    p = parse_particulars(good(deposit="$43,000"))
    assert p.deposit == Decimal("43000.00") and p.deposit_percent is None


@pytest.mark.parametrize("dep", ["0", "430000", "500000", "abc"])
def test_bad_deposit(dep):
    assert missing(good(deposit=dep)) == ["deposit"]


def test_bad_price():
    assert "price" in missing(good(price="0"))


def test_finance_without_days_missing():
    assert missing(good(finance={"lender": "CBA"})) == ["finance"]


def test_finance_defaults():
    p = parse_particulars(good(finance={"approval_days": 21}))
    assert p.finance == Finance(21, "To be advised", "To be advised")


def test_finance_false_is_none():
    assert parse_particulars(good(finance=False)).finance is None


def test_invalid_email():
    assert missing(good(purchaser_email="nope")) == ["purchaser_email"]


def test_building_pest_days_and_none():
    assert parse_particulars(good(building_pest=14)).building_pest == 14
    assert parse_particulars(good(building_pest=None)).building_pest is None


def test_special_conditions_text():
    assert parse_particulars(good(special_conditions="Subject to sale")).special_conditions == "Subject to sale"


@pytest.mark.parametrize("raw", ["TBA", "tba", "to be advised"])
def test_conveyancer_tba(raw):
    assert parse_particulars(good(conveyancer=raw)).conveyancer == "To be advised"


def test_settlement_date_and_missing():
    assert parse_particulars(good(settlement_days=None, settlement_date="2027-03-04")).settlement == "2027-03-04"
    assert missing(good(settlement_days="x")) == ["settlement"]
    assert missing(good(settlement_days=None, settlement_date="04/03/2027")) == ["settlement"]
