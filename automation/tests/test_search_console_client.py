import json

import pytest

from search_console_client import (
    SearchConsoleClient, SearchConsoleConfigurationError,
    SearchConsoleNotConfigured, SearchConsolePermissionError,
    SearchConsoleProtocolError, SearchConsoleRequestError,
)


RESULT = {"inspectionResult": {"indexStatusResult": {
    "verdict": "PASS", "coverageState": "Submitted and indexed",
    "robotsTxtState": "ALLOWED", "indexingState": "INDEXING_ALLOWED",
    "pageFetchState": "SUCCESSFUL", "googleCanonical": "https://example.com/a/",
    "userCanonical": "https://example.com/a/", "lastCrawlTime": "2026-09-30T01:00:00Z",
}}}


class Credentials:
    token = None
    valid = False

    def __init__(self):
        self.refreshes = 0

    def refresh(self, request):
        self.refreshes += 1
        self.token = "fake-token"
        self.valid = True


class Response:
    def __init__(self, code=200, payload=None, headers=None):
        self.status_code = code
        self.payload = RESULT if payload is None else payload
        self.headers = headers or {}

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


class Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


def client(responses, sleep=None):
    session, credentials = Session(responses), Credentials()
    return SearchConsoleClient("sc-domain:example.com", credentials, session=session,
                               sleep=sleep or (lambda _: None)), session, credentials


def test_fixed_endpoint_scoped_payload_and_refreshed_bearer():
    api, session, credentials = client([Response()])
    assert api.inspect_url("https://example.com/a/") == RESULT["inspectionResult"]["indexStatusResult"]
    assert credentials.refreshes == 1
    url, kwargs = session.calls[0]
    assert url == "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect"
    assert kwargs["timeout"] == 30
    assert kwargs["headers"] == {"Authorization": "Bearer fake-token", "Content-Type": "application/json"}
    assert kwargs["json"] == {"inspectionUrl": "https://example.com/a/",
                              "siteUrl": "sc-domain:example.com", "languageCode": "en-US"}


@pytest.mark.parametrize("property_url", ["https://example.com/", "http://example.com/sub/",
                                            "https://example.com/a%20b/", "sc-domain:example.com",
                                            "https://[2001:db8::1]/",
                                            "http://[::ffff:192.0.2.1]:8080/a%20b/"])
def test_supported_property_shapes(property_url):
    SearchConsoleClient(property_url, Credentials(), session=Session([]))


@pytest.mark.parametrize("property_url", ["https://example.com", "ftp://example.com/",
                                            "sc-domain:", "sc-domain:example.com/path",
                                            "https://user@example.com/", "https://example.com/?q=1",
                                            "https://example.com:bad/", "https://example.com:99999/",
                                            "https://[broken/", "sc-domain:example..com",
                                            "sc-domain:.example.com", "sc-domain:example.com.",
                                            "https://example..com/", "https://.example.com/",
                                            "https://example.com./",
                                            "https://exa mple.com/", "https://example.com/ bad/",
                                            "https://example.com/\tbad/", "sc-domain:exa\nmple.com"])
def test_malformed_property_is_configuration_error(property_url):
    with pytest.raises(SearchConsoleConfigurationError):
        SearchConsoleClient(property_url, Credentials(), session=Session([]))


def test_missing_environment_skips_before_loading_credentials(monkeypatch):
    import google.oauth2.service_account
    monkeypatch.setattr(google.oauth2.service_account.Credentials, "from_service_account_file",
                        lambda *a, **k: pytest.fail("credentials must not load"))
    with pytest.raises(SearchConsoleNotConfigured):
        SearchConsoleClient.from_environment(environ={})


