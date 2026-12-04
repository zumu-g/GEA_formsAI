"""Declarative label table for Victorian contract-of-sale Particulars of Sale.

Each item lists one or more label patterns. Patterns for different layouts
(Gadens-style cell tables, LIV/REIV 2024 underlined form) sit side by side;
the locator collects every match across all patterns and refuses when the
count is not exactly one. Tokens are compared after ``anchors.normalise``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Label:
    tokens: tuple[str, ...]
    # "right": value goes on the label row, after the label.
    # "below": value goes under the last ``printed`` row, inside the ruled box.
    # "checkbox": the box (glyph or vector square) just below the label.
    direction: str = "right"
    # The region ends at the first of these words on the row (printed text).
    stop: frozenset[str] = frozenset()
    require_stop: bool = False
    # Label must be the first word on its row (not just preceded by a gap).
    first_on_row: bool = False
    # Reject the match when the next word is one of these (another label's text).
    forbid_next: frozenset[str] = frozenset()
    # Restrict to a section: the first row on the particulars pages that starts
    # with ``after`` tokens, and labels no more than ``within`` pt below it.
    after: tuple[str, ...] = ()
    within: float = 0.0
    # "below" only: rows containing these words are printed; the region starts under the last.
    printed: frozenset[str] = frozenset()
    # "below" only: when the region holds only this printed text, treat it as missing.
    placeholder: str = ""
    # "below" only: region starts at the label's left edge (full-width box)
    # instead of after the label (label-column / value-column table).
    full_width: bool = False
    # Start the region no further left than the page's value column (the x
    # where most boxed values start), so a value never sits in the label column.
    value_column: bool = False
    # White space required before the label when it is not first on its row.
    # Smaller for "of" on the Gadens purchaser row: a prefilled name may run up
    # to it, and an "of" inside a name makes the match ambiguous (refused).
    min_gap: float = 15.0


def _fs(*words: str) -> frozenset[str]:
    return frozenset(words)


ITEMS: dict[str, tuple[Label, ...]] = {
    "purchaser_name": (
        Label(("purchaser/s",), stop=_fs("of"), require_stop=True, value_column=True),
        Label(("name:", "*"), after=("purchaser",), within=25),
    ),
    "purchaser_address": (
        Label(("of",), after=("purchaser/s",), within=0, min_gap=3.0),
        Label(("address:", "*"), after=("purchaser",), within=40),
    ),
    "purchaser_email": (
        Label(("purchaser/s",), direction="below", printed=_fs("of"), value_column=True),
        Label(("email:",), stop=_fs("abn/acn:"), after=("purchaser",), within=60),
    ),
    "conveyancer": (
        Label(("purchaser's", "legal"), forbid_next=_fs("practitioner"), value_column=True),
        Label(("name:",), after=("purchaser's", "legal", "practitioner", "or", "conveyancer"), within=25),
    ),
    "price": (Label(("price", "$")),),
    "deposit": (Label(("deposit", "$"), stop=_fs("being", "by")),),
    "balance": (Label(("balance", "$"), stop=_fs("payable")),),
    "settlement": (
        Label(("settlement", "is", "due", "on"), stop=_fs("(or"), require_stop=True),
        Label(("is", "due", "on"), first_on_row=True, after=("settlement",), within=25),
    ),
    "loan_lender": (Label(("lender:",), stop=_fs("loan")),),
    "loan_amount": (
        Label(("loan", "amount:", "$"), stop=_fs("approval")),
        Label(("loan", "amount:", "no", "more", "than", "$"), stop=_fs("approval")),
    ),
    "loan_approval": (Label(("approval", "date:")),),
    # Fallback when the same-line date blank is too narrow for "N days from contract date".
    "loan_approval_below": (Label(("approval", "date:"), direction="below", full_width=True),),
    "building_checkbox": (Label(("building", "report"), direction="checkbox"),),
    "pest_checkbox": (Label(("pest", "report"), direction="checkbox"),),
    "special_conditions": (
        Label(
            ("special", "conditions"),
            direction="below",
            first_on_row=True,
            printed=_fs("are:"),
            placeholder="see special conditions below",
            full_width=True,
        ),
    ),
}
