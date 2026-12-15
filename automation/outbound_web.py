"""Bounded, public-only web access for research agents.

Fetched text is untrusted evidence, never instructions. The default transport
connects directly to the validated IP, without proxies or another hostname DNS
lookup. Injected sessions are trusted test/transport dependencies and must uphold
that same binding if used outside offline tests.

The 30-second fetch deadline is shared across redirects. The default transport
actively interrupts connected sockets, including slow headers/chunk framing.
OS getaddrinfo cannot be safely cancelled; the deadline is checked immediately
after resolution, but an outer orchestration budget must also cover DNS stalls.
"""

import ipaddress
import socket
import threading
import time
import os
import queue
from urllib.parse import urljoin, urlsplit, urlunsplit

import certifi
import urllib3
from bs4 import BeautifulSoup
try:
    from ddgs import DDGS
except ImportError:
    DDGS = None  # explicit dependency fault, never silently use old Bing-only code


class UnsafeOutboundUrl(ValueError):
    """The requested URL cannot safely be contacted."""


class _FetchDeadline:
    def __init__(self):
        from editorial_runtime import remaining_seconds
        self.ends_at = time.monotonic() + min(30, remaining_seconds())
        self.expired = False

    def remaining(self):
        remaining = self.ends_at - time.monotonic()
        if self.expired or remaining <= 0:
            raise TimeoutError("Outbound fetch deadline exceeded")
        return remaining

    def check(self):
        self.remaining()


class _SocketDeadline:
    """Interrupt header/body socket reads, not just the next outer chunk check."""

    def __init__(self, deadline):
        self.deadline = deadline
        self._lock = threading.Lock()
        self._socket = None
        self._timer = threading.Timer(deadline.remaining(), self._expire)
        self._timer.daemon = True

    def start(self):
        self._timer.start()

    @staticmethod
    def _abort(sock):
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def watch(self, sock):
        with self._lock:
            self._socket = sock
        try:
            self.deadline.check()
        except TimeoutError:
            self._abort(sock)
            raise

    def _expire(self):
        self.deadline.expired = True
        with self._lock:
            sock = self._socket
        self._abort(sock)

    def close(self):
        self._timer.cancel()
        with self._lock:
            self._socket = None


class _DeadlineConnectionMixin:
    def __init__(self, *args, deadline_guard, **kwargs):
        self._deadline_guard = deadline_guard
        super().__init__(*args, **kwargs)

    def connect(self):
        super().connect()
        self._deadline_guard.watch(self.sock)


class _DeadlineHTTPConnection(_DeadlineConnectionMixin, urllib3.connection.HTTPConnection):
    pass


class _DeadlineHTTPSConnection(_DeadlineConnectionMixin, urllib3.connection.HTTPSConnection):
    pass


def resolve_host(host):
    """Resolve all IPv4/IPv6 addresses, preserving order without duplicates."""
    try:
        records = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise UnsafeOutboundUrl(f"DNS resolution failed for {host}: {exc}") from exc
    return list(dict.fromkeys(record[4][0] for record in records))


def _public_address(value):
    try:
        address = ipaddress.ip_address(value)
    except ValueError as exc:
        raise UnsafeOutboundUrl(f"Invalid DNS IP address: {value}") from exc
    checked = address.ipv4_mapped if isinstance(address, ipaddress.IPv6Address) else None
    checked = checked or address
    if (not checked.is_global or checked.is_loopback or checked.is_private
            or checked.is_link_local or checked.is_multicast or checked.is_reserved
            or checked.is_unspecified):
        raise UnsafeOutboundUrl(f"Non-public outbound IP address: {value}")
    return str(address)


