from datetime import datetime

import api_server
import publisher
import pytest


class FakeCursor:
    def __init__(self, rows, calls, anime_exists=False):
        self.rows = rows
        self.calls = calls
        self.anime_exists = anime_exists

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, query, params=None):
        self.calls.append(query)

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return (self.anime_exists,)


class FakeConnection:
    def __init__(self, rows, calls, anime_exists=False):
        self.rows = rows
        self.calls = calls
        self.anime_exists = anime_exists

    def cursor(self):
        return FakeCursor(self.rows, self.calls, self.anime_exists)


def install_fake_connection(monkeypatch, rows, *, anime_exists=False):
    calls = []
    monkeypatch.setattr(
        api_server,
        "get_connection",
        lambda: FakeConnection(rows, calls, anime_exists),
    )
    monkeypatch.setattr(api_server, "release_connection", lambda conn: None)
    return calls


def sitemap_article_summary(
    slug,
    *,
    category="新闻资讯",
    indexable_langs=None,
    updated_at=None,
):
    return {
        "slug": slug,
        "title": "中文标题",
        "category": category,
        "coverImage": "/uploads/cover.jpg",
        "status": "published",
        "updatedAt": updated_at or datetime(2026, 6, 6),
        "indexableLangs": (
            ["en", "zh"] if indexable_langs is None else indexable_langs
        ),
    }


def install_sitemap_dependencies(
    monkeypatch,
    summaries,
    *,
    anime_exists=False,
):
    calls = install_fake_connection(monkeypatch, [], anime_exists=anime_exists)
    monkeypatch.setattr(
        api_server,
        "load_indexing_article_summaries",
        lambda: summaries,
        raising=False,
    )
    return calls


def test_sitemap_omits_empty_sections_and_limits_section_hreflang(client, monkeypatch):
    api_server._public_endpoint_cache.clear()
    install_sitemap_dependencies(
        monkeypatch,
        [sitemap_article_summary("news-only", category="新闻资讯")],
    )

    body = client.get("/sitemap.xml").text

    assert "https://example.com/en/news" in body
    assert "https://example.com/zh/news" in body
    assert "/reviews" not in body
    assert "/guide" not in body
    assert "/rankings" not in body
    assert 'hreflang="ja" href="https://example.com/ja/news"' not in body


def test_sitemap_uses_anime_series_presence_for_anime_route(client, monkeypatch):
    api_server._public_endpoint_cache.clear()
    install_sitemap_dependencies(
        monkeypatch,
        [sitemap_article_summary("anime-category", category="Anime")],
        anime_exists=False,
    )

    body = client.get("/sitemap.xml").text

    assert "<loc>https://example.com/en/anime</loc>" not in body
    assert "https://example.com/zh/anime" not in body


def test_sitemap_emits_anime_route_for_all_supported_languages_when_present(client, monkeypatch):
    api_server._public_endpoint_cache.clear()
    install_sitemap_dependencies(monkeypatch, [], anime_exists=True)

    body = client.get("/sitemap.xml").text

    for lang in ("en", "zh", "ja", "ko"):
        assert f"https://example.com/{lang}/anime" in body


def test_sitemap_keeps_anime_news_separate_from_anime_series_route(client, monkeypatch):
    api_server._public_endpoint_cache.clear()
    install_sitemap_dependencies(
        monkeypatch,
        [sitemap_article_summary("anime-news", category="Anime News")],
        anime_exists=False,
    )

    body = client.get("/sitemap.xml").text

    assert "https://example.com/en/anime-news" in body
    assert "https://example.com/zh/anime-news" in body
    assert "<loc>https://example.com/en/anime</loc>" not in body


def test_sitemap_head_is_cacheable_for_crawlers(client, monkeypatch):
    if hasattr(api_server, "_public_endpoint_cache"):
        api_server._public_endpoint_cache.clear()

    def fail_get_connection():
        raise AssertionError("HEAD /sitemap.xml should not hit the database")

    monkeypatch.setattr(api_server, "get_connection", fail_get_connection)

    response = client.head("/sitemap.xml")

    assert response.status_code == 200
    assert response.content == b""
    assert "public" in response.headers["Cache-Control"]
    assert response.headers["Content-Type"].startswith("application/xml")


