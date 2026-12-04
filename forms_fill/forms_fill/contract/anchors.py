"""Locate Particulars of Sale value regions on a flat contract PDF (U2, KTD2-3).

The locator never guesses: each item resolves to exactly one region, or it
raises ``ContractLayoutError(item, reason)`` with reason "missing",
"ambiguous" or "no_text_layer". Labels come from ``liv_anchors.ITEMS``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

import pymupdf

from forms_fill.contract.liv_anchors import ITEMS, Label
from forms_fill.errors import ContractLayoutError

ROW_TOLERANCE = 3.0  # pt between word centres on one printed line
LABEL_GAP = 15.0  # pt of white space that separates a label column from text
MIN_WIDTH = 20.0  # pt; a narrower gap cannot hold a value
MIN_HEIGHT = 9.0
PAGE_MARGIN = 36.0
CHECKBOX_REACH = 25.0  # pt below the label where its box must start
BOX_GLYPHS = {"☐", "", "□", "❑"}
TICK_GLYPHS = {"x", "✓", "✔", "", "", "☒"}
# Date blanks such as "/", "___/___/2026", "20". shortcut: a pre-filled value
# that is itself only a year or "20" reads as blank; upgrade with a blank-template diff.
_TEMPLATE = re.compile(r"^[_/]*(20(\d\d)?)?$")


@dataclass
class Anchor:
    item: str
    page: int
    rect: pymupdf.Rect
    prefilled: str


@dataclass
class CheckboxAnchor:
    item: str
    page: int
    rect: pymupdf.Rect
    checked: bool


def normalise(text: str) -> str:
    text = text.replace("’", "'").replace("‘", "'").replace(" ", " ")
    return " ".join(text.lower().split())


def is_template_word(token: str) -> bool:
    return bool(_TEMPLATE.match(token))


@dataclass
class _Word:
    rect: pymupdf.Rect
    token: str


@dataclass
class _Page:
    number: int
    page: pymupdf.Page
    words: list[_Word]
    rows: list[list[_Word]]
    hrules: list[pymupdf.Rect]
    vrules: list[pymupdf.Rect]
    boxes: list[pymupdf.Rect]


def _rows(words: list[_Word]) -> list[list[_Word]]:
    rows: list[list[_Word]] = []
    for w in sorted(words, key=lambda w: (w.rect.y0 + w.rect.y1) / 2):
        yc = (w.rect.y0 + w.rect.y1) / 2
        if rows and abs(yc - (rows[-1][0].rect.y0 + rows[-1][0].rect.y1) / 2) < ROW_TOLERANCE:
            rows[-1].append(w)
        else:
            rows.append([w])
    return [sorted(r, key=lambda w: w.rect.x0) for r in rows]


def _merge(rects: list[pymupdf.Rect]) -> list[pymupdf.Rect]:
    out: list[pymupdf.Rect] = []
    for r in rects:
        for k, o in enumerate(out):
            if o.intersects(r):
                out[k] = o | r
                break
        else:
            out.append(pymupdf.Rect(r))
    return out


def _load(doc: pymupdf.Document, number: int) -> _Page:
    page = doc[number]
    words = [
        _Word(pymupdf.Rect(w[:4]), normalise(w[4]))
        for w in page.get_text("words")
        if normalise(w[4])
    ]
    hrules, vrules, squares = [], [], []
    for drawing in page.get_drawings():
        for it in drawing["items"]:
            if it[0] == "re":
                r = pymupdf.Rect(it[1])
            elif it[0] == "l":
                r = pymupdf.Rect(it[1], it[2]).normalize()
            else:
                continue
            if r.height < 3 and r.width > 30:
                hrules.append(r)
            elif r.width < 3 and r.height > 5:
                vrules.append(r)
            elif 6 <= r.width <= 20 and abs(r.width - r.height) < 3:
                squares.append(r)
    # Checkbox squares drawn as pairs of short vertical strokes (LIV form).
    for a in vrules:
        for b in vrules:
            dx = b.x0 - a.x0
            if 6 <= dx <= 20 and 6 <= a.height <= 20 and abs(a.y0 - b.y0) < 1 and abs(a.y1 - b.y1) < 1:
                squares.append(pymupdf.Rect(a.x0, a.y0, b.x1, a.y1))
    return _Page(number, page, words, _rows(words), hrules, vrules, _merge(squares))


def particulars_pages(doc: pymupdf.Document) -> list[int]:
    """Pages from the "Particulars of sale" heading to the "Special conditions" row.

    Falls back to every page when the heading is absent (trimmed fixtures).
    """
    start = next(
        (i for i in range(doc.page_count) if "particulars of sale" in normalise(doc[i].get_text())),
        None,
    )
    if start is None:
        return list(range(doc.page_count))
    for i in range(start, doc.page_count):
        rows = _rows([_Word(pymupdf.Rect(w[:4]), normalise(w[4])) for w in doc[i].get_text("words")])
        if any(" ".join(w.token for w in row[:2]) == "special conditions" for row in rows):
            return list(range(start, i + 1))
    return list(range(start, doc.page_count))


def _label_matches(pg: _Page, label: Label):
    n = len(label.tokens)
    for row in pg.rows:
        for i in range(len(row) - n + 1):
            if tuple(w.token for w in row[i : i + n]) != label.tokens:
                continue
            if i > 0 and (label.first_on_row or row[i].rect.x0 - row[i - 1].rect.x1 < label.min_gap):
                continue
            rest = row[i + n :]
            if rest and rest[0].token in label.forbid_next:
                continue
            yield row, row[i : i + n], rest


def _heading(pages: list[_Page], tokens: tuple[str, ...]):
    for pg in pages:
        for row in pg.rows:
            if tuple(w.token for w in row[: len(tokens)]) == tokens:
                return pg.number, row[0].rect
    return None


def _in_section(pg: _Page, label_rect, label: Label, heading) -> bool:
    if not label.after:
        return True
    if heading is None or heading[0] != pg.number:
        return False
    dy = label_rect.y0 - heading[1].y0
    if label.within == 0:
        return abs(dy) < ROW_TOLERANCE and label_rect.x0 > heading[1].x1
    return 1 < dy <= label.within


def _bounds(page: pymupdf.Page) -> pymupdf.Rect:
    """Page bounds in unrotated space, the space of get_text words and drawings."""
    return page.rect * page.derotation_matrix


def _value_column(pg: _Page) -> float | None:
    """Most common x where a row's text resumes after a label gap."""
    xs = []
    for row in pg.rows:
        for a, b in zip(row, row[1:]):
            if b.rect.x0 - a.rect.x1 >= LABEL_GAP:
                xs.append(round(b.rect.x0))
                break
    return max(set(xs), key=xs.count) if xs else None


