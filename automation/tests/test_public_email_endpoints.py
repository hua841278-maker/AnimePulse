from fastapi.testclient import TestClient
import api_server


class FakeCursor:
    def __init__(self, calls):
        self.calls = calls

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, query, params=None):
        self.calls.append((query, params))


class FakeConnection:
    def __init__(self):
        self.calls = []
        self.commits = 0

    def cursor(self):
        return FakeCursor(self.calls)

    def commit(self):
        self.commits += 1


def test_email_from_header_uses_site_mailbox():
    assert api_server.get_email_from_header() == "AnimePulse <info@example.com>"


def test_contact_email_payload_goes_to_site_mailbox():
    payload = api_server.build_contact_email_payload(
        name="Reader",
        email="reader@example.com",
        message_type="Content feedback",
        message="This article has a typo.",
    )

    assert payload["from"] == "AnimePulse <info@example.com>"
    assert payload["to"] == ["info@example.com"]
    assert payload["reply_to"] == ["reader@example.com"]
    assert "Reader" in payload["text"]


def test_subscribe_endpoint_stores_email_and_sends_welcome(client: TestClient, monkeypatch):
    fake_conn = FakeConnection()
    sent_payloads = []

    monkeypatch.setattr(api_server, "get_connection", lambda: fake_conn)
    monkeypatch.setattr(api_server, "release_connection", lambda conn: None)
    monkeypatch.setattr(api_server, "send_resend_email", lambda payload: sent_payloads.append(payload) or True)

    response = client.post("/api/subscribe", json={"email": " Reader@Example.COM "})

    assert response.status_code == 200
    assert response.json()["success"] is True
    assert fake_conn.commits == 1
    assert fake_conn.calls[0][1] == ("reader@example.com",)
    assert sent_payloads[0]["to"] == ["reader@example.com"]


def test_contact_endpoint_sends_message(client: TestClient, monkeypatch):
    sent_payloads = []

    monkeypatch.setattr(api_server, "send_resend_email", lambda payload: sent_payloads.append(payload) or True)

    response = client.post(
        "/api/contact",
        json={
            "name": "Reader",
            "email": "reader@example.com",
            "type": "Business",
            "message": "Can we discuss a partnership?",
        },
    )

    assert response.status_code == 200
    assert response.json()["success"] is True
    assert sent_payloads[0]["to"] == ["info@example.com"]


def test_contact_endpoint_reports_email_delivery_failure(client: TestClient, monkeypatch):
    monkeypatch.setattr(api_server, "send_resend_email", lambda payload: False)

    response = client.post(
        "/api/contact",
        json={
            "name": "Reader",
            "email": "reader@example.com",
            "type": "Business",
            "message": "Can we discuss a partnership?",
        },
    )

    assert response.status_code == 503
