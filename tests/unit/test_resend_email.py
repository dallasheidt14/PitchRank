"""Tests for src/utils/resend_email.py."""

import sys
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.utils import resend_email  # noqa: E402


class _Response:
    def __init__(self, status_code, text=""):
        self.status_code, self.text = status_code, text


def _posting(monkeypatch, answer):
    posts = []

    def post(url, **kwargs):
        posts.append((url, kwargs))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(resend_email.requests, "post", post)
    return posts


def test_an_accepted_email_names_its_recipient_subject_and_body(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    posts = _posting(monkeypatch, _Response(200))

    assert resend_email.send_email("owner@example.test", "Subject", "<p>Body</p>") is True

    url, kwargs = posts[0]
    assert url == "https://api.resend.com/emails"
    assert kwargs["headers"] == {"Authorization": "Bearer re_test", "Content-Type": "application/json"}
    assert kwargs["json"] == {
        "from": "PitchRank <newsletter@mail.pitchrank.io>",
        "to": ["owner@example.test"],
        "subject": "Subject",
        "html": "<p>Body</p>",
    }
    assert kwargs["timeout"] == 10


def test_a_caller_can_send_from_its_own_address(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    posts = _posting(monkeypatch, _Response(200))

    assert resend_email.send_email(
        "owner@example.test", "Subject", "<p>Body</p>", from_email="Reddit Pulse <pulse@mail.pitchrank.io>"
    ) is True

    assert posts[0][1]["json"]["from"] == "Reddit Pulse <pulse@mail.pitchrank.io>"


def test_an_idempotency_key_is_sent_as_resends_header(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    posts = _posting(monkeypatch, _Response(200))

    assert resend_email.send_email(
        "owner@example.test", "Subject", "<p>Body</p>", idempotency_key="reddit-pulse/2026-W50"
    ) is True

    assert posts[0][1]["headers"] == {
        "Authorization": "Bearer re_test",
        "Content-Type": "application/json",
        "Idempotency-Key": "reddit-pulse/2026-W50",
    }


def test_a_request_still_in_progress_under_the_same_key_is_unsent_and_says_try_again(monkeypatch, caplog):
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    body = '{"statusCode":409,"name":"concurrent_idempotent_requests","message":"Same idempotency key in progress"}'
    _posting(monkeypatch, _Response(409, body))

    assert resend_email.send_email(
        "owner@example.test", "Subject", "<p>Body</p>", idempotency_key="reddit-pulse/2026-W50"
    ) is False
    assert caplog.messages == [
        "Resend is still sending an earlier request with this idempotency key; try again shortly"
    ]


def test_a_reused_key_with_a_different_email_means_one_was_already_sent(monkeypatch, caplog):
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    body = '{"statusCode":409,"name":"invalid_idempotent_request","message":"Same key, different payload"}'
    _posting(monkeypatch, _Response(409, body))

    assert resend_email.send_email(
        "owner@example.test", "Subject", "<p>Body</p>", idempotency_key="reddit-pulse/2026-W50"
    ) is False
    assert caplog.messages == ["Resend already sent a different email under this idempotency key"]


CONCURRENT = '{"statusCode":409,"name":"concurrent_idempotent_requests","message":"in progress"}'
REUSED = '{"statusCode":409,"name":"invalid_idempotent_request","message":"different payload"}'


@pytest.mark.parametrize(
    "answer, outcome",
    [
        (_Response(200), "accepted"),
        (_Response(422, "invalid"), "refused"),
        (_Response(429, "rate limited"), "refused"),
        (_Response(409, "conflict"), "refused"),
        (_Response(500, "boom"), "unconfirmed"),
        (_Response(503, "unavailable"), "unconfirmed"),
        (requests.Timeout("read timed out"), "unconfirmed"),
        (requests.ConnectionError("reset"), "unconfirmed"),
        (_Response(409, CONCURRENT), "unconfirmed"),
        (_Response(409, REUSED), "already sent"),
    ],
)
def test_the_outcome_tells_a_refusal_from_a_send_that_cannot_be_confirmed(monkeypatch, answer, outcome):
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    posts = _posting(monkeypatch, answer)

    assert resend_email.send_email_outcome(
        "owner@example.test", "Subject", "<p>Body</p>", idempotency_key="reddit-pulse/2026-W50"
    ) == outcome
    assert posts[0][1]["headers"]["Idempotency-Key"] == "reddit-pulse/2026-W50"
    assert resend_email.send_email("owner@example.test", "Subject", "<p>Body</p>") is (outcome == "accepted")


def test_without_a_key_the_outcome_is_refused_and_nothing_is_sent(monkeypatch):
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    posts = _posting(monkeypatch, _Response(200))

    assert resend_email.send_email_outcome("owner@example.test", "Subject", "<p>Body</p>") == "refused"
    assert posts == []


def test_the_default_alert_address_is_the_owners():
    assert resend_email.DEFAULT_ALERT_EMAIL == "pitchrankio@gmail.com"


def test_without_a_key_nothing_is_sent(monkeypatch):
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    posts = _posting(monkeypatch, _Response(200))

    assert resend_email.send_email("owner@example.test", "Subject", "<p>Body</p>") is False
    assert posts == []


def test_a_refusal_or_a_lost_connection_reports_the_email_unsent(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_test")

    _posting(monkeypatch, _Response(422, "invalid"))
    assert resend_email.send_email("owner@example.test", "Subject", "<p>Body</p>") is False

    _posting(monkeypatch, requests.ConnectionError("reset"))
    assert resend_email.send_email("owner@example.test", "Subject", "<p>Body</p>") is False


def test_a_refused_header_keeps_the_key_out_of_the_log(monkeypatch, caplog):
    monkeypatch.setenv("RESEND_API_KEY", "re_te\nst")
    _posting(monkeypatch, requests.exceptions.InvalidHeader("Invalid header value b'Bearer re_te\\nst'"))

    assert resend_email.send_email("owner@example.test", "Subject", "<p>Body</p>") is False
    assert "Sending the email failed: InvalidHeader" in caplog.text and "re_te" not in caplog.text