def _align(pg: _Page, label: Label, rect: pymupdf.Rect) -> pymupdf.Rect:
    col = _value_column(pg) if label.value_column else None
    if col is not None and rect.x0 < col < rect.x1 - MIN_WIDTH:
        rect = pymupdf.Rect(col, rect.y0, rect.x1, rect.y1)
    return rect


def _right_limit(pg: _Page, x: float, y: float) -> float:
    walls = [v.x0 for v in pg.vrules if v.x0 > x + 10 and v.y0 <= y <= v.y1]
    return min(walls, default=_bounds(pg.page).width - PAGE_MARGIN + 2) - 2


def _prefilled(pg: _Page, rect: pymupdf.Rect) -> str:
    tokens = [
        w.token
        for w in pg.words
        if rect.contains((w.rect.tl + w.rect.br) / 2) and not is_template_word(w.token)
    ]
    return " ".join(tokens)


def _right_region(pg: _Page, item: str, label: Label, row, matched, rest):
    end = matched[-1].rect.x1
    y0 = min(w.rect.y0 for w in row)
    y1 = max(w.rect.y1 for w in row)
    stops = [w.rect.x0 for w in rest if w.token in label.stop]
    if label.require_stop and not stops:
        return None
    underline = [
        h for h in pg.hrules
        if y1 - 3 <= h.y0 <= y1 + 6 and h.x0 <= end + 15 and h.x1 > end + 10
    ]
    limit = min(h.x1 for h in underline) if underline else _right_limit(pg, end, (y0 + y1) / 2)
    x1 = min([limit] + [s - 2 for s in stops])
    rect = _align(pg, label, pymupdf.Rect(end + 2, y0, x1, y1) & _bounds(pg.page))
    if rect.width < MIN_WIDTH:
        return None
    return Anchor(item, pg.number, rect, _prefilled(pg, rect))