def test_sitemap_uses_real_public_pages_and_omits_soft_404_channel(client, monkeypatch):
    if hasattr(api_server, "_public_endpoint_cache"):
        api_server._public_endpoint_cache.clear()
    install_sitemap_dependencies(
        monkeypatch,
        [
            sitemap_article_summary("published-slug")
        ],
    )

    response = client.get("/sitemap.xml")

    assert response.status_code == 200
    body = response.text
    assert "/easter-eggs" not in body
    assert "https://example.com/zh/news" in body
    assert "https://example.com/zh/post/published-slug" in body
    assert "https://example.com/en/post/published-slug" in body
    assert "https://example.com/ja/post/published-slug" not in body
    assert "https://example.com/ko/post/published-slug" not in body


def test_sitemap_uses_region_specific_chinese_hreflang_everywhere(client, monkeypatch):
    api_server._public_endpoint_cache.clear()
    install_sitemap_dependencies(
        monkeypatch,
        [sitemap_article_summary("localized-hreflang")],
        anime_exists=True,
    )

    response = client.get("/sitemap.xml")

    assert response.status_code == 200
    body = response.text
    assert 'hreflang="zh-CN" href="https://example.com/zh"' in body
    assert 'hreflang="zh-CN" href="https://example.com/zh/news"' in body
    assert 'hreflang="zh-CN" href="https://example.com/zh/anime"' in body
    assert (
        'hreflang="zh-CN" '
        'href="https://example.com/zh/post/localized-hreflang"'
    ) in body
    assert 'hreflang="zh"' not in body


def test_sitemap_omits_published_articles_that_fail_quality_filter(client, monkeypatch):
    if hasattr(api_server, "_public_endpoint_cache"):
        api_server._public_endpoint_cache.clear()
    install_sitemap_dependencies(
        monkeypatch,
        [
            sitemap_article_summary(
                "thin-ai-failed-article",
                indexable_langs=[],
                updated_at=datetime(2026, 6, 7),
            ),
            sitemap_article_summary(
                "strong-indexable-article",
                updated_at=datetime(2026, 6, 8),
            ),
        ],
    )

    response = client.get("/sitemap.xml")

    assert response.status_code == 200
    body = response.text
    assert "thin-ai-failed-article" not in body
    assert "https://example.com/zh/post/strong-indexable-article" in body
    assert "https://example.com/en/post/strong-indexable-article" in body


def test_sitemap_uses_indexing_summaries_without_loading_article_bodies(
    client,
    monkeypatch,
):
    api_server._public_endpoint_cache.clear()
    calls = install_sitemap_dependencies(
        monkeypatch,
        [
            sitemap_article_summary(
                "summary-only",
                updated_at=datetime(2026, 7, 9, 12, 30),
            )
        ],
    )

    def fail_load_articles():
        raise AssertionError("sitemap must not load article bodies")

    monkeypatch.setattr(api_server, "load_articles", fail_load_articles)

    response = client.get("/sitemap.xml")

    assert response.status_code == 200
    assert "https://example.com/en/post/summary-only" in response.text
    assert "<lastmod>2026-07-09</lastmod>" in response.text
    assert not any("FROM articles" in query for query in calls)
    assert len(calls) == 1
    assert "SELECT EXISTS (SELECT 1 FROM anime_series)" in calls[0]


def test_sitemap_returns_500_when_indexing_summary_loader_fails(client, monkeypatch):
    api_server._public_endpoint_cache.clear()
    install_fake_connection(monkeypatch, [])

    def fail_load_indexing_summaries():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(
        api_server,
        "load_indexing_article_summaries",
        fail_load_indexing_summaries,
        raising=False,
    )

    response = client.get("/sitemap.xml")

    assert response.status_code == 500
    assert response.json()["detail"] == "database unavailable"


