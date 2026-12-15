"""Offline tests of the real review adapter and its safety boundaries."""

import importlib
import importlib.util
import json

import pytest

from agent_fixtures import FakeResponse, FakeSession
from review_protocol import ReviewUnavailable, make_observation


def tools_module():
    assert importlib.util.find_spec("review_tools") is not None, "review_tools is not implemented"
    return importlib.import_module("review_tools")


def observation(name, argument, raw):
    key = {"fetch_url": "url", "get_site_article": "slug", "find_similar_articles": "topic"}[name]
    return make_observation(
        {"action": name, "arguments": {key: argument}, "reason": "Check public evidence"},
        raw, "obs-1", 48000,
    )


class FetchClient:
    def __init__(self, result):
        self.result = result
        self.urls = []

    def fetch(self, url):
        self.urls.append(url)
        return self.result


class RecordingCursor:
    def __init__(self, connection):
        self.connection = connection
        self.result = None

    def execute(self, sql, params):
        self.connection.queries.append((" ".join(sql.split()), params))
        self.result = self.connection.results.pop(0)
        if isinstance(self.result, BaseException):
            raise self.result

    def fetchone(self):
        return self.result

    def fetchall(self):
        return self.result

    def close(self):
        self.connection.cursor_closes += 1
        if self.connection.fail_cleanup == "cursor":
            raise RuntimeError("secret cursor failure")


class RecordingConnection:
    def __init__(self, *results, fail_cleanup=None):
        self.results = list(results)
        self.queries = []
        self.rollbacks = self.closes = self.commits = self.cursor_closes = 0
        self.fail_cleanup = fail_cleanup

    def cursor(self, **kwargs):
        return RecordingCursor(self)

    def rollback(self):
        self.rollbacks += 1
        if self.fail_cleanup == "rollback":
            raise RuntimeError("secret rollback failure")

    def close(self):
        self.closes += 1
        if self.fail_cleanup == "close":
            raise RuntimeError("secret close failure")

    def commit(self):
        self.commits += 1
        raise AssertionError("Review must never commit")


def adapter_for(connection):
    return tools_module().ReviewTools(connection_factory=lambda: connection)


def assert_closed(connection):
    assert connection.rollbacks == connection.closes == connection.cursor_closes == 1
    assert connection.commits == 0
    assert all(sql.upper().startswith(("SELECT ", "WITH ")) for sql, _ in connection.queries)


def observed_adapter(connection, slug='peer'):
    from article_history import HistorySession
    search = RecordingConnection([{'slug': slug, 'title': 'Peer', 'excerpt': 'Public summary'}])
    session = HistorySession(lambda: search)
    session.search('Frieren')
    assert_closed(search)
    session.connection_factory = lambda: connection
    return tools_module().ReviewTools(history_session=session)


def test_injected_fetch_client_runs_through_real_adapter_and_retains_text():
    client = FetchClient({"title": "Public", "text": "Verified public body", "final_url": "https://example.com/"})
    result = tools_module().ReviewTools(public_web_client=client).fetch_url("https://example.com/")
    assert result["text"] == "Verified public body"
    assert client.urls == ["https://example.com/"]
    assert observation("fetch_url", "https://example.com/", result)["scope"] == "full"


def test_search_passes_explicit_five_result_limit():
    calls = []

    class Search:
        def search(self, query, *, max_results):
            calls.append((query, max_results))
            return [{"url": "https://example.com/", "title": "Public", "snippet": "Lead"}]

    result = tools_module().ReviewTools(search_tool=Search()).search_web("anime")
    assert calls == [("anime", 5)]
    assert result[0]["snippet"] == "Lead"


def test_default_dependencies_reuse_existing_outbound_tools():
    import outbound_web
    adapter = tools_module().ReviewTools()
    assert isinstance(adapter.search_tool, outbound_web.WebSearchTool)
    assert isinstance(adapter.public_web_client, outbound_web.PublicWebClient)


