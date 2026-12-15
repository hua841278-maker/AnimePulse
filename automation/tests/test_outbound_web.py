"""Offline contract tests for the public-only research web tools."""

import importlib
import importlib.util
import io
import gzip
import socket
import ssl

import pytest

from agent_fixtures import FakeResponse, FakeSession


PUBLIC_IP = "93.184.216.34"


def web_module():
    assert importlib.util.find_spec("outbound_web") is not None, "outbound_web is not implemented"
    return importlib.import_module("outbound_web")


def public_resolver(_host):
    return [PUBLIC_IP]


class ClosingResponse(FakeResponse):
    closed = False

    def close(self):
        self.closed = True


class RecordingSession(FakeSession):
    def __init__(self, responses):
        super().__init__(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return super().get(url, **kwargs)


def html_response(body=b"<title>News</title><main>Confirmed news</main>"):
    return ClosingResponse(200, {"Content-Type": "text/html; charset=utf-8"}, body)


@pytest.mark.parametrize("url", [
    "http://localhost/", "http://LOCALHOST./", "http://a.localhost/",
    "http://127.0.0.1/", "http://10.0.0.1/", "http://172.16.0.1/",
    "http://192.168.1.1/", "http://169.254.169.254/latest/meta-data/",
    "http://100.100.100.200/", "http://100.64.0.1/", "http://0.0.0.0/",
    "http://224.0.0.1/", "http://240.0.0.1/", "http://192.0.2.1/",
    "http://[::1]/", "http://[::]/", "http://[fc00::1]/",
    "http://[fe80::1]/", "http://[ff02::1]/", "http://[2001:db8::1]/",
    "http://[::ffff:127.0.0.1]/", "http://[::ffff:10.0.0.1]/",
    "file:///etc/passwd", "ftp://example.com/", "https://user:pass@example.com/",
    "https://user@example.com/", "https://example.com:22/",
    "https://example.com:abc/", "https://example.com:65536/",
    "https://example.com:/", "https:///missing", "https://example.com\\@localhost/",
    "https://example.com/\r\nHost: localhost",
])
def test_rejects_unsafe_or_malformed_urls(url):
    web = web_module()
    with pytest.raises(web.UnsafeOutboundUrl):
        web.validate_public_url(url, resolver=public_resolver)


@pytest.mark.parametrize("addresses", [
    [PUBLIC_IP, "10.0.0.1"], [PUBLIC_IP, "::ffff:127.0.0.1"],
    [PUBLIC_IP, "169.254.169.254"], [], ["not-an-ip"],
])
def test_every_dns_address_must_be_public(addresses):
    web = web_module()
    with pytest.raises(web.UnsafeOutboundUrl):
        web.validate_public_url("https://news.example/", resolver=lambda _: addresses)


@pytest.mark.parametrize("url", [
    "http://example.com/news", "https://example.com:443/news",
    "http://example.com:80/news", "https://93.184.216.34/news",
    "https://[2606:4700:4700::1111]/news",
])
def test_accepts_public_urls(url):
    assert web_module().validate_public_url(url, resolver=public_resolver) == url


def test_resolution_failures_are_diagnostic(monkeypatch):
    web = web_module()

    def failed_lookup(*_args, **_kwargs):
        raise socket.gaierror("name not found")

    monkeypatch.setattr(web.socket, "getaddrinfo", failed_lookup)
    with pytest.raises(web.UnsafeOutboundUrl, match="DNS"):
        web.validate_public_url("https://news.example/")


def test_resolve_host_returns_unique_ipv4_and_ipv6_addresses(monkeypatch):
    web = web_module()
    monkeypatch.setattr(web.socket, "getaddrinfo", lambda *_args, **_kwargs: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, 0)),
        (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:4700:4700::1111", 0, 0, 0)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, 0)),
    ])
    assert web.resolve_host("news.example") == [PUBLIC_IP, "2606:4700:4700::1111"]


def test_redirect_to_metadata_is_rejected_before_second_request():
    web = web_module()
    response = ClosingResponse(302, {"Location": "http://169.254.169.254/"}, b"")
    session = RecordingSession([response])
    with pytest.raises(web.UnsafeOutboundUrl):
        web.PublicWebClient(session=session, resolver=public_resolver).fetch("https://example.com/")
    assert len(session.calls) == 1
    assert response.closed


