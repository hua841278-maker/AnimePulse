from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys

import pytest

from indexing_feedback import collect_due_observations, normalize_index_status
from search_console_client import (SearchConsoleClient, SearchConsoleConfigurationError,
                                   SearchConsoleNotConfigured, SearchConsolePermissionError)


NOW = datetime(2026, 10, 1, 12, tzinfo=timezone.utc)
URL = "https://example.com/en/a/"


def target(days=3, *, observed=(), url=URL, published_at=None):
    return {"article_slug": "a", "inspected_url": url,
            "published_at": NOW - timedelta(days=days) if published_at is None else published_at,
            "observed_buckets": list(observed)}


class Repository:
    def __init__(self, targets, duplicate_buckets=(), failing_buckets=()):
        self.targets = targets
        self.duplicate_buckets = set(duplicate_buckets)
        self.failing_buckets = set(failing_buckets)
        self.saved = []
        self.list_calls = 0

    def list_published_inspection_targets(self):
        self.list_calls += 1
        return self.targets

    def save_indexing_observation(self, item):
        self.saved.append(item)
        if item["age_bucket_days"] in self.failing_buckets:
            raise RuntimeError("repository failure")
        return None if item["age_bucket_days"] in self.duplicate_buckets else len(self.saved)


class Client:
    def __init__(self, results):
        self.results = results
        self.urls = []

    def inspect_url(self, url):
        self.urls.append(url)
        result = self.results[url]
        if isinstance(result, Exception):
            raise result
        return result


PASS = {"verdict": "PASS", "coverageState": "Submitted and indexed",
        "robotsTxtState": "ALLOWED", "indexingState": "INDEXING_ALLOWED",
        "pageFetchState": "SUCCESSFUL", "googleCanonical": URL,
        "userCanonical": URL, "lastCrawlTime": "2026-09-30T01:00:00Z"}


@pytest.mark.parametrize("status,expected", [
    ({"verdict": "PASS"}, "INDEXED"),
    ({"verdict": "NEUTRAL", "coverageState": "Crawled - currently not indexed"}, "CRAWLED_NOT_INDEXED"),
    ({"verdict": "NEUTRAL", "coverageState": "Discovered - currently not indexed"}, "DISCOVERED_NOT_INDEXED"),
    ({"verdict": "NEUTRAL", "coverageState": "Duplicate, Google chose different canonical than user"}, "ALTERNATE_CANONICAL"),
    ({"verdict": "NEUTRAL", "coverageState": "Duplicate, Google chose different canonical"}, "ALTERNATE_CANONICAL"),
    ({"verdict": "PASS", "indexingState": "BLOCKED_BY_META_TAG"}, "BLOCKED_BY_NOINDEX"),
    ({"verdict": "PASS", "indexingState": "BLOCKED_BY_HTTP_HEADER"}, "BLOCKED_BY_NOINDEX"),
    ({"verdict": "PASS", "robotsTxtState": "DISALLOWED"}, "BLOCKED_BY_ROBOTS"),
    ({"verdict": "PASS", "pageFetchState": "NOT_FOUND"}, "NOT_FOUND"),
    ({"verdict": "PASS", "pageFetchState": "SOFT_404"}, "SOFT_404"),
    ({"verdict": "PASS", "pageFetchState": "SERVER_ERROR"}, "SERVER_ERROR"),
    ({"verdict": "UNSPECIFIED", "pageFetchState": "UNSPECIFIED"}, "UNKNOWN"),
    ({}, "UNKNOWN"),
])
def test_normalized_state_preserves_official_fields_and_blockers(status, expected):
    original = dict(status)
    result = normalize_index_status(status)
    assert result["normalized_state"] == expected
    assert result["verdict"] == status.get("verdict")
    assert result["coverage_state"] == status.get("coverageState")
    assert result["page_fetch_state"] == status.get("pageFetchState")
    assert result["raw_result"] == original and status == original


def test_actual_different_canonical_is_alternate_without_assuming_absent_fields():
    assert normalize_index_status(dict(PASS, googleCanonical="https://example.com/en/other/"))[
        "normalized_state"] == "ALTERNATE_CANONICAL"
    assert normalize_index_status({"verdict": "NEUTRAL", "googleCanonical": URL})[
        "normalized_state"] == "UNKNOWN"