def test_configured_environment_uses_readonly_scope_and_surfaces_bad_credential(monkeypatch):
    import google.oauth2.service_account
    captured = []
    monkeypatch.setattr(google.oauth2.service_account.Credentials, "from_service_account_file",
                        lambda path, scopes: captured.append((path, scopes)) or Credentials())
    api = SearchConsoleClient.from_environment(environ={
        "GOOGLE_APPLICATION_CREDENTIALS": "fake-service-account.json",
        "SEARCH_CONSOLE_SITE_URL": "https://example.com/"}, session=Session([]))
    assert api.site_url == "https://example.com/"
    assert captured == [("fake-service-account.json",
                         ["https://www.googleapis.com/auth/webmasters.readonly"])]
    monkeypatch.setattr(google.oauth2.service_account.Credentials, "from_service_account_file",
                        lambda *a, **k: (_ for _ in ()).throw(ValueError("private-key-secret")))
    with pytest.raises(SearchConsoleConfigurationError, match="credentials") as exc:
        SearchConsoleClient.from_environment(environ={
            "GOOGLE_APPLICATION_CREDENTIALS": "fake-service-account.json",
            "SEARCH_CONSOLE_SITE_URL": "sc-domain:example.com"})
    assert "private-key-secret" not in str(exc.value)


def test_malformed_configured_property_rejected_before_credential_load(monkeypatch):
    import google.oauth2.service_account
    monkeypatch.setattr(google.oauth2.service_account.Credentials, "from_service_account_file",
                        lambda *a, **k: pytest.fail("credentials must not load"))
    with pytest.raises(SearchConsoleConfigurationError):
        SearchConsoleClient.from_environment(environ={
            "GOOGLE_APPLICATION_CREDENTIALS": "fake-service-account.json",
            "SEARCH_CONSOLE_SITE_URL": "sc-domain:example..com"})


@pytest.mark.parametrize("code,error", [(401, SearchConsolePermissionError),
                                        (403, SearchConsolePermissionError),
                                        (400, SearchConsoleRequestError)])
def test_nonretryable_http_errors(code, error):
    api, session, _ = client([Response(code, {"error": "secret"})])
    with pytest.raises(error) as exc:
        api.inspect_url("https://example.com/a/")
    assert len(session.calls) == 1 and "secret" not in str(exc.value)


def test_429_honors_retry_after_and_5xx_has_two_bounded_retries():
    slept = []
    api, session, _ = client([Response(429, headers={"Retry-After": "2"}),
                              Response(503), Response()], slept.append)
    assert api.inspect_url("https://example.com/a/") == RESULT["inspectionResult"]["indexStatusResult"]
    assert len(session.calls) == 3 and slept == [2, 2]


def test_retry_after_too_long_fails_without_early_retry():
    slept = []
    api, session, _ = client([Response(429, headers={"Retry-After": "9999"})], slept.append)
    with pytest.raises(SearchConsoleRequestError, match="Retry-After"):
        api.inspect_url("https://example.com/a/")
    assert len(session.calls) == 1 and not slept


@pytest.mark.parametrize("retry_after", ["NaN", "Infinity", "-Infinity"])
def test_nonfinite_retry_after_is_rejected_without_early_retry(retry_after):
    slept = []
    api, session, _ = client([Response(429, headers={"Retry-After": retry_after})], slept.append)
    with pytest.raises(SearchConsoleRequestError, match="Retry-After"):
        api.inspect_url("https://example.com/a/")
    assert len(session.calls) == 1 and not slept


@pytest.mark.parametrize("payload", [{}, {"inspectionResult": {}},
                                     {"inspectionResult": {"indexStatusResult": []}},
                                     ValueError("bad json")])
def test_malformed_provider_response_is_protocol_error(payload):
    api, _, _ = client([Response(payload=payload)])
    with pytest.raises(SearchConsoleProtocolError):
        api.inspect_url("https://example.com/a/")


def test_exhausted_server_retries_raise_safe_error():
    api, session, _ = client([Response(500), Response(502), Response(503)])
    with pytest.raises(SearchConsoleRequestError, match="503"):
        api.inspect_url("https://example.com/a/")
    assert len(session.calls) == 3
