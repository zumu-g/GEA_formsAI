"""U3: write particulars into located regions and verify by re-extraction."""

from dataclasses import replace
from pathlib import Path

import pymupdf
import pytest

from forms_fill.contract.anchors import locate, normalise
from forms_fill.contract.fill import fill_contract
from forms_fill.contract.particulars import parse_particulars
from forms_fill.errors import ContractLayoutError

FIX = Path(__file__).parent / "fixtures" / "contracts"
BELLAGIO = (FIX / "gadens_bellagio_particulars.pdf").read_bytes()
GEA_MASTER = (FIX / "gea_cos_master_particulars.pdf").read_bytes()

BOTROS = parse_particulars({
    "purchaser_name": "Matthew Botros and/or nominee",
    "purchaser_address": "9 Heathdale Road, Narre Warren North VIC 3804",
    "purchaser_email": "Matthew-botros@hotmail.com",
    "conveyancer": "To be advised",
    "price": "430000", "deposit": "10%", "settlement_days": 90,
    "finance": {"approval_days": 21},
    "building_pest": None, "special_conditions": None,
})


NO_FINANCE = replace(BOTROS, finance=None)


def _stamp(pdf: bytes, item: str, text: str) -> bytes:
    doc = pymupdf.open(stream=pdf)
    a = locate(doc, [item])[item]
    doc[a.page].insert_text((a.rect.x0 + 1, a.rect.y1 - 2.5), text, fontsize=6, fontname="helv")  # must fit the region, as a real prefill would
    return doc.tobytes()


def _boxes(pdf: bytes):
    found = locate(pymupdf.open(stream=pdf), ["building_checkbox", "pest_checkbox"])
    return [a.checked for a in found.values()]


def test_ae1_bellagio_botros():
    out = fill_contract(BELLAGIO, BOTROS)
    doc = pymupdf.open(stream=out.pdf)
    got = {line.item: line for line in out.report}
    assert {l.action for l in out.report} == {"written"}
    expect = {
        "purchaser_name": "matthew botros and/or nominee",
        "purchaser_email": "email: matthew-botros@hotmail.com",
        "conveyancer": "to be advised",
        "price": "430,000.00", "deposit": "43,000.00", "balance": "387,000.00",
        "settlement": "90 days from contract date",
        "loan_lender": "to be advised", "loan_amount": "to be advised",
        "loan_approval": "21 days from contract date",
    }
    anchors = locate(doc, [i for i in expect if i != "loan_approval"] + ["loan_approval_below"])
    anchors["loan_approval"] = anchors.pop("loan_approval_below")  # same-line blank too narrow
    for item, value in expect.items():
        assert value in normalise(doc[got[item].page].get_text("text", clip=anchors[item].rect)), item
    assert _boxes(out.pdf) == [False, False]


def test_ae1_without_finance_fills_and_leaves_loan_blank():
    out = fill_contract(BELLAGIO, NO_FINANCE)
    doc = pymupdf.open(stream=out.pdf)
    expect = {
        "purchaser_name": "matthew botros and/or nominee",
        "purchaser_address": "9 heathdale road, narre warren north vic 3804",
        "purchaser_email": "email: matthew-botros@hotmail.com",
        "conveyancer": "to be advised",
        "price": "430,000.00", "deposit": "43,000.00", "balance": "387,000.00",
        "settlement": "90 days from contract date",
    }
    assert [l.item for l in out.report] == list(expect)
    anchors = locate(doc, list(expect) + ["loan_lender", "loan_amount", "loan_approval"])
    for item, value in expect.items():
        assert value in normalise(doc[anchors[item].page].get_text("text", clip=anchors[item].rect)), item
    for item in ("loan_lender", "loan_amount", "loan_approval"):
        assert anchors[item].prefilled == "", item
    assert _boxes(out.pdf) == [False, False]


def test_ae4_already_present_is_not_rewritten():
    pdf = _stamp(BELLAGIO, "purchaser_name", "MATTHEW BOTROS and/or NOMINEE")
    out = fill_contract(pdf, NO_FINANCE)
    line = next(l for l in out.report if l.item == "purchaser_name")
    assert line.action == "already_present"


def test_ae4_conflicting_prefill_refuses():
    pdf = _stamp(BELLAGIO, "purchaser_name", "JOHN SMITH")
    with pytest.raises(ContractLayoutError) as e:
        fill_contract(pdf, NO_FINANCE)
    assert (e.value.item, e.value.reason) == ("purchaser_name", "prefilled_conflict")


def test_overflow_refuses():
    with pytest.raises(ContractLayoutError) as e:
        fill_contract(BELLAGIO, replace(NO_FINANCE, purchaser_address="x" * 300))
    assert (e.value.item, e.value.reason) == ("purchaser_address", "overflow")


def test_building_pest_ticks_both_boxes():
    out = fill_contract(BELLAGIO, replace(NO_FINANCE, building_pest=7))
    assert _boxes(out.pdf) == [True, True]


def test_special_conditions_needs_manual():
    with pytest.raises(ContractLayoutError) as e:
        fill_contract(BELLAGIO, replace(NO_FINANCE, special_conditions="Subject to sale"))
    assert (e.value.item, e.value.reason) == ("special_conditions", "needs_manual")


def test_gea_master_placeholder_conflicts():
    with pytest.raises(ContractLayoutError) as e:
        fill_contract(GEA_MASTER, BOTROS)
    assert (e.value.item, e.value.reason) == ("price", "prefilled_conflict")


def test_rotated_page_still_verifies():
    doc = pymupdf.open(stream=BELLAGIO)
    for page in doc:
        page.set_rotation(90)
    out = fill_contract(doc.tobytes(), NO_FINANCE)
    assert len(out.report) == 8


def _value_column(page) -> float:
    """x of the "of" that opens the conveyancer box's value column (Gadens)."""
    words = page.get_text("words")
    legal = next(w for w in words if w[4] == "legal")
    return min(w[0] for w in words if w[4] == "of" and 0 < w[1] - legal[1] < 15)


def _written_x0(page, text: str) -> float:
    hits = page.search_for(text)
    assert hits, text
    return hits[0].x0


def test_conveyancer_and_email_start_in_value_column():
    out = fill_contract(BELLAGIO, NO_FINANCE)
    page = pymupdf.open(stream=out.pdf)[0]
    col = _value_column(page)
    assert _written_x0(page, "Matthew Botros") >= col - 1
    assert _written_x0(page, "To be advised") >= col - 1
    assert _written_x0(page, "Email: Matthew") >= col - 1