def test_clear_articles_cache_clears_indexing_summaries_and_public_cache(monkeypatch):
    calls = []
    api_server._public_endpoint_cache["sitemap.xml"] = (123.0, "cached")
    monkeypatch.setattr(
        api_server,
        "clear_indexing_article_summaries_cache",
        lambda: calls.append("cleared"),
        raising=False,
    )

    api_server._clear_articles_cache()

    assert calls == ["cleared"]
    assert api_server._public_endpoint_cache == {}


def test_sitemap_sorts_summaries_by_updated_at_without_mutating_shared_cache(
    client,
    monkeypatch,
):
    api_server._public_endpoint_cache.clear()
    summaries = [
        sitemap_article_summary(
            "older-by-update",
            indexable_langs=["en"],
            updated_at="2026-04-02T18:30:00+00:00",
        ),
        sitemap_article_summary(
            "newer-by-update",
            indexable_langs=["en"],
            updated_at=datetime(2026, 8, 3, 8, 45),
        ),
    ]
    original_order = [article["slug"] for article in summaries]
    install_sitemap_dependencies(monkeypatch, summaries)

    response = client.get("/sitemap.xml")

    assert response.status_code == 200
    assert response.text.index("/en/post/newer-by-update") < response.text.index(
        "/en/post/older-by-update"
    )
    assert "<lastmod>2026-08-03</lastmod>" in response.text
    assert "<lastmod>2026-04-02</lastmod>" in response.text
    assert [article["slug"] for article in summaries] == original_order


def test_sitemap_sorts_offset_timestamps_by_their_utc_instant(client, monkeypatch):
    api_server._public_endpoint_cache.clear()
    summaries = [
        sitemap_article_summary(
            "earlier-instant",
            indexable_langs=["en"],
            updated_at="2026-01-01T00:30:00+14:00",
        ),
        sitemap_article_summary(
            "later-instant",
            indexable_langs=["en"],
            updated_at="2025-12-31T23:30:00-12:00",
        ),
    ]
    install_sitemap_dependencies(monkeypatch, summaries)

    response = client.get("/sitemap.xml")

    assert response.status_code == 200
    assert response.text.index("/en/post/later-instant") < response.text.index(
        "/en/post/earlier-instant"
    )
    assert "<lastmod>2025-12-31</lastmod>" in response.text
    assert "<lastmod>2026-01-01</lastmod>" in response.text


def test_sitemap_handles_z_empty_none_and_invalid_updated_at_values(
    client,
    monkeypatch,
):
    api_server._public_endpoint_cache.clear()
    summaries = []
    for slug, updated_at in (
        ("z-timestamp", "2026-03-04T05:06:07Z"),
        ("empty-timestamp", ""),
        ("none-timestamp", None),
        ("invalid-timestamp", "not-a-valid-date"),
    ):
        summary = sitemap_article_summary(slug, indexable_langs=["en"])
        summary["updatedAt"] = updated_at
        summaries.append(summary)
    install_sitemap_dependencies(monkeypatch, summaries)

    response = client.get("/sitemap.xml")

    assert response.status_code == 200
    for article in summaries:
        assert f"/en/post/{article['slug']}" in response.text
    assert "<lastmod>2026-03-04</lastmod>" in response.text


def test_sitemap_and_publisher_share_indexing_summary_loader():
    assert api_server.load_indexing_article_summaries is (
        publisher.load_indexing_article_summaries
    )


def test_trending_endpoint_uses_short_memory_cache(client, monkeypatch):
    if hasattr(api_server, "_public_endpoint_cache"):
        api_server._public_endpoint_cache.clear()
    calls = install_fake_connection(
        monkeypatch,
        [("cached-slug", "中文标题", "/uploads/cached.jpg", {
            "zh": {"title": "中文标题", "excerpt": "中文摘要"},
            "en": {"title": "English title", "html_content": "English content. " * 50},
        }, 42.4, "", "中文摘要", "中文摘要")],
    )

    first = client.get("/api/trending")
    second = client.get("/api/trending")

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(calls) == 1
    item = second.json()["trending"][0]
    assert item["slug"] == "cached-slug"
    assert item["availableLangs"] == ["en"]
    assert item["canonicalLang"] == "en"
    assert "content" not in item


