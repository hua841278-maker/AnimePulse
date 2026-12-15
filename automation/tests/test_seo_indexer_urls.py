import seo_indexer


def test_article_url_helpers_never_emit_legacy_bare_post_urls():
    urls = seo_indexer.article_urls_for_slug("cyberpunk-edgerunners-2-taliya-yang-fall-2026")

    assert urls == [
        "https://example.com/en/post/cyberpunk-edgerunners-2-taliya-yang-fall-2026",
        "https://example.com/zh/post/cyberpunk-edgerunners-2-taliya-yang-fall-2026",
        "https://example.com/ja/post/cyberpunk-edgerunners-2-taliya-yang-fall-2026",
        "https://example.com/ko/post/cyberpunk-edgerunners-2-taliya-yang-fall-2026",
    ]
    assert all("example.com/post/" not in url for url in urls)


def test_canonicalize_indexable_url_rewrites_legacy_post_url():
    url = seo_indexer.canonicalize_indexable_url(
        "https://example.com/post/cyberpunk-edgerunners-2-taliya-yang-fall-2026?utm=bing"
    )

    assert url == (
        "https://example.com/en/post/"
        "cyberpunk-edgerunners-2-taliya-yang-fall-2026?utm=bing"
    )


def test_notify_bing_indexnow_submits_canonicalized_url(monkeypatch):
    monkeypatch.setenv("INDEXNOW_ENABLED", "1")
    calls = []
    monkeypatch.setattr(seo_indexer, "_get_or_create_indexnow_key", lambda: "test-key")

    class FakeResponse:
        status_code = 202
        text = ""

    def fake_post(url, json=None, headers=None, timeout=None, proxies=None):
        calls.append(json)
        return FakeResponse()

    monkeypatch.setattr(seo_indexer.requests, "post", fake_post)

    assert seo_indexer.notify_bing_indexnow("https://example.com/post/example") is True
    assert calls[0]["urlList"] == ["https://example.com/en/post/example"]