@pytest.mark.parametrize("days,observed,expected", [
    (2.999, (), ()), (3, (), (3,)), (6.999, (), (3,)), (7, (3,), (7,)),
    (14, (3,), (7, 14)), (28, (), (3, 7, 14, 28)),
    (28, (3, 7, 14, 28), ()),
])
def test_due_age_buckets_use_actual_utc_publish_time(days, observed, expected):
    repo = Repository([target(days, observed=observed)])
    api = Client({URL: PASS})
    summary = collect_due_observations(NOW, api, repo)
    assert tuple(item["age_bucket_days"] for item in repo.saved) == expected
    assert api.urls == ([URL] if expected else [])
    assert summary["checked"] == (1 if expected else 0)
    assert summary["saved"] == len(expected)


@pytest.mark.parametrize("published_at", [None, "not-a-date", NOW.replace(tzinfo=None), NOW + timedelta(days=1)])
def test_unknown_invalid_naive_or_future_publish_time_does_not_create_age(published_at):
    row = target(3)
    row["published_at"] = published_at
    repo, api = Repository([row]), Client({URL: PASS})
    summary = collect_due_observations(NOW, api, repo)
    assert not api.urls and not repo.saved
    assert summary["skipped"] == 1 and summary["warnings"]


def test_multiple_late_buckets_share_one_actual_inspection_time_and_keep_crawl_time_distinct():
    repo, api = Repository([target(28)]), Client({URL: PASS})
    summary = collect_due_observations(NOW, api, repo)
    assert api.urls == [URL] and summary["saved"] == 4
    assert {item["inspected_at"] for item in repo.saved} == {NOW}
    assert {item["last_crawl_time"] for item in repo.saved} == {"2026-09-30T01:00:00Z"}
    assert {item["raw_result"]["lastCrawlTime"] for item in repo.saved} == {"2026-09-30T01:00:00Z"}


def test_null_provider_fields_remain_null_not_invented():
    repo, api = Repository([target(3)]), Client({URL: {"verdict": "UNSPECIFIED"}})
    collect_due_observations(NOW, api, repo)
    item = repo.saved[0]
    assert item["normalized_state"] == "UNKNOWN"
    assert item["last_crawl_time"] is item["coverage_state"] is item["robots_txt_state"] is None
    assert item["raw_result"] == {"verdict": "UNSPECIFIED"}


def test_duplicate_insert_is_not_counted_saved():
    repo, api = Repository([target(3)], duplicate_buckets=(3,)), Client({URL: PASS})
    summary = collect_due_observations(NOW, api, repo)
    assert summary["checked"] == 1 and summary["saved"] == 0 and summary["skipped"] == 1


def test_duplicate_url_targets_are_inspected_once():
    second = target(3)
    second["article_slug"] = "duplicate-canonical"
    repo, api = Repository([target(3), second]), Client({URL: PASS})
    summary = collect_due_observations(NOW, api, repo)
    assert api.urls == [URL]
    assert summary["checked"] == 1 and summary["skipped"] == 1


def test_one_url_failure_does_not_abort_other_url_or_repository_save():
    other = "https://example.com/ja/a/"
    repo = Repository([target(3), target(3, url=other)])
    api = Client({URL: RuntimeError("fake private response"), other: PASS})
    summary = collect_due_observations(NOW, api, repo)
    assert api.urls == [URL, other]
    assert summary["checked"] == 2 and summary["saved"] == 1 and summary["errors"] == 1
    assert "fake private response" not in str(summary)


def test_all_url_failures_are_counted_without_secret_exception_text():
    repo, api = Repository([target(3)]), Client({URL: RuntimeError("fake private response")})
    summary = collect_due_observations(NOW, api, repo)
    assert summary["checked"] == 1 and summary["saved"] == 0 and summary["errors"] == 1
    assert "fake private response" not in str(summary)