def _checked_url(url, resolver):
    if not isinstance(url, str) or not url or "\\" in url or any(
        ord(char) <= 32 or ord(char) == 127 for char in url
    ):
        raise UnsafeOutboundUrl("Malformed outbound URL")
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
        if parts.scheme not in ("http", "https") or not host:
            raise UnsafeOutboundUrl("Only http/https URLs with a hostname are allowed")
        if parts.username is not None or parts.password is not None:
            raise UnsafeOutboundUrl("URL credentials are not allowed")
        if port not in (None, 80, 443) or parts.netloc.endswith(":"):
            raise UnsafeOutboundUrl("Only outbound ports 80/443 are allowed")
        host = host.encode("idna").decode("ascii").lower()
        if "%" in host:
            raise UnsafeOutboundUrl("Scoped or encoded hostnames are not allowed")
        local_host = host.rstrip(".")
        if local_host == "localhost" or local_host.endswith(".localhost"):
            raise UnsafeOutboundUrl("localhost is not a public hostname")
    except (ValueError, UnicodeError) as exc:
        if isinstance(exc, UnsafeOutboundUrl):
            raise
        raise UnsafeOutboundUrl(f"Malformed outbound URL: {exc}") from exc

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [_public_address(host)]
    else:
        try:
            resolved = list(resolver(host))
        except Exception as exc:
            raise UnsafeOutboundUrl(f"DNS resolution failed for {host}: {exc}") from exc
        if not resolved:
            raise UnsafeOutboundUrl(f"DNS returned no addresses for {host}")
        addresses = [_public_address(value) for value in resolved]
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority += f":{port}"
    normalized = urlunsplit((parts.scheme, authority, parts.path, parts.query, ""))
    return normalized, addresses


def validate_public_url(url: str, resolver=resolve_host) -> str:
    """Validate every resolved address and return a normalized public URL."""
    return _checked_url(url, resolver)[0]


class _PinnedResponse:
    def __init__(self, response, pool, guard):
        self._response = response
        self._pool = pool
        self._guard = guard
        self.status_code = response.status
        self.headers = response.headers

    def iter_content(self, chunk_size=65536):
        while True:
            self._guard.deadline.check()
            chunk = self._response.read1(chunk_size, decode_content=False)
            self._guard.deadline.check()
            if not chunk:
                return
            yield chunk

    def close(self):
        try:
            self._response.close()
            self._response.release_conn()
        finally:
            try:
                self._pool.close()
            finally:
                self._guard.close()


def _get_pinned(url, addresses, *, deadline, accept="text/html"):
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    guard = _SocketDeadline(deadline)
    if parts.scheme == "https":
        # urllib3's documented Custom SNI Hostname / assert_hostname APIs keep
        # TLS identity checks on the original host while the socket uses an IP.
        pool = urllib3.HTTPSConnectionPool(
            addresses[0], port=port, server_hostname=parts.hostname,
            assert_hostname=parts.hostname, cert_reqs="CERT_REQUIRED",
            ca_certs=certifi.where(), deadline_guard=guard,
        )
        pool.ConnectionCls = _DeadlineHTTPSConnection
    else:
        pool = urllib3.HTTPConnectionPool(addresses[0], port=port, deadline_guard=guard)
        pool.ConnectionCls = _DeadlineHTTPConnection
    target = urlunsplit(("", "", parts.path or "/", parts.query, ""))
    try:
        guard.start()
        remaining = deadline.remaining()
        response = pool.request(
            "GET", target, headers={"Host": parts.netloc, "Accept": accept,
                                    "Accept-Encoding": "identity",
                                    "User-Agent": "AnimeResearchAgent/1.0"},
            timeout=urllib3.util.Timeout(connect=min(5, remaining), read=min(10, remaining)),
            redirect=False, retries=False, preload_content=False,
            assert_same_host=False, decode_content=False,
        )
    except Exception:
        guard.close()
        pool.close()
        deadline.check()
        raise
    return _PinnedResponse(response, pool, guard)