@pytest.mark.parametrize("result", [
    {"text": "x" * 20000}, {"text": "body", "html_excerpt": "x" * 8000},
    {"text": "body", "truncated": True},
])
def test_fetch_conservatively_marks_shared_extractor_limits(result):
    raw = tools_module().ReviewTools(public_web_client=FetchClient(result)).fetch_url("https://example.com/")
    assert raw["truncated"] is True
    assert observation("fetch_url", "https://example.com/", raw)["scope"] == "partial"


@pytest.mark.parametrize("result", [{"text": ""}, {"text": "   "}, {}])
def test_empty_fetch_cannot_be_full(result):
    raw = tools_module().ReviewTools(public_web_client=FetchClient(result)).fetch_url("https://example.com/")
    assert observation("fetch_url", "https://example.com/", raw)["scope"] == "none"


@pytest.mark.parametrize("case", ["private", "redirect", "oversize"])
def test_fetch_inherits_public_client_network_boundaries(case):
    from outbound_web import PublicWebClient, UnsafeOutboundUrl
    responses = {
        "private": [],
        "redirect": [FakeResponse(302, {"location": "http://169.254.169.254/"}, b"")],
        "oversize": [FakeResponse(200, {"content-type": "text/html"}, b"x" * 65)],
    }[case]
    session = FakeSession(responses)
    client = PublicWebClient(session=session, resolver=lambda _: ["93.184.216.34"], max_bytes=64)
    adapter = tools_module().ReviewTools(public_web_client=client)
    with pytest.raises(UnsafeOutboundUrl if case != "oversize" else ValueError):
        adapter.fetch_url("http://127.0.0.1/" if case == "private" else "https://example.com/")
    assert session.responses == []


def test_open_connection_is_independent_readonly_and_timeout_bounded(monkeypatch):
    import psycopg2
    calls = []
    connection = RecordingConnection()
    monkeypatch.setattr(psycopg2, "connect", lambda *args, **kwargs: calls.append((args, kwargs)) or connection)
    assert tools_module().open_review_connection("test-only-dsn") is connection
    assert calls == [(("test-only-dsn",), {
        "connect_timeout": 5,
        "options": "-c default_transaction_read_only=on -c statement_timeout=3000 -c lock_timeout=1000",
    })]


def test_default_factory_uses_database_dsn_without_shared_pool(monkeypatch):
    import database
    module = tools_module()
    connection = RecordingConnection([])
    calls = []
    monkeypatch.setattr(database, "DATABASE_URL", "test-only-dsn")
    monkeypatch.setattr(database, "get_connection", lambda: pytest.fail("shared pool used"))
    monkeypatch.setattr(module, "open_review_connection", lambda dsn: calls.append(dsn) or connection)
    assert module.ReviewTools().find_similar_articles("Frieren") == []
    assert calls == ["test-only-dsn"]
    assert_closed(connection)


def test_similar_query_is_parameterized_bounded_and_summary_only():
    topic = "x' OR 1=1; --"
    connection = RecordingConnection([{"slug": "peer", "title": "Peer", "excerpt": None}])
    assert adapter_for(connection).find_similar_articles(topic) == [{"slug": "peer", "title": "Peer"}]
    sql, params = connection.queries[0]
    assert topic not in sql
    assert 'query_terms' in sql and params[-1] == 5
    assert "status = 'published'" in sql and "LIMIT %s" in sql
    assert "translations::text" not in sql and 'html_content' not in sql and 'a.content' not in sql
    assert 'a.title' in sql and 'a.excerpt' in sql and 'a.meta_description' in sql
    assert_closed(connection)


def test_empty_similarity_result_is_not_an_error():
    connection = RecordingConnection([])
    assert adapter_for(connection).find_similar_articles("missing") == []
    assert_closed(connection)


@pytest.mark.parametrize("status,expected", [(None, "not_found"), ({"status": "draft"}, "not_public"),
                                             ({"status": "review"}, "not_public")])
