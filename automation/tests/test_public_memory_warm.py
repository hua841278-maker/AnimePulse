import api_server


def test_warm_public_memory_caches_primes_article_and_public_endpoint_caches(monkeypatch):
    api_server._articles_cache = {"data": None, "ts": 0.0}
    api_server._public_endpoint_cache.clear()

    article_summaries = [{
        "slug": "warm-slug",
        "title": "Warm slug",
        "excerpt": "Ready before the first visitor arrives.",
    }]
    rendered_langs = []
    warmed_endpoints = []
    detail_calls = []

    monkeypatch.setattr(api_server, "load_article_summaries", lambda: article_summaries)
    monkeypatch.setattr(
        api_server,
        "load_articles_by_slugs",
        lambda slugs: detail_calls.append(list(slugs)) or [{
            "slug": slugs[0],
            "title": "Warm detail",
            "content": "Ready before the first article visitor.",
        }],
    )

    import ssr_renderer
    monkeypatch.setattr(
        ssr_renderer,
        "render_home_page",
        lambda lang, articles=None: rendered_langs.append((lang, articles)) or f"home {lang}",
    )
    monkeypatch.setattr(api_server, "api_get_trending", lambda: warmed_endpoints.append("trending"))
    monkeypatch.setattr(api_server, "api_get_featured_videos", lambda: warmed_endpoints.append("featured-videos"))

    result = api_server._warm_public_memory_caches()

    assert result["articles"] == 1
    assert result["article_details"] == 1
    assert api_server._articles_cache["data"] == article_summaries
    assert api_server._article_detail_cache["warm-slug"]["data"]["title"] == "Warm detail"
    assert detail_calls == [["warm-slug"]]
    assert rendered_langs == [
        ("zh", article_summaries),
        ("en", article_summaries),
        ("ja", article_summaries),
        ("ko", article_summaries),
    ]
    assert warmed_endpoints == ["trending", "featured-videos"]
