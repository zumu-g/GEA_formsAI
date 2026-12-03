"""Office copy of every lease: a one-page terms sheet and the lease, as two PDFs,
emailed to LEASE_COPY_TO when it is drafted and when it is sent for signing.

Never raises: a failed copy returns a warning string so the fill or send still succeeds.
Env: LEASE_COPY_TO, LEASE_COPY_RESEND_KEY (else RESEND_API_KEY), MAIL_FROM (same as signing.py).
"""

from __future__ import annotations

import base64
import html
import os
from datetime import datetime
from pathlib import Path

import fitz
import httpx

_post = httpx.post  # seam: tests capture emails instead of sending


def _val(value) -> str:
    return str(value or "").strip()


def _date(value) -> str:
    v = _val(value)
    try:
        return datetime.fromisoformat(v).strftime("%d/%m/%Y")
    except ValueError:
        return v  # already DD/MM/YYYY or blank


def _money(value) -> str:
    v = _val(value).lstrip("$")
    return f"${v}" if v else ""


def terms(facts: dict) -> list[tuple[str, str]]:
    """The key lease terms as (label, value); a missing value reads BLANK."""

    renters = ", ".join(n for n in (_val(facts.get(f"renter{i}_name")) for i in range(1, 5)) if n)
    if _val(facts.get("term_type")) == "periodic":
        term = f"Periodic from {_date(facts.get('periodic_start_date'))}"
    else:
        term = f"Fixed, {_date(facts.get('fixed_start_date'))} to {_date(facts.get('fixed_end_date'))}"
    period = _val(facts.get("rent_period")).removesuffix("ly")
    rent = _money(facts.get("rent_amount"))
    rows = [
        ("Premises", _val(facts.get("premises_address"))),
        ("Renters", renters),
        ("Term", term if any(c.isdigit() for c in term) else ""),
        ("Rent", f"{rent} per {period}" if rent and period else rent),
        ("Rent payment day", _val(facts.get("rent_payment_day"))),
        ("First rent due", _date(facts.get("first_rent_due_date"))),
        ("Bond", _money(facts.get("bond_amount"))),
        ("Bond due", _date(facts.get("bond_due_date"))),
        ("Agreement date", _date(facts.get("agreement_date"))),
    ]
    return [(k, v or "BLANK") for k, v in rows]


def cover_pdf(facts: dict, stage: str) -> bytes:
    """A one-page A4 terms sheet, kept apart from the lease so it can be dropped when forwarding."""

    rows = "".join(
        f"<tr><td style='padding:6px 12px 6px 0;color:#555'>{html.escape(k)}</td>"
        f"<td style='padding:6px 0'><b>{html.escape(v)}</b></td></tr>"
        for k, v in terms(facts)
    )
    page_html = (
        f"<p style='font-size:9pt;color:#555'>OFFICE COPY · {html.escape(stage).upper()}</p>"
        "<h1 style='font-size:18pt'>Residential rental agreement: key terms</h1>"
        f"<table style='font-size:11pt'>{rows}</table>"
        "<p style='font-size:9pt;color:#555'>Check every BLANK before the lease is sent to the renter.</p>"
    )
    out = fitz.open()
    page = out.new_page(width=595, height=842)  # A4 portrait
    page.insert_htmlbox(fitz.Rect(56, 56, 539, 786), page_html)
    return out.tobytes()


def send_copy(facts: dict, lease_pdf: Path, stage: str, request_id: str) -> str | None:
    """Email the terms sheet and the lease to LEASE_COPY_TO. None when sent, else a warning."""

    # own key var so a host can send office copies without enabling renter signing emails
    to = os.environ.get("LEASE_COPY_TO", "")
    key = os.environ.get("LEASE_COPY_RESEND_KEY") or os.environ.get("RESEND_API_KEY", "")
    if not to or not key:
        return "lease copy not emailed: set LEASE_COPY_TO and RESEND_API_KEY"
    address = _val(facts.get("premises_address")) or "address blank"
    try:
        resp = _post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "from": os.environ.get("MAIL_FROM", "forms@grantsea.com.au"),
                "to": [to],
                "subject": f"Lease {stage}: {address}",
                "html": f"<p>Office copy of the lease ({html.escape(stage)}), formsAI request {request_id}. "
                        "Key terms are in their own PDF; forward only the lease.</p>",
                "attachments": [
                    {"filename": f"key-terms-{request_id}.pdf",
                     "content": base64.b64encode(cover_pdf(facts, stage)).decode()},
                    {"filename": f"lease-{request_id}.pdf",
                     "content": base64.b64encode(lease_pdf.read_bytes()).decode()},
                ],
            },
            timeout=20.0,
        )
    except Exception as exc:  # a copy must never break the fill or the send
        return f"lease copy not emailed: {type(exc).__name__}"
    return None if resp.is_success else f"lease copy not emailed: Resend refused ({resp.status_code})"