def _below_region(pg: _Page, item: str, label: Label, row, matched):
    x0 = matched[0].rect.x0 if label.full_width else matched[-1].rect.x1 + 2
    top = max(w.rect.y1 for w in row)
    bottoms = [h.y0 for h in pg.hrules if h.y0 > top and h.x0 <= x0 + 5 <= h.x1]
    if not bottoms:
        return None
    bottom = min(bottoms)
    for r in pg.rows:
        if top - 1 <= r[0].rect.y0 < bottom and any(w.token in label.printed for w in r):
            top = max(top, max(w.rect.y1 for w in r))
    rect = _align(pg, label, pymupdf.Rect(x0, top + 1, _right_limit(pg, x0, (top + bottom) / 2), bottom - 1))
    if rect.height < MIN_HEIGHT or rect.width < MIN_WIDTH:
        return None
    prefilled = _prefilled(pg, rect)
    if label.placeholder and prefilled == label.placeholder:
        return None
    return Anchor(item, pg.number, rect, prefilled)


def _checkbox_regions(pg: _Page, item: str, matched):
    lab = matched[0].rect
    glyphs = [w.rect for w in pg.words if w.token in BOX_GLYPHS]
    for box in _merge(glyphs + pg.boxes):
        if lab.y1 - 2 <= box.y0 <= lab.y1 + CHECKBOX_REACH and abs(box.x0 - lab.x0) < 20:
            hit = box + (-2, -2, 2, 2)
            checked = any(
                w.token in TICK_GLYPHS and hit.contains((w.rect.tl + w.rect.br) / 2)
                for w in pg.words
            )
            yield CheckboxAnchor(item, pg.number, box, checked)


def _candidates(pages: list[_Page], item: str):
    for label in ITEMS[item]:
        heading = _heading(pages, label.after) if label.after else None
        for pg in pages:
            for row, matched, rest in _label_matches(pg, label):
                if not _in_section(pg, matched[0].rect, label, heading):
                    continue
                if label.direction == "checkbox":
                    yield from _checkbox_regions(pg, item, matched)
                    continue
                if label.direction == "below":
                    found = _below_region(pg, item, label, row, matched)
                else:
                    found = _right_region(pg, item, label, row, matched, rest)
                if found is not None:
                    yield found


def locate(
    doc: pymupdf.Document,
    items: Iterable[str],
    pages: Iterable[int] | None = None,
) -> dict[str, Anchor | CheckboxAnchor]:
    items = list(items)
    unknown = [i for i in items if i not in ITEMS]
    if unknown:
        raise ValueError(f"unknown particulars items: {unknown}")
    loaded = [_load(doc, n) for n in (particulars_pages(doc) if pages is None else pages)]
    if not loaded or any(not pg.words for pg in loaded):
        raise ContractLayoutError(items[0] if items else "", "no_text_layer")
    out: dict[str, Anchor | CheckboxAnchor] = {}
    for item in items:
        found = list(_candidates(loaded, item))
        if not found:
            raise ContractLayoutError(item, "missing")
        if len(found) > 1:
            raise ContractLayoutError(item, "ambiguous")
        out[item] = found[0]
    return out


def general_condition_number(doc: pymupdf.Document, heading: str = "Loan") -> int | None:
    """Read N from a "<heading> (general condition N)" row; never assume it."""
    pattern = re.compile(rf"^{re.escape(normalise(heading))} \(general conditions? (\d+)")
    for n in particulars_pages(doc):
        for row in _load(doc, n).rows:
            m = pattern.match(" ".join(w.token for w in row))
            if m:
                return int(m.group(1))
    return None
