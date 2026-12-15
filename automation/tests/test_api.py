from fastapi.testclient import TestClient
import api_server

def test_get_articles_public(client: TestClient, monkeypatch):
    """
    Test the public articles endpoint.
    It should return a 200 OK and an articles list.
    """
    summaries = [{"slug": "anime-premiere", "title": "Anime Premiere"}]
    monkeypatch.delenv("PUBLIC_CACHE_REDIS_URL", raising=False)
    monkeypatch.setattr(api_server, "_articles_cache", {"data": None, "ts": 0.0})
    monkeypatch.setattr(api_server, "load_article_summaries", lambda: summaries)

    response = client.get("/api/articles")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert data["articles"] == summaries


def test_get_articles_public_uses_summary_payload(client: TestClient, monkeypatch):
    """
    Public article lists are used by the home/category cards, so they should not
    ship full article bodies or schema blobs to every visitor.
    """
    api_server._articles_cache = {"data": None, "ts": 0.0}
    heavy_article = {
        "id": "1",
        "slug": "heavy-article",
        "title": "Heavy Article",
        "content": "x" * 10000,
        "excerpt": "Short card excerpt",
        "category": "Anime",
        "status": "published",
        "author": "Admin",
        "coverImage": "/uploads/heavy.jpg",
        "date": "2026-06-04",
        "readTime": 3,
        "metaDescription": "Meta",
        "keywords": ["anime"],
        "translations": {"zh": {"title": "重文章", "excerpt": "短摘要"}},
        "schemaData": {"@type": "Article"},
        "views": 12,
    }

    monkeypatch.setattr(api_server, "load_articles", lambda: [heavy_article])
    monkeypatch.setattr(
        api_server,
        "load_article_summaries",
        lambda: [{
            "id": "1",
            "slug": "heavy-article",
            "title": "Heavy Article",
            "excerpt": "Short card excerpt",
            "category": "Anime",
            "coverImage": "/uploads/heavy.jpg",
            "date": "2026-06-04",
            "readTime": 3,
            "translations": {"zh": {"title": "重文章", "excerpt": "短摘要"}},
            "views": 12,
        }],
        raising=False,
    )

    response = client.get("/api/articles")

    assert response.status_code == 200
    article = response.json()["articles"][0]
    assert "content" not in article
    assert "schemaData" not in article
    assert "keywords" not in article
    assert article["translations"]["zh"] == {"title": "重文章", "excerpt": "短摘要"}


def test_get_articles_passes_category_pagination_to_summary_loader(client, monkeypatch):
    calls = []
    api_server._articles_cache = {"data": None, "ts": 0.0}

    def fake_loader(limit=60, offset=0, categories=None):
        calls.append((limit, offset, categories))
        return [{"slug": "filtered"}]

    monkeypatch.setattr(api_server, "load_article_summaries", fake_loader)

    response = client.get(
        "/api/articles?categories=%E6%96%B0%E9%97%BB%2C%20Anime%20News&limit=20&page=3"
    )

    assert response.status_code == 200
    assert calls == [(20, 40, ["新闻", "Anime News"])]
    assert response.json()["articles"] == [{"slug": "filtered"}]


def test_get_articles_rejects_invalid_pagination(client, monkeypatch):
    monkeypatch.setattr(api_server, "load_article_summaries", lambda *args, **kwargs: [])

    response = client.get("/api/articles?limit=0&page=1")

    assert response.status_code == 422


def test_get_article_detail_has_short_public_cache(client: TestClient, monkeypatch):
    article = {
        "id": "1",
        "slug": "cached-article",
        "title": "Cached Article",
        "content": "Full body",
        "excerpt": "Short",
        "category": "Anime",
        "status": "published",
        "author": "Admin",
        "coverImage": "/uploads/cached.jpg",
        "date": "2026-06-04",
        "readTime": 2,
        "metaDescription": "Meta",
        "keywords": [],
        "translations": {},
        "schemaData": {},
        "views": 1,
    }

    monkeypatch.setattr(api_server, "get_article", lambda slug, background_tasks=None: article)

    response = client.get("/api/articles/cached-article")

    assert response.status_code == 200
    assert "public" in response.headers["cache-control"]
    assert "s-maxage=900" in response.headers["cache-control"]
    assert "stale-while-revalidate" in response.headers["cache-control"]


def test_get_article_detail_uses_memory_cache(client: TestClient, monkeypatch):
    api_server._article_detail_cache.clear()
    calls = []
    increments = []
    article = {
        "id": "1",
        "slug": "memory-cached-article",
        "title": "Memory Cached Article",
        "content": "Full body",
        "excerpt": "Short",
        "category": "Anime",
        "status": "published",
        "author": "Admin",
        "coverImage": "/uploads/cached.jpg",
        "date": "2026-06-04",
        "readTime": 2,
        "metaDescription": "Meta",
        "keywords": [],
        "translations": {},
        "schemaData": {},
        "views": 1,
    }

    def fake_get_article(slug, background_tasks=None, track_view=True):
        calls.append((slug, track_view))
        return article

    monkeypatch.setattr(api_server, "get_article", fake_get_article)
    monkeypatch.setattr(api_server, "increment_article_views", lambda slug: increments.append(slug))

    first = client.get("/api/articles/memory-cached-article")
    second = client.get("/api/articles/memory-cached-article")

    assert first.status_code == 200
    assert second.status_code == 200
    assert calls == [("memory-cached-article", True)]
    assert increments == ["memory-cached-article"]

    api_server._clear_articles_cache()
    third = client.get("/api/articles/memory-cached-article")

    assert third.status_code == 200
    assert calls == [
        ("memory-cached-article", True),
        ("memory-cached-article", True),
    ]


def test_track_returns_no_content_and_records_in_background(client: TestClient, monkeypatch):
    calls = []
    monkeypatch.setattr(
        api_server,
        "_record_analytics",
        lambda page, referrer, visitor_id, ip_address=None, user_agent=None: calls.append(
            (page, referrer, visitor_id)
        ),
        raising=False,
    )

    response = client.post(
        "/api/track",
        json={"page": "/zh/post/example", "referrer": "https://example.com", "visitorId": "visitor-1"},
    )

    assert response.status_code == 204
    assert response.content == b""
    assert calls == [("/zh/post/example", "https://example.com", "visitor-1")]

def test_admin_anime_unauthorized(client: TestClient):
    """
    Test creating anime without authorization.
    It should return 401.
    """
    payload = {
        "title": "Test Anime",
        "synopsis": "A test anime",
        "type": "TV",
        "status": "Currently Airing",
        "score": 9.9,
        "episodes": 12,
        "cover_image": "http://example.com/cover.jpg",
        "trailer_url": ""
    }
    response = client.post("/api/anime", json=payload)
    # The endpoint requires admin auth via auth.verify_admin_token
    # Without header, it should be 401 or 403.
    assert response.status_code in (401, 403)

def test_admin_settings_unauthorized(client: TestClient):
    """
    Test fetching AI settings without auth.
    """
    response = client.get("/api/settings/ai")
    assert response.status_code in (401, 403)


def test_admin_login_is_rate_limited(client: TestClient):
    """
    Admin login should not allow unlimited token verification attempts.
    """
    statuses = [client.post("/api/admin/login", json={}).status_code for _ in range(11)]
    assert statuses[-1] == 429
