"""U2: locate Particulars of Sale value regions on flat contract PDFs."""

from pathlib import Path

import pymupdf
import pytest

from forms_fill.contract.anchors import (
    Anchor,
    CheckboxAnchor,
    general_condition_number,
    locate,
    normalise,
)
from forms_fill.errors import ContractLayoutError

FIX = Path(__file__).parent / "fixtures" / "contracts"
BELLAGIO = FIX / "gadens_bellagio_particulars.pdf"
GEA_MASTER = FIX / "gea_cos_master_particulars.pdf"

TEXT_ITEMS = [
    "purchaser_name", "purchaser_address", "purchaser_email", "conveyancer",
    "price", "deposit", "balance", "settlement",
    "loan_lender", "loan_amount", "loan_approval",
]
BOXES = ["building_checkbox", "pest_checkbox"]


def _words_centred_in(page, rect):
    out = []
    for w in page.get_text("words"):
        r = pymupdf.Rect(w[:4])
        if rect.contains((r.tl + r.br) / 2):
            out.append(w[4])
    return normalise(" ".join(out))


def _assert_sane(doc, found):
    for item, a in found.items():
        page = doc[a.page]
        assert page.rect.contains(a.rect), item
        assert a.rect.width > 0 and a.rect.height > 0, item
        if isinstance(a, Anchor):
            # Every word sitting in the region is reported as pre-filled.
            assert a.prefilled == _template_free(_words_centred_in(page, a.rect)), item


def _template_free(text):
    from forms_fill.contract.anchors import is_template_word

    return " ".join(t for t in text.split() if not is_template_word(t))


def test_bellagio_all_items_found_and_blank():
    doc = pymupdf.open(BELLAGIO)
    found = locate(doc, TEXT_ITEMS + BOXES)
    _assert_sane(doc, found)
    for item in TEXT_ITEMS:
        assert found[item].prefilled == "", item
        # No printed word (other than date blanks) intrudes on the region.
        page = doc[found[item].page]
        inner = found[item].rect + (0.5, 0.5, -0.5, -0.5)
        for w in page.get_text("words"):
            if pymupdf.Rect(w[:4]).intersects(inner):
                assert is_template(w[4]), (item, w[4])
    assert {found[i].page for i in ["purchaser_name", "price"]} == {0}
    assert {found[i].page for i in ["settlement", "loan_lender", "pest_checkbox"]} == {1}
    assert isinstance(found["building_checkbox"], CheckboxAnchor)
    assert found["building_checkbox"].checked is False
    assert found["pest_checkbox"].checked is False


def is_template(word):
    from forms_fill.contract.anchors import is_template_word

    return is_template_word(normalise(word))


def test_bellagio_regions_sit_where_values_go():
    found = locate(pymupdf.open(BELLAGIO), TEXT_ITEMS)
    name, addr = found["purchaser_name"].rect, found["purchaser_address"].rect
    assert name.x1 <= 287 and addr.x0 >= 296  # split by the printed "of"
    assert found["purchaser_email"].rect.y0 >= 330  # below the second "of" row
    assert found["purchaser_email"].rect.y1 <= 353  # inside the Purchaser box
    assert found["deposit"].rect.x0 >= 249 and found["deposit"].rect.x1 <= 342
    assert found["loan_lender"].rect.x1 <= 258  # stops before "Loan amount:"


def test_bellagio_special_conditions_only_see_below_is_missing():
    with pytest.raises(ContractLayoutError) as e:
        locate(pymupdf.open(BELLAGIO), ["special_conditions"])
    assert e.value.item == "special_conditions" and e.value.reason == "missing"


def test_gea_master_items_found():
    doc = pymupdf.open(GEA_MASTER)
    found = locate(doc, TEXT_ITEMS + BOXES)
    _assert_sane(doc, found)
    assert found["purchaser_name"].page == 0
    assert found["purchaser_name"].rect.y0 >= 500  # first Purchaser block, not the agent's
    assert found["purchaser_name"].rect.y1 <= 515
    assert found["conveyancer"].page == 1
    assert found["price"].rect.x1 <= 219  # the printed underline ends at 219
    assert found["deposit"].rect.x1 <= 221  # stops before "by"
    assert found["building_checkbox"].checked is True  # X stamped in the master
    assert found["pest_checkbox"].checked is True


def test_general_condition_number_is_read_not_assumed():
    assert general_condition_number(pymupdf.open(BELLAGIO), "Loan") == 20
    assert general_condition_number(pymupdf.open(GEA_MASTER), "Loan") == 20
    assert general_condition_number(pymupdf.open(GEA_MASTER), "Nonexistent") is None


def _synthetic(lines):
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    # Base-14 Helvetica cannot encode U+2019; the built-in CJK font can.
    page.insert_font(fontname="F0", fontbuffer=pymupdf.Font("cjk").buffer)
    for x, y, text in lines:
        page.insert_text((x, y), text, fontsize=10, fontname="F0")
    return pymupdf.open("pdf", doc.tobytes())


def test_price_label_twice_is_ambiguous():
    doc = _synthetic([(40, 100, "Price $"), (40, 200, "Price $")])
    with pytest.raises(ContractLayoutError) as e:
        locate(doc, ["price"])
    assert e.value.reason == "ambiguous"


def test_label_absent_is_missing():
    with pytest.raises(ContractLayoutError) as e:
        locate(_synthetic([(40, 100, "Nothing here")]), ["price"])
    assert e.value.reason == "missing"


def test_page_without_text_is_no_text_layer():
    doc = pymupdf.open()
    doc.new_page()
    doc = pymupdf.open("pdf", doc.tobytes())
    with pytest.raises(ContractLayoutError) as e:
        locate(doc, ["price"])
    assert e.value.reason == "no_text_layer"


def test_straight_and_curly_apostrophes_both_match():
    for apostrophe in ("'", "’"):
        doc = _synthetic([(40, 100, f"Purchaser{apostrophe}s legal")])
        assert locate(doc, ["conveyancer"])["conveyancer"].page == 0
    assert normalise("Purchaser’s  LEGAL") == "purchaser's legal"


def test_stamped_purchaser_is_reported_prefilled():
    doc = pymupdf.open(BELLAGIO)
    rect = locate(doc, ["purchaser_name"])["purchaser_name"].rect
    doc[0].insert_text((rect.x0 + 2, rect.y1 - 2), "MATTHEW BOTROS", fontsize=9)
    doc = pymupdf.open("pdf", doc.tobytes())
    assert locate(doc, ["purchaser_name"])["purchaser_name"].prefilled == "matthew botros"


def test_unknown_item_is_rejected():
    with pytest.raises(ValueError):
        locate(pymupdf.open(BELLAGIO), ["vendor_shoe_size"])


def test_bellagio_loan_approval_below_fallback():
    doc = pymupdf.open(BELLAGIO)
    found = locate(doc, ["loan_approval", "loan_approval_below"])
    line, below = found["loan_approval"].rect, found["loan_approval_below"].rect
    assert found["loan_approval_below"].prefilled == ""
    assert below.y0 >= line.y1 and below.height >= 9
    assert below.width > 85
    assert _words_centred_in(doc[below_page(found)], below) == ""


def below_page(found):
    return found["loan_approval_below"].page
