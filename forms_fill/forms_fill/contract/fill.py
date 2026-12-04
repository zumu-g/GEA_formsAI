"""Write contract particulars into located regions, then verify (U3, R4-R7).

Refuses rather than guesses: any region that cannot hold its value, already
holds a different value, or does not read back raises a typed error.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import pymupdf

from forms_fill.contract.anchors import CheckboxAnchor, is_template_word, locate, normalise
from forms_fill.contract.particulars import Particulars, format_money
from forms_fill.errors import ContractLayoutError, VerifyError

FONT_SIZES = (9, 8, 7)
MONEY = {"price", "deposit", "balance"}
BOXES = ("building_checkbox", "pest_checkbox")


@dataclass(frozen=True)
class FillLine:
    item: str
    page: int
    value: str
    action: str  # "written" | "already_present"


@dataclass(frozen=True)
class FillOutcome:
    pdf: bytes
    report: list[FillLine]


def _values(p: Particulars) -> dict[str, str]:
    v = {
        "purchaser_name": p.purchaser_name,
        "purchaser_address": p.purchaser_address,
        "purchaser_email": f"Email: {p.purchaser_email}",
        "conveyancer": p.conveyancer,
        "price": format_money(p.price),
        "deposit": format_money(p.deposit),
        "balance": format_money(p.balance),
        "settlement": p.settlement,
    }
    if p.finance is not None:
        v["loan_lender"] = p.finance.lender
        v["loan_amount"] = p.finance.loan_amount
        v["loan_approval"] = f"{p.finance.approval_days} days from contract date"
    return v


def _key(item: str, text: str) -> str:
    """Comparable form: digits only for money, else normalised without a leading 'email:'."""
    if item in MONEY:
        return re.sub(r"\D", "", text)
    return normalise(text).removeprefix("email: ").removeprefix("email:")


def _usable(page: pymupdf.Page, rect: pymupdf.Rect) -> pymupdf.Rect:
    """Widest blank stretch of the region between printed date blanks ("/ /2026")."""
    cuts = sorted((
        pymupdf.Rect(w[:4]) for w in page.get_text("words")
        if rect.contains((pymupdf.Rect(w[:4]).tl + pymupdf.Rect(w[:4]).br) / 2)
        and is_template_word(normalise(w[4]))
    ), key=lambda r: r.x0)
    edges = [rect.x0] + [x for c in cuts for x in (c.x0 - 2, c.x1 + 2)] + [rect.x1]
    x0, x1 = max(zip(edges[::2], edges[1::2]), key=lambda e: e[1] - e[0])
    return pymupdf.Rect(x0, rect.y0, x1, rect.y1)


def _words_outside(doc: pymupdf.Document, rects: dict[int, list[pymupdf.Rect]]) -> int:
    n = 0
    for i, page in enumerate(doc):
        for w in page.get_text("words"):
            c = (pymupdf.Rect(w[:4]).tl + pymupdf.Rect(w[:4]).br) / 2
            n += not any(r.contains(c) for r in rects.get(i, []))
    return n


def _fits(rect: pymupdf.Rect, text: str) -> bool:
    return pymupdf.get_text_length(text, fontname="helv", fontsize=FONT_SIZES[-1]) <= rect.width


def _write(page: pymupdf.Page, item: str, rect: pymupdf.Rect, text: str) -> None:
    # Locator rects and insert_text share unrotated page space, and the value
    # must run the same way as the printed label, so no rotation is applied.
    # Regions are one printed line tall, too short for insert_textbox's line
    # height, so write one baseline line and fit by width.
    for size in FONT_SIZES:
        if pymupdf.get_text_length(text, fontname="helv", fontsize=size) <= rect.width:
            base = pymupdf.Point(rect.x0 + 1, rect.y1 - 2.5)
            page.insert_text(base, text, fontsize=size, fontname="helv")
            return
    raise ContractLayoutError(item, "overflow")


def _tick(page: pymupdf.Page, rect: pymupdf.Rect) -> None:
    size = rect.height * 0.8
    width = pymupdf.get_text_length("X", fontname="hebo", fontsize=size)
    centre = pymupdf.Point((rect.x0 + rect.x1 - width) / 2, (rect.y0 + rect.y1) / 2 + size * 0.35)
    page.insert_text(centre, "X", fontsize=size, fontname="hebo")


def fill_contract(pdf_bytes: bytes, p: Particulars) -> FillOutcome:
    values = _values(p)
    needed = list(values)
    if p.building_pest is not None:
        needed += BOXES
    if p.special_conditions:
        needed.append("special_conditions")

    doc = pymupdf.open(stream=pdf_bytes)
    try:
        anchors = locate(doc, needed)
    except ContractLayoutError as e:
        if e.item in BOXES:
            raise ContractLayoutError("building_pest", "needs_manual") from e
        if e.item == "special_conditions":
            raise ContractLayoutError("special_conditions", "needs_manual") from e
        raise
    if "special_conditions" in anchors:
        # shortcut: no fixture has a special-conditions region yet; write it when one does.
        raise ContractLayoutError("special_conditions", "needs_manual")

    a = anchors.get("loan_approval")
    if a is not None and not a.prefilled and not _fits(_usable(doc[a.page], a.rect), values["loan_approval"]):
        anchors["loan_approval"] = locate(doc, ["loan_approval_below"])["loan_approval_below"]

    targets: dict[int, list[pymupdf.Rect]] = {}
    for a in anchors.values():
        targets.setdefault(a.page, []).append(a.rect)
    before = _words_outside(doc, targets)

    report: list[FillLine] = []
    for item, value in values.items():
        a = anchors[item]
        page = doc[a.page]
        if a.prefilled:
            if _key(item, a.prefilled) != _key(item, value):
                raise ContractLayoutError(item, "prefilled_conflict")
            report.append(FillLine(item, a.page, value, "already_present"))
            continue
        _write(page, item, _usable(page, a.rect), value)
        report.append(FillLine(item, a.page, value, "written"))
    for item in BOXES if p.building_pest is not None else ():
        a = anchors[item]
        if not a.checked:
            _tick(doc[a.page], a.rect)

    out = doc.tobytes(garbage=3, deflate=True)
    _verify(out, report, anchors, p, before, targets)
    return FillOutcome(out, report)


def _verify(pdf, report, anchors, p, before, targets) -> None:
    doc = pymupdf.open(stream=pdf)
    for line in report:
        # Not get_text(clip=...): the clip is cut to the rotated page rect.
        rect = anchors[line.item].rect
        got = " ".join(w[4] for w in doc[line.page].get_text("words")
                       if rect.contains((pymupdf.Rect(w[:4]).tl + pymupdf.Rect(w[:4]).br) / 2))
        if _key(line.item, line.value) not in _key(line.item, got):
            raise VerifyError(line.item)
    if p.building_pest is not None:
        for item, a in locate(doc, BOXES).items():
            if not (isinstance(a, CheckboxAnchor) and a.checked):
                raise VerifyError(item)
    if _words_outside(doc, targets) != before:
        raise VerifyError("printed_text")
