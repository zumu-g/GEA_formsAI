"""Email a filled contract via Resend. Success only on a 2xx reply carrying an id."""

from __future__ import annotations

import base64
import os

import httpx

from ..errors import ContractTooLargeError, DeliveryError

MAX_EMAIL_BYTES = 18_000_000  # Resend caps a message near 40 MB; base64 adds a third
_post = httpx.post  # seam: tests capture emails instead of sending


def deliver(pdf: bytes, to: str, subject: str, filename: str) -> str:
    if len(pdf) > MAX_EMAIL_BYTES:
        raise ContractTooLargeError(len(pdf))
    key = os.environ.get("RESEND_API_KEY", "")
    if not key:
        raise DeliveryError("email not configured: set RESEND_API_KEY")
    try:
        resp = _post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "from": os.environ.get("MAIL_FROM", "forms@grantsea.com.au"),
                "to": [to],
                "subject": subject,
                "text": "Filled contract of sale attached.",
                "attachments": [{"filename": filename, "content": base64.b64encode(pdf).decode()}],
            },
            timeout=30.0,
        )
        message_id = resp.json().get("id") if resp.is_success else None
    except Exception as exc:
        raise DeliveryError(f"email failed: {type(exc).__name__}") from exc
    if not isinstance(message_id, str) or not message_id:
        raise DeliveryError(f"email provider refused ({resp.status_code})")
    return message_id