def test_relative_redirect_extracts_title_and_primary_body_and_closes_responses():
    web = web_module()
    first = ClosingResponse(302, {"location": "../story#section"}, b"")
    final = html_response(b"<title>Official announcement</title><nav>Menu</nav>"
                          b"<main><article><h1>Premiere</h1><p>October 7.</p>"
                          b"<script>malicious()</script><style>hidden</style></article></main>"
                          b"<footer>Boilerplate</footer>")
    session = RecordingSession([first, final])
    resolved_hosts = []

    def resolver(host):
        resolved_hosts.append(host)
        return [PUBLIC_IP]

    result = web.PublicWebClient(session=session, resolver=resolver).fetch("https://example.com/news/start")
    assert result["final_url"] == "https://example.com/story"
    assert result["title"] == "Official announcement"
    assert result["text"] == "Premiere October 7."
    assert "malicious" not in result["html_excerpt"]
    assert "<article>" in result["html_excerpt"]
    assert resolved_hosts == ["example.com", "example.com"]
    assert first.closed and final.closed
    assert all(call[1]["allow_redirects"] is False and call[1]["stream"] is True for call in session.calls)
    assert all(0 < part <= 30 for call in session.calls for part in call[1]["timeout"])


def test_three_redirects_are_allowed_but_fourth_is_rejected():
    web = web_module()
    redirects = [ClosingResponse(302, {"location": "/hop%d" % i}, b"") for i in range(1, 5)]
    client = web.PublicWebClient(session=FakeSession(redirects[:3] + [html_response()]), resolver=public_resolver)
    assert client.fetch("https://example.com/")["final_url"] == "https://example.com/hop3"
    session = RecordingSession(redirects)
    with pytest.raises(ValueError, match="redirect"):
        web.PublicWebClient(session=session, resolver=public_resolver).fetch("https://example.com/")
    assert len(session.calls) == 4
    assert all(response.closed for response in redirects)


def test_redirect_loop_is_rejected_without_repeating_request():
    web = web_module()
    response = ClosingResponse(302, {"location": "/"}, b"")
    session = RecordingSession([response])
    with pytest.raises(ValueError, match="loop"):
        web.PublicWebClient(session=session, resolver=public_resolver).fetch("https://example.com/")
    assert len(session.calls) == 1
    assert response.closed


@pytest.mark.parametrize("status,headers,message", [
    (200, {"content-type": "application/pdf"}, "text/html"),
    (200, {}, "text/html"), (404, {}, "HTTP 404"),
    (302, {}, "Location"),
    (200, {"content-type": "text/html", "content-length": "1500001"}, "size"),
])
def test_http_content_and_declared_size_failures_close_response(status, headers, message):
    web = web_module()
    response = ClosingResponse(status, headers, b"unread")
    with pytest.raises(ValueError, match=message):
        web.PublicWebClient(session=FakeSession([response]), resolver=public_resolver).fetch("https://example.com/")
    assert response.closed


def test_stream_size_is_limited_even_with_false_content_length():
    web = web_module()
    response = ClosingResponse(200, {"content-type": "text/html", "content-length": "1"}, b"x" * 1_500_001)
    with pytest.raises(ValueError, match="size"):
        web.PublicWebClient(session=FakeSession([response]), resolver=public_resolver).fetch("https://example.com/")
    assert response.closed


def test_excerpt_and_text_are_bounded_and_shared_fixture_needs_no_close():
    web = web_module()
    response = FakeResponse(200, {"content-type": "text/html"}, b"<main>" + b"x" * 30_000 + b"</main>")
    result = web.PublicWebClient(session=FakeSession([response]), resolver=public_resolver).fetch("https://example.com/")
    assert 0 < len(result["text"]) <= 20_000
    assert 0 < len(result["html_excerpt"]) <= 8_000


