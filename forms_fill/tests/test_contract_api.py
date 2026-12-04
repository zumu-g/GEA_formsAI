"""U5: POST /contracts/particulars."""

import base64
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from forms_fill.api import app
from forms_fill.contract import deliver

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PDF = (Path(__file__).parent / "fixtures" / "contracts" / "gadens_bellagio_particulars.pdf").read_bytes()
PART = {
    "purchaser_name": "Matthew Botros and/or nominee",
    "purchaser_address": "9 Heathdale Road, Narre Warren North VIC 3804",
    "purchaser_email": "Matthew-botros@hotmail.com",
    "conveyancer": "To be advised",
    "price": "430000", "deposit": "10%", "settlement_days": 90,
    "finance": {"approval_days": 21},
    "building_pest": None, "special_conditions": None,
}
ITEMS = ["purchaser_name", "purchaser_address", "purchaser_email", "conveyancer", "price",
         "deposit", "settlement", "finance", "building_pest", "special_conditions"]


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("FORMS_API_TOKEN", TOKEN)
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://testserver")
    monkeypatch.setenv("RESEND_API_KEY", "k")
    monkeypatch.setattr("forms_fill.api.OUTPUT_ROOT", tmp_path / "out")


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.is_success = 200 <= status < 300

    def json(self):
        return self._body


@pytest.fixture()
def resend(monkeypatch):
    calls = []
    reply = {"r": Resp(200, {"id": "x"})}

    def post(url, **kw):
        calls.append(kw)
        return reply["r"]

    monkeypatch.setattr(deliver, "_post", post)
    return calls, reply


def _body(**over):
    b = {"source_pdf_b64": base64.b64encode(PDF).decode(), "particulars": dict(PART), "confirmed": ITEMS}
    b.update(over)
    return b


def _post(client, body, headers=AUTH):
    return client.post("/contracts/particulars", json=body, headers=headers)


def test_happy_path(client, resend):
    r = _post(client, _body())
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["ok"] and "sent" not in j and j["report"]
    url = j["files"]["pdf"]
    got = client.get(url.replace("http://testserver", ""), headers=AUTH)
    assert got.status_code == 200
    text = "".join(p.get_text() for p in pymupdf.open(stream=got.content))
    assert "430,000.00" in text
    assert not resend[0]


def test_missing_particular_422_nothing_stored(client, tmp_path):
    (tmp_path / "out").mkdir()
    p = dict(PART)
    del p["purchaser_address"]
    r = _post(client, _body(particulars=p))
    assert r.status_code == 422
    assert r.json()["error"] == "missing_particulars" and "purchaser_address" in r.json()["items"]
    assert not list((tmp_path / "out").iterdir())


def test_unconfirmed_422(client):
    r = _post(client, _body(confirmed=["price"]))
    assert r.status_code == 422 and r.json()["error"] == "unconfirmed_items"
    assert "conveyancer" in r.json()["items"]


def test_needs_manual_layout_422(client):
    p = dict(PART, special_conditions="Subject to sale")
    r = _post(client, _body(particulars=p))
    assert r.status_code == 422 and r.json()["error"] == "contract_layout"
    assert r.json()["reason"] == "needs_manual"


def test_too_large_never_emails(client, resend, monkeypatch):
    monkeypatch.setattr(deliver, "MAX_EMAIL_BYTES", 10)
    r = _post(client, _body(email_to="a@b.com"))
    assert r.status_code == 413 and r.json()["error"] == "too_large" and r.json()["size_bytes"] > 10
    assert not resend[0]


def test_email_sent(client, resend):
    r = _post(client, _body(email_to="a@b.com"))
    assert r.status_code == 200 and r.json()["sent"] is True and r.json()["message_id"] == "x"
    assert resend[0][0]["json"]["attachments"]


def test_email_refused_502(client, resend):
    resend[1]["r"] = Resp(500, {"message": "boom"})
    r = _post(client, _body(email_to="a@b.com"))
    assert r.status_code == 502 and r.json()["error"] == "delivery_failed"
    assert "sent" not in r.json()


def test_bad_base64_400(client):
    r = _post(client, _body(source_pdf_b64="!!notb64"))
    assert r.status_code == 400 and r.json()["error"] == "bad_pdf"


def test_not_a_pdf_400(client):
    r = _post(client, _body(source_pdf_b64=base64.b64encode(b"hello").decode()))
    assert r.status_code == 400 and r.json()["error"] == "bad_pdf"


def test_oversize_body_413(client, monkeypatch):
    monkeypatch.setattr("forms_fill.api.MAX_CONTRACT_BODY", 100)
    r = _post(client, _body())
    assert r.status_code == 413 and r.json()["error"] == "too_large"


def test_no_auth_401(client):
    assert _post(client, _body(), headers={}).status_code == 401


def test_failed_email_still_stores_the_file(client, resend, tmp_path):
    resend[1]["r"] = Resp(500, {"message": "boom"})
    j = _post(client, _body(email_to="a@b.com")).json()
    assert (tmp_path / "out" / j["request_id"] / "contract.pdf").exists()
    assert j["files"]["pdf"].endswith(f"/files/{j['request_id']}/pdf")