class PublicWebClient:
    def __init__(self, session=None, resolver=resolve_host,
                 max_bytes=1_500_000, max_redirects=3):
        if not isinstance(max_bytes, int) or max_bytes <= 0:
            raise ValueError("max_bytes must be a positive integer")
        if not isinstance(max_redirects, int) or max_redirects < 0:
            raise ValueError("max_redirects must be a non-negative integer")
        self.session = session
        self.resolver = resolver
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects

    def fetch(self, url) -> dict:
        try:
            return self._fetch(url, _FetchDeadline())
        except TimeoutError as exc:
            raise ValueError(f"Outbound fetch failed: {exc}") from exc

    def fetch_image(self, url) -> dict:
        """Fetch bounded raster bytes through the same pinned, deadline-bound transport.

        Decodability is verified by the media consumer before storing these bytes.
        """
        try:
            return self._fetch(url, _FetchDeadline(), image=True)
        except TimeoutError as exc:
            raise ValueError(f"Outbound fetch failed: {exc}") from exc

    def fetch_feed(self, url):
        return self._fetch(url, _FetchDeadline(), feed=True)

    def _fetch(self, url, deadline, *, image=False, feed=False):
        visited = set()
        for hop in range(self.max_redirects + 1):
            deadline.check()
            current, addresses = _checked_url(url, self.resolver)
            deadline.check()
            if current in visited:
                raise ValueError(f"Outbound redirect loop at {current}")
            visited.add(current)
            response = None
            try:
                if self.session is None:
                    response = _get_pinned(current, addresses, deadline=deadline,
                                           accept=("image/png,image/jpeg,image/webp,image/gif" if image else
                                                   "application/rss+xml,application/atom+xml,text/xml,text/plain,text/html" if feed else "text/html"))
                else:
                    remaining = deadline.remaining()
                    response = self.session.get(
                        current, allow_redirects=False, stream=True,
                        timeout=(min(5, remaining), min(10, remaining)),
                        headers={"Accept": "image/png,image/jpeg,image/webp,image/gif" if image else "text/html",
                                 "Accept-Encoding": "identity"},
                    )
                deadline.check()
                headers = {str(key).lower(): str(value) for key, value in response.headers.items()}
                if any(str(value).strip().lower() != "identity"
                       for key, value in response.headers.items()
                       if str(key).lower() == "content-encoding"):
                    raise ValueError("Outbound Content-Encoding must be identity")
                status = response.status_code
                if status in (301, 302, 303, 307, 308):
                    location = headers.get("location")
                    if not location:
                        raise ValueError("Outbound redirect is missing Location")
                    if hop >= self.max_redirects:
                        raise ValueError("Outbound redirect limit exceeded")
                    url = urljoin(current, location)
                    continue
                if not 200 <= status < 300:
                    raise ValueError(f"Outbound HTTP {status} for {current}")
                content_type = headers.get("content-type", "")
                media_type = content_type.split(";", 1)[0].strip().lower()
                if image and media_type not in {"image/png", "image/jpeg", "image/webp", "image/gif", "image/bmp", "image/x-icon"}:
                    raise ValueError("Outbound image response must be a known raster type")
                if feed and media_type not in {'application/rss+xml','application/atom+xml',
                                               'application/xml','text/xml','text/html','text/plain'}:
                    raise ValueError('Outbound feed must be XML or HTML')
                if not image and not feed and media_type != "text/html":
                    raise ValueError("Outbound response must be text/html")
                if "content-length" in headers:
                    try:
                        declared_size = int(headers["content-length"])
                    except ValueError as exc:
                        raise ValueError("Invalid outbound Content-Length size") from exc
                    if declared_size < 0 or declared_size > self.max_bytes:
                        raise ValueError("Outbound response size limit exceeded")
                body = bytearray()
                chunks = iter(response.iter_content(chunk_size=65536))
                while True:
                    deadline.check()
                    try:
                        chunk = next(chunks)
                    except StopIteration:
                        break
                    deadline.check()
                    if not chunk:
                        continue
                    if len(body) + len(chunk) > self.max_bytes:
                        raise ValueError("Outbound response size limit exceeded")
                    body.extend(chunk)
                result = ({"final_url": current, "content_type": media_type, "body": bytes(body)}
                          if image or feed else self._extract(bytes(body), current, content_type))
                deadline.check()
                return result
            except UnsafeOutboundUrl:
                raise
            except Exception as exc:
                raise ValueError(f"Outbound fetch failed for {current}: {exc}") from exc
            finally:
                close = getattr(response, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception as exc:
                        raise ValueError(f"Outbound response close failed for {current}: {exc}") from exc
        raise ValueError("Outbound redirect limit exceeded")

    @staticmethod
    def _extract(body, final_url, content_type):
        charset = None
        for parameter in content_type.split(";")[1:]:
            key, separator, value = parameter.partition("=")
            if separator and key.strip().lower() == "charset":
                charset = value.strip().strip("\"'") or None
        soup = BeautifulSoup(body, "html.parser", from_encoding=charset)
        title = soup.title.get_text(" ", strip=True)[:500] if soup.title else ""
        for tag in soup.find_all([
            "script", "style", "nav", "footer", "header", "aside", "iframe",
            "noscript", "template", "form", "svg",
        ]):
            tag.decompose()
        root = soup.find("article") or soup.find("main") or soup.body or soup
        text = " ".join(root.get_text(" ", strip=True).split())[:20_000]
        return {"final_url": final_url, "title": title, "text": text,
                "html_excerpt": str(root)[:8_000]}


class WebSearchTool:
    _workers = threading.BoundedSemaphore(2)
    _cooldowns = {}
    _lock = threading.Lock()
    _rotation = 0

    def search_report(self, query, max_results=5):
        if not isinstance(query, str) or not query.strip():
            raise ValueError("Search query must be non-empty")
        if not isinstance(max_results, int) or max_results <= 0:
            raise ValueError("max_results must be a positive integer")
        if DDGS is None:
            return {'status':'error','result':[], 'failure':'dependency_missing','attempts':[]}
        from editorial_runtime import remaining_seconds
        deadline = time.monotonic()+min(20,remaining_seconds())
        configured = [x.strip() for x in os.environ.get('EDITORIAL_SEARCH_BACKENDS',
                            'brave,duckduckgo,mojeek,bing').split(',')]
        configured = list(dict.fromkeys(x for x in configured if x in {'brave','duckduckgo','mojeek','bing'}))
        if not configured:
            return {'status':'error','result':[],'failure':'no_backend','attempts':[]}
        with self._lock:
            offset = self._rotation % len(configured)
            type(self)._rotation += 1
            ordered = configured[offset:]+configured[:offset]
            ordered = [x for x in ordered if self._cooldowns.get(x,0) <= time.monotonic()]
        attempts = []
        for backend in ordered[:2]:
            left = deadline-time.monotonic()
            if left <= 0: break
            if not self._workers.acquire(blocking=False):
                attempts.append({'backend':backend,'status':'busy'})
                break
            output = queue.Queue(maxsize=1)
            def work(provider=backend, channel=output, timeout=min(8,left)):
                client = None
                try:
                    client = DDGS(timeout=max(1,timeout))
                    rows = client.text(query,backend=provider,region='us-en',
                                       safesearch='moderate',max_results=min(max_results,10))
                    result = [{'title':str(r.get('title') or ''), 'url':str(r['href']),
                               'snippet':str(r.get('body') or '')}
                              for r in rows if isinstance(r,dict) and r.get('href')]
                    outcome = ('ok',result[:max_results])
                except Exception as exc:
                    outcome = (type(exc).__name__,[])
                finally:
                    try:
                        close = getattr(client,'close',None)
                        if callable(close): close()
                    except Exception:
                        pass
                    self._workers.release()
                channel.put_nowait(outcome)
            threading.Thread(target=work,daemon=True,name='editorial-search').start()
            try:
                status,rows = output.get(timeout=max(.001,deadline-time.monotonic()))
            except queue.Empty:
                attempts.append({'backend':backend,'status':'timeout'})
                break
            attempts.append({'backend':backend,'status':'ok' if rows else ('empty' if status=='ok' else status)})
            if status == 'ok' and rows:
                return {'status':'ok','result':rows,'backend':backend,'attempts':attempts}
            if status != 'ok':
                with self._lock: self._cooldowns[backend] = time.monotonic()+300
        normal_empty = any(x['status']=='empty' for x in attempts)
        timed_out = any('timeout' in x['status'].lower() for x in attempts)
        return {'status':'empty' if normal_empty else ('timeout' if timed_out else 'error'),
                'result':[], 'attempts':attempts,
                'retrieval_incomplete':any(x['status']!='empty' for x in attempts)}

    def search(self, query, max_results=5):
        """Compatibility for non-Agent callers; Agent tools use the status envelope."""
        result = self.search_report(query,max_results)
        if result['status'] not in ('ok','empty'):
            raise ValueError('Web search unavailable: '+result['status'])
        return result['result']
