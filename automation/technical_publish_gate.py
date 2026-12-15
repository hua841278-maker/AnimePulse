"""Objective publish eligibility, with no editorial/scoring or locale policy calls.

This module does not fetch URLs. Local media must be real decodable files;
remote media requires an explicitly trusted validator or prior localization.
"""

import html
import ipaddress
import re
import unicodedata
from calendar import monthrange
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Optional, Union
from urllib.parse import unquote, urlsplit

from PIL import Image

from agent_runtime_context import trusted_server_context


_BODY_KEYS = ("html_content", "htmlContent", "content", "body")
_META_KEYS = ("meta_description", "metaDescription")
_COVER_KEYS = ("cover_image", "coverImage", "cover_url", "cover", "image")
PAST_EVENT = "past_event_as_upcoming"
VERIFY_YEAR = "verify_event_year"
# Generated article fragments use ordinary HTML only. Foreign namespaces and
# browser-specific parsing contexts (SVG, MathML, noscript, templates, etc.)
# cannot be safely screened using HTMLParser's attribute interpretation.
_SAFE_ARTICLE_TAGS = frozenset({
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "div", "span", "article", "main",
    "section", "figure", "figcaption", "img", "a", "br", "hr", "ul", "ol", "li",
    "strong", "em", "b", "i", "u", "s", "blockquote", "pre", "code", "table",
    "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "time", "iframe",
})
_BLOCKER_ORDER = (
    "invalid_article_fields", "missing_required_locale", "unsafe_html",
    "ai_failure_marker", "unresolved_placeholder", "invalid_source_url", "invalid_media",
    PAST_EVENT,
)
_FAILURE = re.compile(
    r"AI\s*(?:generated|生成)\s*(?:failed|失败)|GENERATION\s+FAILED|"
    r"name ['\"]wait_sec['\"] is not defined|已重试\d*次", re.IGNORECASE,
)
_PLACEHOLDER = re.compile(
    r"\[(?:IMAGE_[^\]]+|TRAILER|PLACEHOLDER|TODO|INSERT[_ ][^\]]+)\]|"
    r"\{\{\s*(?:PLACEHOLDER|TODO|IMAGE_[^}]+|TRAILER)\s*\}\}", re.IGNORECASE,
)
_CONTROLS = re.compile(r"[\x00-\x20\x7f]")
_ENCODED_CONTROLS = re.compile(r"[\x00-\x1f\x7f]")
_DEFAULT_MEDIA_ROOT = Path(__file__).resolve().parents[1] / "public" / "uploads"


def _decoded(value: str) -> str:
    """Decode nested entities without a depth cutoff hiding encoded markers."""
    while True:
        next_value = html.unescape(value)
        if next_value == value:
            return value
        value = next_value


def _unquoted(value: str) -> str:
    while True:
        next_value = unquote(value)
        if next_value == value:
            return value
        value = next_value


def _nonempty_string(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _field(mapping: dict, keys):
    # Empty optional aliases can coexist with a populated canonical field.
    for key in keys:
        value = mapping.get(key)
        if value is not None and value != "":
            return value
    return None


def _public_http_url(value) -> bool:
    if not _nonempty_string(value):
        return False
    value = _decoded(value)
    if _CONTROLS.search(value) or _ENCODED_CONTROLS.search(_unquoted(value)) or "\\" in value:
        return False
    try:
        parts = urlsplit(value)
        host = parts.hostname
        if parts.scheme.lower() not in {"http", "https"} or not host:
            return False
        if parts.username is not None or parts.password is not None:
            return False
        if parts.port is not None and not 1 <= parts.port <= 65535:
            return False
        host = host.rstrip(".").lower()
        if host == "localhost" or host.endswith(".localhost"):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            # Alternate numeric IP spellings must not bypass literal-host checks.
            if re.fullmatch(r"[0-9.]+", host) or host.startswith("0x"):
                return False
            ascii_host = host.encode("idna").decode("ascii")
            labels = ascii_host.split(".")
            return len(ascii_host) <= 253 and all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in labels
            )
    except (ValueError, UnicodeError):
        return False


def _safe_trailer(value) -> bool:
    if not _public_http_url(value):
        return False
    parts = urlsplit(_decoded(value))
    return (
        parts.scheme == "https" and parts.netloc == "www.youtube-nocookie.com"
        and re.fullmatch(r"/embed/[A-Za-z0-9_-]{11}", parts.path) is not None
        and not parts.query and not parts.fragment
    )


