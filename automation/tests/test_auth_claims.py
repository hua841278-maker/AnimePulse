import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from auth import validate_google_claims


def test_validate_google_claims_rejects_wrong_audience(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "expected-client-id")

    ok, message = validate_google_claims({
        "aud": "other-client-id",
        "iss": "https://accounts.google.com",
        "email": "admin@example.com",
        "email_verified": "true",
    })

    assert ok is False
    assert "audience" in message.lower()


def test_validate_google_claims_rejects_unverified_email(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "expected-client-id")

    ok, message = validate_google_claims({
        "aud": "expected-client-id",
        "iss": "accounts.google.com",
        "email": "admin@example.com",
        "email_verified": "false",
    })

    assert ok is False
    assert "email" in message.lower()


def test_validate_google_claims_accepts_expected_claims(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "expected-client-id")

    ok, message = validate_google_claims({
        "aud": "expected-client-id",
        "iss": "https://accounts.google.com",
        "email": "admin@example.com",
        "email_verified": True,
    })

    assert ok is True
    assert message == ""