def test_transport_error_is_diagnostic():
    web = web_module()

    class FailingSession:
        def get(self, *_args, **_kwargs):
            raise OSError("connection timed out")

    with pytest.raises(ValueError, match="fetch.*timed out"):
        web.PublicWebClient(session=FailingSession(), resolver=public_resolver).fetch("https://example.com/")


def test_stream_error_closes_response_and_preserves_diagnostic():
    web = web_module()

    class BrokenStream(ClosingResponse):
        def iter_content(self, chunk_size=65536):
            yield b"<main>"
            raise OSError("read timed out")

    response = BrokenStream(200, {"content-type": "text/html"}, b"")
    with pytest.raises(ValueError, match="fetch.*read timed out"):
        web.PublicWebClient(session=FakeSession([response]), resolver=public_resolver).fetch("https://example.com/")
    assert response.closed


def test_resource_close_error_has_same_diagnostic_error_type():
    web = web_module()

    class BrokenClose(ClosingResponse):
        def close(self):
            raise OSError("socket close failed")

    response = BrokenClose(200, {"content-type": "text/html"}, b"<main>News</main>")
    with pytest.raises(ValueError, match="close.*socket close failed"):
        web.PublicWebClient(session=FakeSession([response]), resolver=public_resolver).fetch("https://example.com/")


def test_each_dns_redirect_target_is_rechecked():
    web = web_module()
    response = ClosingResponse(302, {"location": "https://other.example/story"}, b"")
    session = RecordingSession([response])

    def resolver(host):
        return [PUBLIC_IP] if host == "example.com" else [PUBLIC_IP, "192.168.0.1"]

    with pytest.raises(web.UnsafeOutboundUrl):
        web.PublicWebClient(session=session, resolver=resolver).fetch("https://example.com/")
    assert len(session.calls) == 1
    assert response.closed


@pytest.mark.parametrize("scheme,port", [("http", 80), ("https", 443)])
def test_default_transport_pins_checked_ip_and_preserves_host_tls_identity(monkeypatch, scheme, port):
    web = web_module()
    pools = []
    request_options = []
    connection_targets = []
    raw = web.urllib3.response.HTTPResponse(
        body=io.BytesIO(b"<main>Safe transport</main>"), status=200,
        headers={"content-type": "text/html"}, preload_content=False,
    )

    def fake_request(pool, method, path, **kwargs):
        pools.append(pool)
        request_options.append((method, path, kwargs))
        # Exercise urllib3's real connection construction, not just our wrapper.
        pool._new_conn()._new_conn()
        return raw

    def fake_socket(address, *_args, **_kwargs):
        connection_targets.append(address)
        return object()

    monkeypatch.setattr(web.urllib3.HTTPConnectionPool, "request", fake_request)
    monkeypatch.setattr(web.urllib3.util.connection, "create_connection", fake_socket)
    dns_calls = []

    def resolver(host):
        dns_calls.append(host)
        return [PUBLIC_IP] if len(dns_calls) == 1 else ["127.0.0.1"]

    result = web.PublicWebClient(resolver=resolver).fetch(scheme + "://example.com/story?q=1")
    assert result["text"] == "Safe transport"
    assert dns_calls == ["example.com"]
    assert connection_targets == [(PUBLIC_IP, port)]
    method, target, options = request_options[0]
    assert method == "GET" and target == "/story?q=1"
    assert options["headers"]["Host"] == "example.com"
    assert options["headers"]["Accept-Encoding"] == "identity"
    assert options["decode_content"] is False
    assert options["redirect"] is False and options["retries"] is False
    assert options["preload_content"] is False
    assert 0 < options["timeout"].connect_timeout <= 30
    assert 0 < options["timeout"].read_timeout <= 30
    assert pools[0].pool is None  # pool has been closed
    assert raw.closed
    if scheme == "https":
        assert pools[0].conn_kw["server_hostname"] == "example.com"
        assert pools[0].assert_hostname == "example.com"
        assert pools[0].cert_reqs in (ssl.CERT_REQUIRED, "CERT_REQUIRED")
        assert pools[0].ca_certs