class _HTMLSafety(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.unsafe = False
        self.images = []
        self.has_visible_text = False

    def handle_data(self, data):
        if data.strip():
            self.has_visible_text = True

    def parse_html_declaration(self, index):
        # Reject at the opener, including unfinished declarations and CDATA, before
        # HTMLParser can swallow content a browser would interpret differently.
        self.unsafe = True
        return super().parse_html_declaration(index)

    def parse_comment(self, index, report=1):
        self.unsafe = True
        return super().parse_comment(index, report)

    def parse_pi(self, index):
        self.unsafe = True
        return super().parse_pi(index)

    def handle_comment(self, data):
        self.unsafe = True

    def handle_starttag(self, tag, attrs):
        if tag not in _SAFE_ARTICLE_TAGS:
            self.unsafe = True
        attributes = dict(attrs)
        for name, value in attrs:
            if name.lower().startswith("on") or name.lower() == "srcdoc":
                self.unsafe = True
            if value is not None:
                normalized = re.sub(r"\s|[\x00-\x1f\x7f]", "", _decoded(value)).lower()
                if normalized.startswith(("javascript:", "data:", "vbscript:")):
                    self.unsafe = True
                if name == "style" and re.search(
                    r"url\(['\"]?(?:javascript:|data:|vbscript:)|expression\(", normalized,
                ):
                    self.unsafe = True
        if tag == "iframe":
            sources = [value for name, value in attrs if name == "src"]
            if len(sources) != 1 or not _safe_trailer(sources[0]):
                self.unsafe = True
        if tag == "img":
            sources = [value for name, value in attrs if name == "src"]
            self.images.append(sources[0] if len(sources) == 1 else None)
            # srcset carries further media URLs not validated by src alone.
            if attributes.get("srcset"):
                self.images.extend(_srcset_sources(attributes["srcset"]))

    handle_startendtag = handle_starttag


def _parse_body(value) -> _HTMLSafety:
    parser = _HTMLSafety()
    if isinstance(value, str):
        try:
            # Renderers parse raw HTML, not fully unescaped text. Character
            # references become text, while real body tags/attributes are checked.
            parser.feed(value)
            parser.close()
        except (ValueError, AssertionError, NotImplementedError):
            parser.unsafe = True
    return parser


def _srcset_sources(value: str):
    return [entry.strip().split()[0] if entry.strip() else None for entry in value.split(",")]


def _usable_media(value, media_root: Path, validator: Optional[Callable[[str], bool]]) -> bool:
    if not _nonempty_string(value):
        return False
    value = _decoded(value)
    if _CONTROLS.search(value) or "\\" in value:
        return False
    if value.startswith("/uploads/"):
        try:
            parts = urlsplit(value)
            path = _unquoted(parts.path)
            relative = path[len("/uploads/"):]
            if not relative or "\\" in path or _CONTROLS.search(path):
                return False
            if any(segment in {".", "..", ""} for segment in relative.split("/")):
                return False
            root = media_root.resolve()
            target = (root / relative).resolve()
            target.relative_to(root)
            if not target.is_file() or target.stat().st_size == 0:
                return False
            with Image.open(target) as image:
                image.verify()
            return True
        except (OSError, ValueError, SyntaxError):
            return False
    if not _public_http_url(value) or validator is None:
        return False
    try:
        return validator(value) is True
    except Exception:
        return False


_MONTHS = {name: i for i, name in enumerate(
    "january february march april may june july august september october november december".split(), 1
)}
_ZH = re.compile(
    r"(?:将(?:于|在|延期至)|(?:预计|计划|预定|即将)(?:于|在)|(?<!原)定于)\s*"
    r"(?:(?P<year>20[0-9]{2})\s*年\s*)?(?P<month>[0-9]{1,2})\s*月"
    r"(?:\s*(?P<day>[0-9]{1,2})\s*[日号])?"
    r"(?!\s*[0-9]+\s*[日号])"
)
_EN = re.compile(
    r"\b(?:will|(?:is|are)\s+(?:set|scheduled|expected|due)\s+to)\s+"
    r"(?:premiere|air|debut|launch|stream|end|conclude|open|"
    r"be\s+(?:released|published|broadcast|available|shown))\s+"
    r"(?:(?:on|in)\s+)?"
    r"(?:(?P<iso_year>20[0-9]{2})-(?P<iso_month>[0-9]{2})-(?P<iso_day>[0-9]{2})(?![0-9])"
    r"|(?P<month>" + "|".join(_MONTHS) + r")\b"
    r"(?:\s+(?P<day>[0-9]{1,2})(?:st|nd|rd|th)?(?![0-9]))?"
    r"(?:[,\s]+(?P<year>20[0-9]{2})(?![0-9]))?)",
    re.IGNORECASE,
)
_INLINE_QUOTES = re.compile(r'“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|"[^"]*"')
_HISTORICAL = re.compile(
    r"原定|原计划|原公告|原报道|当时|当初|当年|曾(?:宣布|定档|计划)|"
    r"是否|如果|不再|并非|\b(?:originally|previously|whether|if|was scheduled|"
    r"earlier (?:report|announcement)|original (?:plan|announcement))\b",
    re.IGNORECASE,
)
_RANGE = re.compile(r"\s*(?:[至到～~—–]|[-/]\s*[0-9]|或\s*[0-9]|(?:to|through|or)\b)", re.IGNORECASE)
_BLOCKS = frozenset({"p", "li", "div", "section", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr"})
_SKIP = frozenset({"blockquote", "q", "pre", "code", "script", "style", "figure"})


class _Lead(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.parts = []
        self.skipped = []

    def flush(self):
        text = "".join(self.parts).strip()
        if text and len(self.blocks) < 5:
            self.blocks.append(text)
        self.parts.clear()

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self.flush()
            self.skipped.append(tag)
        elif not self.skipped and tag in _BLOCKS:
            self.flush()

    def handle_endtag(self, tag):
        if self.skipped:
            if tag == self.skipped[-1]:
                self.skipped.pop()
        elif tag in _BLOCKS:
            self.flush()

    def handle_startendtag(self, tag, attrs):
        if not self.skipped and tag in _BLOCKS:
            self.flush()

    def handle_data(self, data):
        if not self.skipped and len(self.blocks) < 5:
            self.parts.append(data)


def _texts(article):
    translations = article.get("translations")
    entries = [(key, translations.get(key)) for key in ("zh", "en")] if isinstance(translations, dict) else []
    entries.append(("base", article))
    seen = set()
    for locale, entry in entries:
        if not isinstance(entry, dict):
            continue
        title = entry.get("title")
        if isinstance(title, str) and ("title", title) not in seen:
            seen.add(("title", title))
            yield locale, "title", title[:1000]
        for key in _BODY_KEYS:
            body = entry.get(key)
            if isinstance(body, str) and body.strip():
                if ("lead", body) in seen:
                    continue
                seen.add(("lead", body))
                parser = _Lead()
                try:
                    parser.feed(body[:16000])
                    parser.close()
                    parser.flush()
                except (ValueError, AssertionError, NotImplementedError):
                    continue  # The HTML safety gate handles invalid markup.
                for block in parser.blocks:
                    yield locale, "lead", block[:1200]


def _event(match):
    parts = match.groupdict()
    year = parts.get("year") or parts.get("iso_year")
    month_text = parts.get("month") or parts.get("iso_month")
    month = int(month_text) if month_text.isdigit() else _MONTHS[month_text.lower()]
    day = parts.get("day") or parts.get("iso_day")
    # Validate missing-year leap dates against a leap year; never assume a year.
    validation_year = int(year) if year else 2000
    last_day = int(day) if day else monthrange(validation_year, month)[1]
    end = date(validation_year, month, last_day)
    if not year:
        return None, f"{month:02d}-{last_day:02d}" if day else None
    return end, end.isoformat() if day else end.isoformat()[:7]


def article_date_findings(article, *, now=None):
    """Find explicit stale previews and non-blocking yearless dates to verify."""
    if not isinstance(article, dict):
        return []
    utc = datetime.fromisoformat(trusted_server_context(now)["as_of"])
    # A date without a timezone is past only after that day has ended everywhere.
    current_day = (utc - timedelta(hours=12)).date()
    conflicts, hints, seen = [], [], set()
    for locale, field, text in _texts(article):
        plain = unicodedata.normalize("NFKC", text)
        plain = " ".join(_INLINE_QUOTES.sub(" ", plain).split())
        # Keep periods within a lead block: abbreviations in titles such as
        # Dr. Stone must not erase an earlier historical attribution.
        for sentence in re.findall(r"[^。！？；!?;]+(?:[。！？；!?;]|$)", plain):
            if sentence.endswith(("?", "？")):
                continue
            for pattern in (_ZH, _EN):
                for match in pattern.finditer(sentence):
                    prefix = sentence[max(0, match.start() - 72):match.start()]
                    if _HISTORICAL.search(prefix) or _RANGE.match(sentence[match.end():]):
                        continue
                    try:
                        end, label = _event(match)
                    except ValueError:
                        continue
                    if end is not None and end < current_day:
                        kind, findings = PAST_EVENT, conflicts
                    elif end is None and label and label < current_day.strftime("%m-%d"):
                        kind, findings = VERIFY_YEAR, hints
                    else:
                        continue
                    excerpt = sentence[max(0, match.start() - 70):match.end() + 70].strip()[:180]
                    key = (kind, label, excerpt)
                    if key not in seen and len(findings) < 6:
                        seen.add(key)
                        findings.append(dict(kind=kind, locale=locale, field=field,
                                             event_date=label, excerpt=excerpt))
    return (conflicts + hints)[:6]


def date_revision_feedback(findings):
    """Return bounded instructions for the existing one-round editorial revision."""
    details = [
        f'{finding["locale"]} {finding["field"]}, date {finding["event_date"]}: {finding["excerpt"]}'
        for finding in findings if finding["kind"] == PAST_EVENT
    ]
    if not details:
        return ""
    return (
        "An elapsed date is presented as upcoming. Use the verified source: say the event "
        "already occurred only when confirmed, otherwise describe the original schedule and "
        "what is still unknown. Never invent a replacement date.\n" + "\n".join(details)
    )


def check_publish_eligibility(
    article: dict, *, media_root: Optional[Union[str, Path]] = None,
    media_validator: Optional[Callable[[str], bool]] = None, now=None,
) -> dict:
    """Return eligibility, stable blocker codes and optional date findings.

    ``media_root`` is the directory backing /uploads/, not the repository root.
    ``media_validator(url)`` must explicitly return True to attest remote image
    availability/decodability; URL syntax alone never makes media usable.
    """
    if not isinstance(article, dict):
        return {"eligible": False, "blockers": ["invalid_article_fields"]}
    blocked = set()
    if (
        not all(_nonempty_string(article.get(key)) for key in ("slug", "title", "content"))
        or not re.fullmatch(r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*", article.get("slug") or "")
        or not _parse_body(article.get("content")).has_visible_text
    ):
        blocked.add("invalid_article_fields")

    texts = [article.get(key) for key in ("title", *_META_KEYS)]
    bodies = [article.get(key) for key in _BODY_KEYS]
    translations = article.get("translations")
    translations = translations if isinstance(translations, dict) else {}
    for language in ("en", "zh"):
        locale = translations.get(language)
        if not isinstance(locale, dict):
            blocked.add("missing_required_locale")
            continue
        if (
            not all(_nonempty_string(value) for value in (
                locale.get("title"), _field(locale, _BODY_KEYS), _field(locale, _META_KEYS),
            ))
            or not _parse_body(_field(locale, _BODY_KEYS)).has_visible_text
        ):
            blocked.add("missing_required_locale")
    # Also inspect optional locales/aliases that may be rendered by downstream UI.
    for locale in translations.values():
        if isinstance(locale, dict):
            texts.extend(locale.get(key) for key in ("title", *_META_KEYS))
            bodies.extend(locale.get(key) for key in _BODY_KEYS)

    media = [_field(article, _COVER_KEYS)]
    # Titles/descriptions are rendered as escaped text, never HTML. They still
    # participate in failure-marker and unresolved-placeholder checks.
    for text in texts + bodies:
        if not isinstance(text, str):
            continue
        decoded_text = _decoded(text)
        if _FAILURE.search(decoded_text):
            blocked.add("ai_failure_marker")
        if _PLACEHOLDER.search(decoded_text):
            blocked.add("unresolved_placeholder")
    for body in bodies:
        parser = _parse_body(body)
        if parser.unsafe:
            blocked.add("unsafe_html")
        media.extend(parser.images)

    if "claim_evidence" in article:
        evidence = article["claim_evidence"]
        if not isinstance(evidence, list):
            blocked.add("invalid_source_url")
        else:
            for item in evidence:
                if not isinstance(item, dict):
                    blocked.add("invalid_source_url")
                    continue
                url = item.get("evidence")
                if item.get("status") == "unconfirmed" and isinstance(url, str) and not url.strip():
                    continue
                if not _public_http_url(url):
                    blocked.add("invalid_source_url")

    root = Path(media_root) if media_root is not None else _DEFAULT_MEDIA_ROOT
    if any(not _usable_media(value, root, media_validator) for value in media):
        blocked.add("invalid_media")
    date_findings = article_date_findings(article, now=now)
    if any(finding["kind"] == PAST_EVENT for finding in date_findings):
        blocked.add(PAST_EVENT)
    blockers = [code for code in _BLOCKER_ORDER if code in blocked]
    result = {"eligible": not blockers, "blockers": blockers}
    if date_findings:
        result["date_findings"] = date_findings
    return result