def test_missing_and_nonpublic_article_only_reads_status(status, expected):
    connection = RecordingConnection(status)
    assert observed_adapter(connection, 'slug').get_site_article("slug") == {"status": expected, "result": None}
    assert len(connection.queries) == 1
    assert connection.queries[0] == ("SELECT status, updated_at FROM articles WHERE slug = %s", ("slug",))
    assert_closed(connection)


def test_published_article_is_filtered_again_to_prevent_visibility_race():
    slug = "x' OR 1=1; --"
    connection = RecordingConnection({"status": "published"}, None, {'status': 'draft'})
    result = observed_adapter(connection, slug).get_site_article(slug)
    assert result == {"status": "not_public", "result": None}
    sql, params = connection.queries[1]
    assert "status = 'published'" in sql and "slug = %s" in sql
    assert slug not in sql and params == ('en', 'en', slug, None)
    assert_closed(connection)


def test_article_preserves_bounded_selected_public_body_and_filters_metadata():
    article = {
        "slug": "peer", "title": "Peer", "content": "完整正文" * 100, "excerpt": None,
        "meta_description": None, "quality_audit": "SECRET", "user_id": "SECRET",
        "translations": {"en": {"title": "English", "html_content": "<p>Full body</p>",
                                  "meta_description": None, "quality_audit": "SECRET", "seo_reviewed": True}},
    }
    article.update(content_length=len(article['content']), updated_at=None)
    connection = RecordingConnection({"status": "published"}, article)
    raw = observed_adapter(connection).get_site_article("peer")
    assert raw["content"] == article["content"]
    assert 'translations' not in raw
    assert "SECRET" not in json.dumps(raw)
    assert 'meta_description' not in raw
    assert observation("get_site_article", "peer", raw)["scope"] == "full"
    sql = connection.queries[1][0]
    assert "SELECT *" not in sql
    for field in ("quality_audit", "user_id", "views", "created_at"):
        assert field not in sql
    assert 'LEFT(' in sql and 'CHAR_LENGTH(' in sql
    assert_closed(connection)


def test_sql_selected_localized_body_is_public_evidence_not_all_translations():
    connection = RecordingConnection({"status": "published"}, {
        "slug": "peer", "title": "Peer", "content": '<p>全文</p>', 'content_length': 9,
        "translations": {"ja": {"html": "<p>全文</p>", "title": None, "excerpt": None}},
    })
    raw = observed_adapter(connection).get_site_article("peer")
    assert raw['content'] == '<p>全文</p>' and 'translations' not in raw
    assert observation("get_site_article", "peer", raw)["scope"] == "full"
    assert_closed(connection)


@pytest.mark.parametrize("operation", ["find_similar_articles", "get_site_article"])
def test_database_errors_are_identifiable_not_empty_and_observations_hide_dsn(operation):
    secret = "postgres://user:password@secret-host/database"
    connection = RecordingConnection(RuntimeError(secret))
    with pytest.raises(ReviewUnavailable) as caught:
        adapter = observed_adapter(connection) if operation == 'get_site_article' else adapter_for(connection)
        getattr(adapter, operation)("peer")
    assert secret not in str(caught.value)
    record = observation(operation, "peer", caught.value)
    assert record["status"] == "error" and secret not in json.dumps(record)
    assert_closed(connection)


@pytest.mark.parametrize("failure", ["cursor", "rollback", "close"])
def test_cleanup_errors_do_not_skip_remaining_cleanup_or_leak_secrets(failure):
    connection = RecordingConnection([], fail_cleanup=failure)
    with pytest.raises(ReviewUnavailable, match="unavailable") as caught:
        adapter_for(connection).find_similar_articles("Frieren")
    assert "secret" not in str(caught.value)
    assert_closed(connection)


def test_connection_failure_is_sanitized_without_retry():
    calls = []

    def factory():
        calls.append(1)
        raise RuntimeError("postgres://user:password@secret-host/database")

    with pytest.raises(ReviewUnavailable, match="unavailable") as caught:
        tools_module().ReviewTools(connection_factory=factory).find_similar_articles("Frieren")
    assert calls == [1]
    assert "password" not in str(caught.value)