@pytest.mark.parametrize("encoding", ["gzip", "deflate", "br", "identity, gzip"])
def test_nonidentity_encoding_is_rejected_before_body_is_read(encoding):
    web = web_module()

    class UnreadCompressedResponse(ClosingResponse):
        def iter_content(self, chunk_size=65536):
            pytest.fail("compressed response must not be read")

    response = UnreadCompressedResponse(200, {
        "content-type": "text/html", "content-encoding": encoding,
    }, b"")
    with pytest.raises(ValueError, match="Content-Encoding"):
        web.PublicWebClient(session=FakeSession([response]), resolver=public_resolver).fetch("https://example.com/")
    assert response.closed


def test_default_transport_rejects_server_ignoring_identity_without_decompressing(monkeypatch):
    web = web_module()
    _clock, timers = install_clock_and_timers(web, monkeypatch)
    raw = web.urllib3.response.HTTPResponse(
        body=io.BytesIO(gzip.compress(b"x" * 2_000_000)), status=200,
        headers={"content-type": "text/html", "content-encoding": "gzip"},
        preload_content=False,
    )
    pools = []

    def fake_request(pool, *_args, **kwargs):
        pools.append(pool)
        return raw

    monkeypatch.setattr(web.urllib3.HTTPConnectionPool, "request", fake_request)
    with pytest.raises(ValueError, match="Content-Encoding"):
        web.PublicWebClient(resolver=public_resolver).fetch("https://example.com/")
    assert raw._decoder is None and len(raw._decoded_buffer) == 0
    assert raw.closed and pools[0].pool is None
    assert timers and all(timer.cancelled for timer in timers)


def test_repeated_content_encoding_cannot_hide_compression():
    web = web_module()
    headers = web.urllib3._collections.HTTPHeaderDict()
    headers.add("Content-Type", "text/html")
    headers.add("Content-Encoding", "gzip")
    headers.add("Content-Encoding", "identity")
    response = ClosingResponse(200, headers, b"<main>Not actually plain HTML</main>")
    with pytest.raises(ValueError, match="Content-Encoding"):
        web.PublicWebClient(session=FakeSession([response]), resolver=public_resolver).fetch("https://example.com/")
    assert response.closed


