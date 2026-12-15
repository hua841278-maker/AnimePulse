import cache_warmer


class FakeResponse:
    def __init__(self, status_code=200, elapsed=0.05):
        self.status_code = status_code
        self.elapsed = type("Elapsed", (), {"total_seconds": lambda self: elapsed})()


class FakeSession:
    def __init__(self):
        self.calls = []

    def get(self, url, timeout, headers):
        self.calls.append((url, timeout, headers))
        return FakeResponse()


def test_article_paths_include_all_public_languages():
    assert cache_warmer.article_paths("slug-1") == [
        "/zh/post/slug-1",
        "/en/post/slug-1",
        "/ja/post/slug-1",
        "/ko/post/slug-1",
    ]


def test_warm_paths_requests_absolute_urls():
    session = FakeSession()

    results = cache_warmer.warm_paths(
        ["/zh/post/slug-1", "/api/articles"],
        base_url="https://example.com/",
        session=session,
        delay=0,
    )

    assert [r["status"] for r in results] == [200, 200]
    assert session.calls[0][0] == "https://example.com/zh/post/slug-1"
    assert session.calls[1][0] == "https://example.com/api/articles"
    assert session.calls[0][2]["User-Agent"] == cache_warmer.USER_AGENT


def test_recent_paths_include_home_api_and_articles():
    paths = cache_warmer.recent_paths(["a", "b"])

    assert "/api/articles" in paths
    assert "/zh" in paths
    assert "/ko/post/b" in paths
