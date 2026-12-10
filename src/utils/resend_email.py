"""Send one email through Resend's HTTP API."""

from __future__ import annotations

import logging
import os

import requests

logger = logging.getLogger(__name__)

RESEND_URL = "https://api.resend.com/emails"
FROM_EMAIL = "PitchRank <newsletter@mail.pitchrank.io>"
DEFAULT_ALERT_EMAIL = "pitchrankio@gmail.com"
TIMEOUT_SECONDS = 10


ACCEPTED = "accepted"
REFUSED = "refused"
UNCONFIRMED = "unconfirmed"
ALREADY_SENT = "already sent"


def send_email(
    to: str, subject: str, html: str, *, from_email: str = FROM_EMAIL, idempotency_key: str | None = None
) -> bool:
    """Whether Resend accepted the email. Without RESEND_API_KEY nothing is sent."""
    return send_email_outcome(to, subject, html, from_email=from_email, idempotency_key=idempotency_key) == ACCEPTED


def send_email_outcome(
    to: str, subject: str, html: str, *, from_email: str = FROM_EMAIL, idempotency_key: str | None = None
) -> str:
    """What became of the email, for a caller that must tell a refusal from a send it cannot confirm.

    ACCEPTED: Resend took it. REFUSED: Resend answered that it did not send it, or RESEND_API_KEY is
    not set. UNCONFIRMED: no answer, a server error, or an earlier request with the same idempotency
    key still in progress, so it may have gone. ALREADY_SENT: this idempotency key already sent a
    different email. With a key, Resend sends at most one email per key within 24 hours and answers a
    repeat of the same request with the original response."""
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    if not api_key:
        logger.warning("RESEND_API_KEY is not set, so no email was sent")
        return REFUSED
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    try:
        resp = requests.post(
            RESEND_URL,
            headers=headers,
            json={"from": from_email, "to": [to], "subject": subject, "html": html},
            timeout=TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        # Only the exception's type: a malformed key fails as InvalidHeader, whose message quotes the header.
        logger.warning("Sending the email failed: %s", type(exc).__name__)
        return UNCONFIRMED
    if resp.status_code == 200:
        return ACCEPTED
    if resp.status_code == 409 and "concurrent_idempotent_requests" in resp.text:
        logger.warning("Resend is still sending an earlier request with this idempotency key; try again shortly")
        return UNCONFIRMED
    if resp.status_code == 409 and "invalid_idempotent_request" in resp.text:
        logger.warning("Resend already sent a different email under this idempotency key")
        return ALREADY_SENT
    logger.warning("Resend answered %s: %s", resp.status_code, resp.text[:300])
    return UNCONFIRMED if resp.status_code >= 500 else REFUSED
