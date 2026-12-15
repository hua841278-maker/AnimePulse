from fastapi.testclient import TestClient
import api_server


def test_track_records_cloudflare_client_ip(client: TestClient, monkeypatch):
    calls = []
    monkeypatch.setattr(
        api_server,
        "_record_analytics",
        lambda page, referrer, visitor_id, ip_address=None, user_agent=None: calls.append(
            (page, referrer, visitor_id, ip_address, user_agent)
        ),
        raising=False,
    )

    response = client.post(
        "/api/track",
        json={"page": "/zh/post/example", "referrer": "https://google.com", "visitorId": "visitor-1"},
        headers={"CF-Connecting-IP": "203.0.113.9", "User-Agent": "Mozilla/5.0"},
    )

    assert response.status_code == 204
    assert calls == [("/zh/post/example", "https://google.com", "visitor-1", "203.0.113.9", "Mozilla/5.0")]


def test_record_analytics_ignores_known_bots(monkeypatch):
    class FakeConnection:
        def cursor(self):
            raise AssertionError("bot traffic should not open a database cursor")

    monkeypatch.setattr(api_server, "get_connection", lambda: FakeConnection())
    monkeypatch.setattr(api_server, "release_connection", lambda conn: None)

    api_server._record_analytics(
        "/zh/post/example",
        "",
        "visitor-1",
        ip_address="203.0.113.9",
        user_agent="Googlebot/2.1",
    )


def test_admin_stats_returns_real_daily_views(client: TestClient, monkeypatch):
    class FakeCursor:
        def __init__(self):
            self.queries = []
            self.fetchone_values = [(42,), (7,), (3,)]
            self.fetchall_values = [
                [("/zh/post/a", 5), ("/zh/post/b", 2)],
                [("google.com", 6), ("direct", 3)],
                [("2026-06-05", 2), ("2026-06-06", 3)],
            ]

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query, params=None):
            self.queries.append(query)

        def fetchone(self):
            return self.fetchone_values.pop(0)

        def fetchall(self):
            return self.fetchall_values.pop(0)

    class FakeConnection:
        def __init__(self):
            self.cursor_obj = FakeCursor()

        def cursor(self):
            return self.cursor_obj

    fake_conn = FakeConnection()
    monkeypatch.setattr(api_server, "get_connection", lambda: fake_conn)
    monkeypatch.setattr(api_server, "release_connection", lambda conn: None)
    api_server.app.dependency_overrides[api_server.require_admin] = lambda: {"email": "admin@example.com"}

    try:
        response = client.get("/api/stats", headers={"Authorization": "Bearer test"})
    finally:
        api_server.app.dependency_overrides.clear()

    assert response.status_code == 200
    data = response.json()["stats"]
    assert data["totalViews"] == 42
    assert data["uniqueVisitors"] == 7
    assert data["todayViews"] == 3
    assert data["dailyViews"] == [
        {"date": "2026-06-05", "views": 2},
        {"date": "2026-06-06", "views": 3},
    ]
    assert any("DATE(timestamp)" in query for query in fake_conn.cursor_obj.queries)
