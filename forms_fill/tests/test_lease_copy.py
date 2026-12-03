"""Every lease draft and approve-send emails a copy, with a terms cover page, to LEASE_COPY_TO."""

import base64

import fitz
import pytest

from forms_fill import lease_copy

FACTS = {
    "premises_address": "8 Kew Court, Berwick VIC 3806",
    "renter1_name": "Kylie Clarke",
    "renter2_name": "",
    "term_type": "fixed",
    "fixed_start_date": "2026-12-04",
    "fixed_end_date": "03/12/2027",
    "rent_amount": "530",
    "rent_period": "week",
    "first_rent_due_date": "04/12/2026",
    "bond_amount": "",
}


def _lease_pdf(path):
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), "LEASE BODY")
    doc.save(path)
    return path


def test_terms_lists_the_key_terms_and_blank_ones():
    rows = dict(lease_copy.terms(FACTS))
    assert rows["Premises"] == "8 Kew Court, Berwick VIC 3806"
    assert rows["Renters"] == "Kylie Clarke"
    assert rows["Term"] == "Fixed, 04/12/2026 to 03/12/2027"
    assert rows["Rent"] == "$530 per week"
    assert rows["Bond"] == "BLANK"


def test_cover_pdf_is_one_a4_terms_page():
    out = fitz.open(stream=lease_copy.cover_pdf(FACTS, "Draft"), filetype="pdf")
    assert out.page_count == 1
    first = out[0].get_text()
    assert "DRAFT" in first and "$530 per week" in first and "Kylie Clarke" in first
    assert round(out[0].rect.width) == 595  # A4


def test_send_copy_emails_pdf_to_configured_address(tmp_path, monkeypatch):
    sent = []

    class Ok:
        is_success = True
        status_code = 200

    monkeypatch.setenv("RESEND_API_KEY", "k")
    monkeypatch.setenv("LEASE_COPY_TO", "stuart@grantsea.com.au")
    monkeypatch.setattr(lease_copy, "_post", lambda url, **kw: sent.append(kw["json"]) or Ok())
    assert lease_copy.send_copy(FACTS, _lease_pdf(tmp_path / "l.pdf"), "Draft", "r1") is None
    msg = sent[0]
    assert msg["to"] == ["stuart@grantsea.com.au"]
    assert "8 Kew Court" in msg["subject"] and "Draft" in msg["subject"]
    terms, lease = (base64.b64decode(a["content"]) for a in msg["attachments"])
    assert msg["attachments"][0]["filename"].startswith("key-terms-")
    assert "$530 per week" in fitz.open(stream=terms, filetype="pdf")[0].get_text()
    assert lease == (tmp_path / "l.pdf").read_bytes()  # the lease goes out untouched


@pytest.mark.parametrize("env", [{}, {"LEASE_COPY_TO": "s@x"}])
def test_send_copy_never_raises_and_reports_why(tmp_path, monkeypatch, env):
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.delenv("LEASE_COPY_TO", raising=False)
    monkeypatch.delenv("LEASE_COPY_RESEND_KEY", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    warning = lease_copy.send_copy(FACTS, _lease_pdf(tmp_path / "l.pdf"), "Draft", "r1")
    assert warning.startswith("lease copy not emailed")


def test_send_copy_reports_refused_send(tmp_path, monkeypatch):
    class Bad:
        is_success = False
        status_code = 422

    monkeypatch.setenv("RESEND_API_KEY", "k")
    monkeypatch.setenv("LEASE_COPY_TO", "s@x")
    monkeypatch.setattr(lease_copy, "_post", lambda url, **kw: Bad())
    assert "422" in lease_copy.send_copy(FACTS, _lease_pdf(tmp_path / "l.pdf"), "Draft", "r1")


# ── wiring: /fill and approve-send both send the office copy ────────────────

from tests.test_lease_signing_e2e import rendered_lease  # noqa: E402,F401  (fixture)
from tests.test_ingoing_lease import (  # noqa: E402,F401  (fixtures)
    APPROVE, _env, agency_file, client, emails, engine,
)


@pytest.fixture()
def copies(monkeypatch):
    calls = []
    monkeypatch.setattr(lease_copy, "send_copy",
                        lambda facts, pdf, stage, rid: calls.append((stage, rid, pdf.suffix)) or "copy warning")
    return calls


def test_fill_of_a_lease_sends_draft_copy_and_reports_warning(copies, rendered_lease):
    assert copies == [("draft", rendered_lease, ".pdf")]


def test_approve_send_sends_signing_copy(copies, client, rendered_lease, emails, agency_file, engine):
    resp = client.post(f"/lease/{rendered_lease}/approve-send", json={"approver": "Stuart Grant"}, headers=APPROVE)
    assert resp.status_code == 200, resp.text
    assert copies[-1] == ("sent for signing", rendered_lease, ".pdf")
    assert resp.json()["warnings"] == ["copy warning"]
