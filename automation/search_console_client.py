"""Read-only Google URL Inspection client for an explicitly configured property."""
import os
import math
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import requests


class SearchConsoleNotConfigured(Exception):
    """Required local configuration is absent; a scheduled check may be skipped."""


class SearchConsoleConfigurationError(Exception):
    """Present configuration is malformed or cannot be loaded."""


class SearchConsolePermissionError(Exception):
    """The configured principal cannot inspect this property or URL."""


class SearchConsoleRequestError(Exception):
    """A safe, retry-limited transport or HTTP failure."""


class SearchConsoleProtocolError(Exception):
    """The provider returned no usable index status result."""


class SearchConsoleClient:
    ENDPOINT = "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect"
    SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
    MAX_RETRIES = 2
    MAX_RETRY_AFTER_SECONDS = 30

    def __init__(self, site_url, credentials, session=None, sleep=None):
        self.site_url = self._validate_site_url(site_url)
        self.credentials = credentials
        self.session = session if session is not None else requests.Session()
        self.sleep = sleep if sleep is not None else time.sleep

    @staticmethod
    def _validate_site_url(value):
        if (not isinstance(value, str) or not value or
                any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)):
            raise SearchConsoleConfigurationError("Invalid Search Console property URL")
        if value.startswith("sc-domain:"):
            domain = value[len("sc-domain:"):]
            if (not domain or any(char in domain for char in "/?#@ \\:") or
                    "." not in domain or any(not label for label in domain.split("."))):
                raise SearchConsoleConfigurationError("Invalid Search Console domain property")
            return value
        try:
            parsed = urlsplit(value)
            parsed.port
        except ValueError:
            raise SearchConsoleConfigurationError("Invalid Search Console URL-prefix property") from None
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or
                parsed.username or parsed.password or parsed.query or parsed.fragment or
                not value.endswith("/")):
            raise SearchConsoleConfigurationError("Invalid Search Console URL-prefix property")
        if ":" not in parsed.hostname and any(not label for label in parsed.hostname.split(".")):
            raise SearchConsoleConfigurationError("Invalid Search Console URL-prefix property")
        return value

    @classmethod
    def from_environment(cls, environ=None, session=None, sleep=None):
        config = os.environ if environ is None else environ
        path = config.get("GOOGLE_APPLICATION_CREDENTIALS")
        site_url = config.get("SEARCH_CONSOLE_SITE_URL")
        if not path or not site_url:
            raise SearchConsoleNotConfigured()
        cls._validate_site_url(site_url)
        try:
            from google.oauth2 import service_account
            credentials = service_account.Credentials.from_service_account_file(
                path, scopes=[cls.SCOPE])
        except Exception:
            raise SearchConsoleConfigurationError("Search Console credentials could not be loaded") from None
        return cls(site_url, credentials, session=session, sleep=sleep)

    def _bearer_token(self):
        if not self.credentials.valid or not self.credentials.token:
            try:
                from google.auth.transport.requests import Request as GoogleAuthRequest
                self.credentials.refresh(GoogleAuthRequest())
            except Exception:
                raise SearchConsoleConfigurationError("Search Console credentials could not be refreshed") from None
        if not self.credentials.token:
            raise SearchConsoleConfigurationError("Search Console credentials have no access token")
        return self.credentials.token

    @classmethod
    def _retry_delay(cls, response):
        value = response.headers.get("Retry-After")
        if value is None:
            return 2
        try:
            delay = float(value)
        except (TypeError, ValueError):
            try:
                retry_at = parsedate_to_datetime(value)
                if retry_at.tzinfo is None:
                    raise ValueError("Retry-After date needs timezone")
                delay = (retry_at - datetime.now(timezone.utc)).total_seconds()
            except (TypeError, ValueError, OverflowError):
                raise SearchConsoleRequestError("Invalid Retry-After from Search Console") from None
        if not math.isfinite(delay):
            raise SearchConsoleRequestError("Invalid Retry-After from Search Console")
        if delay > cls.MAX_RETRY_AFTER_SECONDS:
            raise SearchConsoleRequestError("Retry-After exceeds bounded wait")
        return max(0, delay)

    def inspect_url(self, inspection_url):
        token = self._bearer_token()
        body = {"inspectionUrl": inspection_url, "siteUrl": self.site_url,
                "languageCode": "en-US"}
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        for attempt in range(self.MAX_RETRIES + 1):
            try:
                response = self.session.post(self.ENDPOINT, json=body, headers=headers, timeout=30)
            except requests.RequestException:
                if attempt == self.MAX_RETRIES:
                    raise SearchConsoleRequestError("Search Console transport failed") from None
                self.sleep(2)
                continue
            code = response.status_code
            if code in (401, 403):
                raise SearchConsolePermissionError("Search Console permission denied (HTTP %s)" % code)
            if code == 429 or 500 <= code <= 599:
                delay = self._retry_delay(response) if code == 429 else 2
                if attempt == self.MAX_RETRIES:
                    raise SearchConsoleRequestError("Search Console request failed (HTTP %s)" % code)
                self.sleep(delay)
                continue
            if code < 200 or code >= 300:
                raise SearchConsoleRequestError("Search Console request failed (HTTP %s)" % code)
            try:
                payload = response.json()
            except (ValueError, TypeError):
                raise SearchConsoleProtocolError("Search Console response was not JSON") from None
            if not isinstance(payload, dict) or not isinstance(payload.get("inspectionResult"), dict):
                raise SearchConsoleProtocolError("Search Console inspection result is missing")
            result = payload["inspectionResult"].get("indexStatusResult")
            if not isinstance(result, dict):
                raise SearchConsoleProtocolError("Search Console index status result is missing")
            return result
        raise SearchConsoleRequestError("Search Console retry limit reached")