def install_clock_and_timers(web, monkeypatch):
    assert hasattr(web, "time"), "absolute fetch deadline is not implemented"

    class Clock:
        seconds = 0.0

        def monotonic(self):
            return self.seconds

    clock = Clock()
    timers = []

    class Timer:
        def __init__(self, interval, callback):
            self.interval = interval
            self.callback = callback
            self.cancelled = False
            timers.append(self)

        def start(self):
            pass

        def cancel(self):
            self.cancelled = True

        def fire(self):
            self.callback()

    monkeypatch.setattr(web.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(web.threading, "Timer", Timer)
    return clock, timers


@pytest.mark.parametrize("advance,expected_reads", [(31, 1), (11, 3)])
def test_single_read1_and_drip_body_enforce_shared_absolute_deadline(monkeypatch, advance, expected_reads):
    web = web_module()
    clock, timers = install_clock_and_timers(web, monkeypatch)

    class DripResponse:
        status = 200
        headers = {"content-type": "text/html"}
        reads = 0
        closed = False

        def read1(self, amount, decode_content=None):
            assert decode_content is False
            self.reads += 1
            clock.seconds += advance
            return b"x"

        def close(self):
            self.closed = True

        def release_conn(self):
            pass

    raw = DripResponse()
    pools = []

    def request(pool, *_args, **_kwargs):
        pools.append(pool)
        return raw

    monkeypatch.setattr(web.urllib3.HTTPConnectionPool, "request", request)
    with pytest.raises(ValueError, match="deadline"):
        web.PublicWebClient(resolver=public_resolver).fetch("https://example.com/")
    assert raw.reads == expected_reads and raw.closed
    assert pools[0].pool is None
    assert len(timers) == 1 and all(timer.cancelled for timer in timers)


def test_expired_deadline_is_checked_before_any_body_read(monkeypatch):
    web = web_module()
    clock, timers = install_clock_and_timers(web, monkeypatch)
    raw = web.urllib3.response.HTTPResponse(
        body=io.BytesIO(b"<main>Unread</main>"), status=200,
        headers={"content-type": "text/html"}, preload_content=False,
    )
    calls = []
    monkeypatch.setattr(raw, "read1", lambda *_args, **_kwargs: calls.append("read"))

    def request(*_args, **_kwargs):
        clock.seconds = 31
        return raw

    monkeypatch.setattr(web.urllib3.HTTPConnectionPool, "request", request)
    with pytest.raises(ValueError, match="deadline"):
        web.PublicWebClient(resolver=public_resolver).fetch("https://example.com/")
    assert not calls and raw.closed
    assert timers and all(timer.cancelled for timer in timers)


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_header_watchdog_shuts_down_connected_socket_before_response_exists(monkeypatch, scheme):
    web = web_module()
    clock, timers = install_clock_and_timers(web, monkeypatch)

    class Socket:
        shutdown_called = False
        closed = False

        def shutdown(self, how):
            assert how == socket.SHUT_RDWR
            self.shutdown_called = True

        def close(self):
            self.closed = True

    sock = Socket()
    pools = []

    def connect(connection):
        connection.sock = sock

    monkeypatch.setattr(web.urllib3.connection.HTTPConnection, "connect", connect)
    monkeypatch.setattr(web.urllib3.connection.HTTPSConnection, "connect", connect)

    def request(pool, *_args, **_kwargs):
        pools.append(pool)
        pool._new_conn().connect()  # Real local ConnectionCls must register the socket.
        clock.seconds = 31
        assert len(timers) == 1
        timers[0].fire()  # Simulate expiry while getresponse() is still waiting for headers.
        assert sock.shutdown_called and sock.closed
        raise OSError("header read interrupted by socket shutdown")

    monkeypatch.setattr(web.urllib3.HTTPConnectionPool, "request", request)
    with pytest.raises(ValueError, match="deadline"):
        web.PublicWebClient(resolver=public_resolver).fetch(scheme + "://example.com/")
    assert pools[0].pool is None and timers[0].cancelled


def test_redirects_share_deadline_and_cancel_each_hop_watchdog(monkeypatch):
    web = web_module()
    clock, timers = install_clock_and_timers(web, monkeypatch)
    first = web.urllib3.response.HTTPResponse(
        body=io.BytesIO(b""), status=302, headers={"location": "/second"}, preload_content=False,
    )
    final = web.urllib3.response.HTTPResponse(
        body=io.BytesIO(b"<main>Late</main>"), status=200,
        headers={"content-type": "text/html"}, preload_content=False,
    )
    pools = []

    def request(pool, *_args, **kwargs):
        pools.append(pool)
        if len(pools) == 1:
            clock.seconds += 20
            return first
        assert kwargs["timeout"].read_timeout <= 10
        clock.seconds += 11
        return final

    monkeypatch.setattr(web.urllib3.HTTPConnectionPool, "request", request)
    with pytest.raises(ValueError, match="deadline"):
        web.PublicWebClient(resolver=public_resolver).fetch("https://example.com/")
    assert first.closed and final.closed
    assert [timer.interval for timer in timers] == [30, 10]
    assert all(timer.cancelled for timer in timers)
    assert all(pool.pool is None for pool in pools)


def test_successful_default_fetch_cancels_watchdog(monkeypatch):
    web = web_module()
    _clock, timers = install_clock_and_timers(web, monkeypatch)
    raw = web.urllib3.response.HTTPResponse(
        body=io.BytesIO(b"<main>News</main>"), status=200,
        headers={"content-type": "text/html"}, preload_content=False,
    )
    monkeypatch.setattr(web.urllib3.HTTPConnectionPool, "request", lambda *_args, **_kwargs: raw)
    assert web.PublicWebClient(resolver=public_resolver).fetch("https://example.com/")["text"] == "News"
    assert raw.closed and len(timers) == 1 and timers[0].cancelled


def test_default_request_failure_cancels_watchdog_and_closes_pool(monkeypatch):
    web = web_module()
    _clock, timers = install_clock_and_timers(web, monkeypatch)
    pools = []

    def request(pool, *_args, **_kwargs):
        pools.append(pool)
        raise OSError("connection failed")

    monkeypatch.setattr(web.urllib3.HTTPConnectionPool, "request", request)
    with pytest.raises(ValueError, match="connection failed"):
        web.PublicWebClient(resolver=public_resolver).fetch("https://example.com/")
    assert pools[0].pool is None and len(timers) == 1 and timers[0].cancelled


def test_search_adapter_maps_results_and_closes_ddgs(monkeypatch):
    web = web_module()
    calls = []

    class SearchSession:
        def __init__(self, *, timeout):
            self.timeout = timeout

        def text(self, query, **kwargs):
            calls.append((query, kwargs))
            return [
                {"title": "Official", "href": "https://example.com/", "body": "Announcement"},
                {"title": "No URL", "body": "Skip"},
            ]

        def close(self):
            calls.append("closed")

    monkeypatch.setenv("EDITORIAL_SEARCH_BACKENDS", "duckduckgo")
    monkeypatch.setattr(web, "DDGS", SearchSession)
    monkeypatch.setattr(web.WebSearchTool, "_cooldowns", {})
    monkeypatch.setattr(web.WebSearchTool, "_rotation", 0)
    assert web.WebSearchTool().search("anime premiere", max_results=2) == [
        {"title": "Official", "url": "https://example.com/", "snippet": "Announcement"}
    ]
    assert calls == [
        ("anime premiere", {"backend": "duckduckgo", "region": "us-en", "safesearch": "moderate", "max_results": 2}),
        "closed",
    ]


def test_image_fetch_returns_raster_bytes_after_checked_redirect():
    web = web_module()
    first = ClosingResponse(302, {'location': '/cover.png'}, b'')
    final = ClosingResponse(200, {'content-type': 'image/png'}, b'png bytes')
    session = RecordingSession([first, final])
    result = web.PublicWebClient(session=session, resolver=public_resolver).fetch_image('https://example.com/start')
    assert result == {'final_url': 'https://example.com/cover.png', 'content_type': 'image/png', 'body': b'png bytes'}
    assert first.closed and final.closed
    assert all(call[1]['headers']['Accept-Encoding'] == 'identity' for call in session.calls)


@pytest.mark.parametrize('headers,body,message', [
    ({'content-type': 'text/html'}, b'html', 'raster'),
    ({'content-type': 'image/svg+xml'}, b'svg', 'raster'),
    ({'content-type': 'image/png', 'content-length': '11'}, b'x', 'size'),
    ({'content-type': 'image/png'}, b'x' * 11, 'size'),
])
def test_image_fetch_type_and_size_limits(headers, body, message):
    web = web_module()
    response = ClosingResponse(200, headers, body)
    with pytest.raises(ValueError, match=message):
        web.PublicWebClient(session=FakeSession([response]), resolver=public_resolver, max_bytes=10).fetch_image('https://example.com/cover')
    assert response.closed


def test_image_fetch_uses_same_absolute_deadline(monkeypatch):
    web = web_module()
    clock, _timers = install_clock_and_timers(web, monkeypatch)
    class SlowImage(ClosingResponse):
        def iter_content(self, chunk_size=65536):
            clock.seconds = 31
            yield b'x'
    response = SlowImage(200, {'content-type': 'image/png'}, b'')
    with pytest.raises(ValueError, match='deadline'):
        web.PublicWebClient(session=FakeSession([response]), resolver=public_resolver).fetch_image('https://example.com/cover.png')
    assert response.closed


def test_image_fetch_default_transport_requests_raster_content(monkeypatch):
    web = web_module()
    _clock, _timers = install_clock_and_timers(web, monkeypatch)
    raw = web.urllib3.response.HTTPResponse(body=io.BytesIO(b'png'), status=200,
        headers={'content-type': 'image/png'}, preload_content=False)
    options = []
    def request(_pool, *_args, **kwargs):
        options.append(kwargs)
        return raw
    monkeypatch.setattr(web.urllib3.HTTPConnectionPool, 'request', request)
    assert web.PublicWebClient(resolver=public_resolver).fetch_image('https://example.com/cover.png')['body'] == b'png'
    assert 'image/png' in options[0]['headers']['Accept']
    assert raw.closed