def test_featured_videos_endpoint_uses_short_memory_cache(client, monkeypatch):
    if hasattr(api_server, "_public_endpoint_cache"):
        api_server._public_endpoint_cache.clear()
    calls = install_fake_connection(
        monkeypatch,
        [(1, "Cached trailer", "Synopsis", "https://www.youtube.com/embed/abc123", "/uploads/video.jpg")],
    )

    first = client.get("/api/featured-videos")
    second = client.get("/api/featured-videos")

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(calls) == 1
    assert second.json()["trailers"][0]["title"] == "Cached trailer"


def test_ssr_post_missing_article_returns_real_404(client, monkeypatch):
    monkeypatch.setattr(api_server, "get_article", lambda slug, track_view=False: None)

    response = client.get("/en/post/missing-filtered-article")

    assert response.status_code == 404
    assert "noindex, nofollow" in response.text


def test_legacy_post_path_permanently_redirects_to_english_canonical(client, monkeypatch):
    def fail_render_post_page(slug, lang):
        raise AssertionError("legacy /post URLs must redirect before rendering")

    monkeypatch.setattr(api_server, "render_post_page", fail_render_post_page)

    response = client.get("/post/example-article", follow_redirects=False)

    assert response.status_code == 301
    assert response.headers["Location"] == "/en/post/example-article"


def test_legacy_post_redirect_preserves_query_and_escapes_slug(client, monkeypatch):
    def fail_render_post_page(slug, lang):
        raise AssertionError("legacy /post URLs must redirect before rendering")

    monkeypatch.setattr(api_server, "render_post_page", fail_render_post_page)

    response = client.get("/post/example article?utm=bing", follow_redirects=False)

    assert response.status_code == 301
    assert response.headers["Location"] == "/en/post/example%20article?utm=bing"


def test_rss_emits_localized_article_urls(client, monkeypatch):
    install_fake_connection(
        monkeypatch,
        [
            (
                "rss-article",
                "RSS article",
                "RSS excerpt",
                "2026-06-27T00:00:00+00:00",
                "/uploads/rss.jpg",
                "AnimePulse",
            )
        ],
    )

    response = client.get("/rss.xml")

    assert response.status_code == 200
    assert "https://example.com/zh/post/rss-article" in response.text
    assert "https://example.com/post/rss-article" not in response.text


@pytest.mark.parametrize(
    ("legacy_path", "canonical_path"),
    [
        ("/", "/en"),
        ("/anime", "/en/anime"),
        ("/news", "/en/news"),
        ("/reviews", "/en/reviews"),
        ("/rankings", "/en/rankings"),
        ("/guide", "/en/guide"),
        ("/anime-news", "/en/anime-news"),
        ("/manga", "/en/manga"),
        ("/games", "/en/games"),
        ("/classic-anime", "/en/classic-anime"),
        ("/search", "/en/search"),
        ("/about", "/en/about"),
        ("/contact", "/en/contact"),
        ("/privacy", "/en/privacy"),
        ("/bookmarks", "/en/bookmarks"),
        ("/history", "/en/history"),
    ],
)
def test_unlocalized_public_pages_redirect_to_english_canonical(
    client,
    legacy_path,
    canonical_path,
):
    response = client.get(legacy_path, follow_redirects=False)

    assert response.status_code == 301
    assert response.headers["Location"] == canonical_path


def test_unlocalized_search_redirect_preserves_query_string(client):
    response = client.get("/search?q=naruto&page=2", follow_redirects=False)

    assert response.status_code == 301
    assert response.headers["Location"] == "/en/search?q=naruto&page=2"