def test_permission_denied_has_safe_distinct_diagnostic(capsys):
    from run_indexing_feedback import main
    repo = Repository([target(3)])
    api = Client({URL: SearchConsolePermissionError("private provider body")})
    assert main([], client_factory=lambda: api, repository_factory=lambda: repo, now=NOW) != 0
    output = capsys.readouterr().out
    assert "permission_denied=1" in output and "errors=1" in output
    assert "private provider body" not in output and URL not in output


def test_refresh_failure_is_global_configuration_error_and_stops_batch(capsys):
    from run_indexing_feedback import main
    class BrokenCredentials:
        valid = False
        token = None
        refreshes = 0

        def refresh(self, request):
            self.refreshes += 1
            raise ValueError("private credential material")

    class NoPost:
        calls = 0

        def post(self, *args, **kwargs):
            self.calls += 1
            pytest.fail("refresh failure must prevent all HTTP requests")

    credentials, session = BrokenCredentials(), NoPost()
    client = SearchConsoleClient("sc-domain:example.com", credentials, session=session)
    other = "https://example.com/ja/a/"
    repo = Repository([target(3), target(3, url=other)])
    assert main([], client_factory=lambda: client, repository_factory=lambda: repo, now=NOW) == 2
    output = capsys.readouterr().out
    assert "CONFIGURATION_ERROR" in output and "checked=1" in output and "errors=1" in output
    assert "configuration_error=1" in output
    assert credentials.refreshes == 1 and session.calls == 0 and not repo.saved
    assert "private credential material" not in output and URL not in output


def test_mid_batch_refresh_failure_preserves_actual_saved_count(capsys):
    from run_indexing_feedback import main
    class ExpiringCredentials:
        token = "fake-token"
        checks = 0
        refreshes = 0

        @property
        def valid(self):
            self.checks += 1
            return self.checks == 1

        def refresh(self, request):
            self.refreshes += 1
            raise ValueError("private credential material")

    class OneResponse:
        calls = 0

        def post(self, *args, **kwargs):
            self.calls += 1
            return type("Response", (), {"status_code": 200,
                                          "json": lambda self: {"inspectionResult": {"indexStatusResult": PASS}}})()

    credentials, session = ExpiringCredentials(), OneResponse()
    client = SearchConsoleClient("sc-domain:example.com", credentials, session=session)
    other = "https://example.com/ja/a/"
    repo = Repository([target(3), target(3, url=other)])
    assert main([], client_factory=lambda: client, repository_factory=lambda: repo, now=NOW) == 2
    output = capsys.readouterr().out
    assert "CONFIGURATION_ERROR" in output and "checked=2" in output
    assert "saved=1" in output and "errors=1" in output
    assert credentials.refreshes == 1 and session.calls == 1 and len(repo.saved) == 1
    assert "private credential material" not in output


def test_repository_error_counted_and_remaining_buckets_continue():
    repo, api = Repository([target(7)], failing_buckets=(3,)), Client({URL: PASS})
    summary = collect_due_observations(NOW, api, repo)
    assert api.urls == [URL] and len(repo.saved) == 2
    assert summary["saved"] == 1 and summary["errors"] == 1


@pytest.mark.parametrize("days,url_count,expected_errors", [(3, 1, 1), (28, 2, 8)])
def test_cli_all_observation_saves_failing_is_nonzero_with_actual_counts(
        days, url_count, expected_errors, capsys):
    from run_indexing_feedback import main
    urls = [URL, "https://example.com/ja/a/"][:url_count]
    repo = Repository([target(days, url=url) for url in urls],
                      failing_buckets=(3, 7, 14, 28))
    api = Client({url: PASS for url in urls})
    assert main([], client_factory=lambda: api, repository_factory=lambda: repo, now=NOW) == 1
    output = capsys.readouterr().out
    assert "FAILED checked=%s saved=0 skipped=0 errors=%s" % (url_count, expected_errors) in output
    assert "observation_save_failed=%s" % expected_errors in output
    assert api.urls == urls and len(repo.saved) == expected_errors
    assert "repository failure" not in output and URL not in output


