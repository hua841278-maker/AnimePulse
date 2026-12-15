from fastapi.testclient import TestClient

import api_server


def test_search_endpoint_returns_published_article_results(client: TestClient, monkeypatch):
    calls = []

    def fake_search_articles(query, lang="zh", limit=30):
        calls.append((query, lang, limit))
        return [
            {
                "slug": "dragon-ball-figure-news",
                "title": "Dragon Ball figure news",
                "excerpt": "A new figure announcement",
                "category": "Anime News",
                "coverImage": "/uploads/dragon.jpg",
                "date": "2026-06-21",
                "readTime": 3,
                "translations": {"zh": {"title": "龙珠手办情报"}},
                "views": 10,
            }
        ]

    monkeypatch.setattr(api_server, "search_articles", fake_search_articles, raising=False)

    response = client.get("/api/search?q=%20dragon%20ball%20&lang=en&limit=12")

    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert data["query"] == "dragon ball"
    assert data["results"][0]["slug"] == "dragon-ball-figure-news"
    assert calls == [("dragon ball", "en", 12)]


def test_search_endpoint_returns_empty_results_for_blank_query(client: TestClient, monkeypatch):
    calls = []
    monkeypatch.setattr(api_server, "search_articles", lambda *args, **kwargs: calls.append(args), raising=False)

    response = client.get("/api/search?q=%20%20")

    assert response.status_code == 200
    assert response.json() == {"success": True, "query": "", "results": []}
    assert calls == []