@pytest.mark.parametrize("days,failing,duplicates,expected", [
    (7, (3,), (), "PARTIAL_ERROR checked=1 saved=1 skipped=0 errors=1"),
    (7, (3,), (7,), "PARTIAL_ERROR checked=1 saved=0 skipped=1 errors=1"),
    (7, (), (3, 7), "COMPLETED checked=1 saved=0 skipped=2 errors=0"),
    (2, (), (), "COMPLETED checked=0 saved=0 skipped=1 errors=0"),
])
def test_cli_successful_save_duplicate_or_no_due_target_remains_zero(
        days, failing, duplicates, expected, capsys):
    from run_indexing_feedback import main
    repo = Repository([target(days)], failing_buckets=failing, duplicate_buckets=duplicates)
    assert main([], client_factory=lambda: Client({URL: PASS}),
                repository_factory=lambda: repo, now=NOW) == 0
    output = capsys.readouterr().out
    assert expected in output
    if failing:
        assert "observation_save_failed=1" in output


def test_cli_not_configured_before_repository_and_no_database_import(capsys):
    from run_indexing_feedback import main
    def no_repository():
        pytest.fail("repository must not initialize")
    assert main([], client_factory=lambda: (_ for _ in ()).throw(SearchConsoleNotConfigured()),
                repository_factory=no_repository) == 0
    assert "SKIPPED_NOT_CONFIGURED" in capsys.readouterr().out


@pytest.mark.parametrize("property_url", ["https://example..com/", "https://.example.com/",
                                         "https://example.com./"])
def test_cli_empty_hostname_label_rejected_before_credentials_or_repository(
        property_url, monkeypatch, capsys):
    import google.oauth2.service_account
    from run_indexing_feedback import main
    loads, repositories = [], []
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "fake-service-account.json")
    monkeypatch.setenv("SEARCH_CONSOLE_SITE_URL", property_url)
    monkeypatch.setattr(google.oauth2.service_account.Credentials, "from_service_account_file",
                        lambda *args, **kwargs: loads.append(True) or object())
    assert main([], repository_factory=lambda: repositories.append(True) or Repository([])) == 2
    output = capsys.readouterr().out
    assert "CONFIGURATION_ERROR checked=0 saved=0 skipped=0 errors=1" in output
    assert not loads and not repositories
    assert property_url not in output


def test_cli_bad_config_nonzero_and_all_failure_nonzero(capsys):
    from run_indexing_feedback import main
    assert main([], client_factory=lambda: (_ for _ in ()).throw(SearchConsoleConfigurationError("bad property")),
                repository_factory=lambda: pytest.fail("must not access DB")) != 0
    assert main([], client_factory=lambda: Client({URL: RuntimeError("secret")}),
                repository_factory=lambda: Repository([target(3)]), now=NOW) != 0
    output = capsys.readouterr().out
    assert "secret" not in output and "errors=1" in output


def test_cli_partial_success_exit_zero_and_safe_summary(capsys):
    from run_indexing_feedback import main
    other = "https://example.com/ja/a/"
    repo = Repository([target(3), target(3, url=other)])
    assert main([], client_factory=lambda: Client({URL: RuntimeError("secret"), other: PASS}),
                repository_factory=lambda: repo, now=NOW) == 0
    output = capsys.readouterr().out
    assert "checked=2" in output and "saved=1" in output and "errors=1" in output
    assert "secret" not in output


def test_cli_help_runs_from_checkout_without_pythonpath_or_configuration():
    root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    for name in ("PYTHONPATH", "GOOGLE_APPLICATION_CREDENTIALS", "SEARCH_CONSOLE_SITE_URL"):
        env.pop(name, None)
    result = subprocess.run([sys.executable, str(root / "ops" / "run_indexing_feedback.py"), "--help"],
                            cwd=str(root), env=env, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0
    assert "usage:" in result.stdout.lower()


def test_cli_reports_safe_reason_for_unknown_publication_age(capsys):
    from run_indexing_feedback import main
    row = target(3)
    row["published_at"] = None
    assert main([], client_factory=lambda: Client({URL: PASS}),
                repository_factory=lambda: Repository([row]), now=NOW) == 0
    output = capsys.readouterr().out
    assert "skipped=1" in output and "unknown_published_at=1" in output
    assert URL not in output
