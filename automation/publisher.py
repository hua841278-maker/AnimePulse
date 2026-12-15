"""
Article Publisher for Anime SEO Site.
Handles CRUD operations on the articles table.
"""
import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

import asyncio
import json
import os
import re
import threading
import time
import copy
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from html import unescape
from html.entities import html5
from typing import Optional

from psycopg2.errors import UndefinedColumn, UndefinedFunction

import logger as L
from database import get_connection, release_connection, init_db
from seo_indexer import notify_search_engines
from scrape_news import scrape_all_news
from scrape_tier1_fast import scrape_tier1
from generator import AIGenerator, GenerationAuditError
from agent_contracts import AgentContractError, validate_quality_judgment, validate_research_dossier
from ai_quality_judge import article_review_fingerprint
from article_history import HistorySession, build_history_context
from agent_persistence import (save_research_run, get_draft_review_context,
                               list_published_inspection_targets, save_indexing_observation)
from technical_publish_gate import check_publish_eligibility, date_revision_feedback
from article_locale_policy import (
    _FAILURE_MARKERS as FAILURE_MARKERS,
    article_locale_state,
    indexable_article_langs,
)
from feature_flags import enabled, agentic_seo_enabled


_publish_scheduler_lock = threading.Lock()
_PUBLISH_ADVISORY_LOCK = 0x41535055424C4953  # dedicated, stable session lock ID
_PUBLISH_ENABLED_KEY = "auto_publish_schedule_enabled"
_PUBLISH_ONCE_KEY = "auto_publish_run_once"
_PUBLISH_SLOT_KEY = "auto_publish_last_slot"


def next_publish_run(now):
    """Return the next strictly future 08:17/20:17 Beijing slot in UTC."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Publish scheduler requires an aware clock")
    now = now.astimezone(timezone.utc)
    morning = now.replace(hour=0, minute=17, second=0, microsecond=0)
    for candidate in (morning, morning + timedelta(hours=12), morning + timedelta(days=1)):
        if candidate > now:
            return candidate


def _open_publish_scheduler_connection():
    """Never put a session advisory lock on the shared application pool."""
    import psycopg2
    from database import DATABASE_URL
    if not DATABASE_URL:
        raise RuntimeError("Publish scheduler database is not configured")
    return psycopg2.connect(dsn=DATABASE_URL, connect_timeout=5,
                            options="-c statement_timeout=5000 -c lock_timeout=5000")


def _publish_setting_true(value):
    # Database settings are text. Unknown/missing values must fail closed.
    return isinstance(value, str) and value.strip().lower() in {"true", "1"}


def _publish_scheduler_now():
    return datetime.now(timezone.utc)


def run_scheduled_publish(slot=None):
    """Claim at most one run and retain both locks until its real thread ends.

    Claims commit before model work. A crash/failure consumes the claim rather
    than retrying publication with unknown side effects. This function owns its
    dedicated connection all the way through pipeline execution and cleanup.
    """
    if not agentic_seo_enabled():
        return False
    if not _publish_scheduler_lock.acquire(blocking=False):
        return False
    conn = None
    locked = False
    try:
        conn = _open_publish_scheduler_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (_PUBLISH_ADVISORY_LOCK,))
            row = cur.fetchone()
            locked = bool(row and row[0])
        conn.commit()
        if not locked:
            return False
        with conn.cursor() as cur:
            # Read enabled only after acquiring the cross-process lock. The row
            # locks make this read and both claims one short transaction.
            cur.execute("SELECT key, value FROM ai_settings WHERE key = ANY(%s) FOR UPDATE",
                        ([_PUBLISH_ENABLED_KEY, _PUBLISH_ONCE_KEY],))
            settings = dict(cur.fetchall())
            if not _publish_setting_true(settings.get(_PUBLISH_ENABLED_KEY)):
                conn.rollback()
                return False
            claimed_once = False
            if _publish_setting_true(settings.get(_PUBLISH_ONCE_KEY)):
                cur.execute("UPDATE ai_settings SET value = %s WHERE key = %s AND value = %s RETURNING key",
                            ("false", _PUBLISH_ONCE_KEY, settings[_PUBLISH_ONCE_KEY]))
                claimed_once = cur.fetchone() is not None
            claimed_slot = False
            # A slow connection/lock attempt must not turn a current tick into
            # historical catch-up. Recheck the actual worker clock after I/O.
            valid_slot = (
                slot is not None and slot.tzinfo is not None and slot.utcoffset() is not None
                and next_publish_run(slot - timedelta(microseconds=1)) == slot
                and timedelta(0) <= _publish_scheduler_now() - slot < timedelta(seconds=60)
            )
            if valid_slot:
                slot_text = slot.astimezone(timezone.utc).isoformat()
                cur.execute("""INSERT INTO ai_settings (key, value) VALUES (%s, %s)
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                    WHERE ai_settings.value < EXCLUDED.value RETURNING key""",
                            (_PUBLISH_SLOT_KEY, slot_text))
                claimed_slot = cur.fetchone() is not None
            conn.commit()
        if not (claimed_once or claimed_slot):
            return False
        if not claimed_once and _publish_scheduler_now() - slot >= timedelta(seconds=60):
            # A commit can itself time out or complete across the minute edge.
            # Consume this slot safely without starting a late publication.
            return False
        # Session advisory lock remains held, but never an idle transaction.
        conn.autocommit = True
        import editorial_runtime as runtime
        if runtime.active() and claimed_slot:
            runtime.reconcile_interrupted()
            run_id = runtime.start_run('publish',slot)
            if not run_id:
                return False
            failure = None
            try:
                with runtime.run_scope(run_id), runtime.budget_scope():
                    asyncio.run(run_pipeline(tier_mode="default", authorized=True))
            except Exception as exc:
                failure = exc
                raise
            finally:
                runtime.finish_run(run_id,failure)
        else:
            with runtime.budget_scope():
                asyncio.run(run_pipeline(tier_mode="default", authorized=True))
        return True
    except Exception as exc:
        # Connection errors can contain credentials/DSNs; log only their type.
        L.warn(f"Scheduled publish stopped safely ({type(exc).__name__})")
        return False
    finally:
        if conn is not None:
            try:
                conn.rollback()
                if locked:
                    conn.autocommit = True
                    with conn.cursor() as cur:
                        cur.execute("SELECT pg_advisory_unlock(%s)", (_PUBLISH_ADVISORY_LOCK,))
            except Exception as exc:
                L.warn(f"Publish scheduler lock cleanup failed ({type(exc).__name__}); closing session")
            finally:
                # Even a failed unlock must discard this dedicated session.
                try:
                    conn.close()
                except Exception:
                    pass
        _publish_scheduler_lock.release()


async def publish_scheduler_loop(*, now=None, sleep=None):
    """Check once per minute; never replay historical or missed schedule slots."""
    now = now or _publish_scheduler_now
    sleep = sleep or asyncio.sleep
    current = now()
    next_slot = next_publish_run(current)  # first start never backfills
    while True:
        slot = None
        if current >= next_slot:
            if current - next_slot < timedelta(seconds=60):
                slot = next_slot
            next_slot = next_publish_run(current)
        deadline = min(current + timedelta(seconds=60), next_slot)
        worker = asyncio.create_task(asyncio.to_thread(run_scheduled_publish, slot))
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            # Cancelling to_thread does not stop its worker. Wait for actual
            # completion; only the synchronous worker's finally releases locks.
            while not worker.done():
                try:
                    await asyncio.shield(worker)
                except asyncio.CancelledError:
                    continue
            raise
        # Include DB/worker time in the poll period, and wake at a nearer slot.
        # If work crossed the deadline, recheck immediately (without backfill).
        await sleep(max(0, (deadline - now()).total_seconds()))
        current = now()


def _warm_published_article(slug: str):
    try:
        from cache_warmer import warm_article_async
        warm_article_async(slug)
    except Exception as e:
        L.warn(f"cache warm scheduling failed [{slug}]: {e}")


def _load_recent_quality_articles(cur, exclude_slug: str = "", limit: int = 500):
    cur.execute(
        """
        SELECT slug, title, content, excerpt, meta_description, cover_image,
               translations, date, category
        FROM articles
        WHERE status = 'published'
          AND (%s = '' OR slug <> %s)
        ORDER BY created_at DESC
        LIMIT %s
        """,
        (exclude_slug or "", exclude_slug or "", limit),
    )
    articles = []
    for row in cur.fetchall():
        articles.append({
            "slug": row[0],
            "title": row[1],
            "content": row[2],
            "excerpt": row[3],
            "meta_description": row[4],
            "cover_image": row[5],
            "translations": row[6] or {},
            "date": row[7],
            "category": row[8],
        })
    return articles


def prepare_article_update_target(article: dict, event_match: Optional[dict]) -> dict:
    """Reuse the canonical URL and original publish date for a matched news event."""
    if not event_match:
        return article
    prepared = dict(article)
    prepared["slug"] = event_match["slug"]
    if event_match.get("date"):
        value = event_match["date"]
        prepared["date"] = value.isoformat() if hasattr(value, "isoformat") else value
    prepared["event_update"] = {
        "matched_slug": event_match["slug"],
        "confidence": event_match.get("confidence", 0),
        "reason": event_match.get("reason", "same_event_signature"),
    }
    return prepared


def add_generation_retry_feedback(item: dict, error: Exception, attempt: int) -> dict:
    """Attach the previous audit failure to the next generation request."""
    prepared = dict(item)
    existing_feedback = str(prepared.get("generation_feedback") or "").strip()
    feedback = re.sub(r"\s+", " ", str(error or "")).strip()
    if not feedback:
        return prepared
    instruction = (
        "Generation audit feedback for retry "
        f"{attempt}: {feedback}\n"
        "Fix the identified format or translation error using the original source "
        "and confirmed facts. Do not invent facts or pad the article to meet a word count."
    )
    prepared["generation_feedback"] = "\n\n".join(
        value for value in (existing_feedback, instruction) if value
    )
    return prepared


def build_quality_retry_feedback(audit: dict) -> str:
    """Turn a deterministic quality audit into a bounded retry instruction.

    The feedback is intentionally diagnostic rather than a rewrite request:
    the next generation pass receives the original source material plus the
    concrete dimensions that failed.  This keeps the retry grounded in the
    source and makes it safe to log and inspect.
    """

    audit = audit or {}
    score = audit.get("score", 0)
    verdict = str(audit.get("verdict") or "BLOCK")
    vetoes = [str(item) for item in (audit.get("vetoes") or []) if str(item).strip()]
    reasons = [str(item) for item in (audit.get("reasons") or []) if str(item).strip()]
    fixes = [str(item) for item in (audit.get("required_changes") or audit.get("top_fixes") or []) if str(item).strip()]

    lines = [
        "Generation quality audit feedback:",
        f"Score: {score}/100; verdict: {verdict}.",
    ]
    if vetoes:
        lines.append("Hard vetoes: " + "; ".join(vetoes[:5]))
    if reasons:
        lines.append("Reasons: " + "; ".join(reasons[:8]))
    if fixes:
        lines.append("Priority fixes:")
        lines.extend(f"- {fix}" for fix in fixes[:6])
    lines.extend(
        [
            "Retry using the original source and editorial brief.",
            "Do not invent facts, sources, dates, cast, staff, platforms, or release details.",
            "Keep unsupported points explicitly labeled as unknown or unconfirmed.",
        ]
    )
    return "\n".join(lines)


def should_retry_quality_gate(
    saved: dict,
    *,
    requested_status: str = "published",
    attempt: int,
    max_retries: int,
) -> bool:
    """Return whether a generated publish attempt should be regenerated."""

    if requested_status != "published" or attempt >= max_retries:
        return False
    if not isinstance(saved, dict) or saved.get("status") == "published":
        return False
    audit = saved.get("quality_audit")
    return isinstance(audit, dict) and audit.get("verdict") == "REVIEW"


def _map_row(row, columns):
    d = dict(zip(columns, row))
    date_value = d.get("date")
    date_text = (
        date_value.isoformat()
        if hasattr(date_value, "isoformat")
        else str(date_value)
        if date_value
        else None
    )
    article = {
        "id":              str(d["id"]),
        "slug":            d["slug"],
        "title":           d["title"],
        "content":         d["content"],
        "excerpt":         d["excerpt"],
        "category":        d["category"],
        "status":          d["status"],
        "author":          d["author"],
        "coverImage":      d["cover_image"],
        "date":            date_text,
        "readTime":        d["read_time"],
        "metaDescription": d["meta_description"],
        "keywords":        d["keywords"] or [],
        "translations":    d.get("translations") or {},
        "schemaData":      d.get("schema_data") or {},
        "views":           d["views"],
    }
    return {**article, **article_locale_state(article)}


ARTICLE_COLUMNS = [
    "id", "slug", "title", "content", "excerpt", "category",
    "status", "author", "cover_image", "date", "read_time",
    "meta_description", "keywords", "translations", "schema_data", "views", "created_at", "updated_at", "published_at",
]

SELECT_ALL = f"SELECT {', '.join(ARTICLE_COLUMNS)} FROM articles"


ARTICLE_SUMMARY_COLUMNS = [
    "id", "slug", "title", "excerpt", "category", "cover_image",
    "date", "read_time", "translations", "views", "policy_content",
    "policy_meta_description", "status", "locale_policy_translations",
    "locale_policy_failure_marker",
]

INDEXING_ARTICLE_SUMMARY_COLUMNS = [
    "slug", "title", "category", "cover_image", "updated_at",
    "policy_content", "policy_meta_description", "status",
    "locale_policy_translations", "locale_policy_failure_marker",
]

INDEXING_SUMMARY_CACHE_TTL = max(
    0,
    int(os.getenv("INDEXING_SUMMARY_CACHE_TTL", "300")),
)
_indexing_article_summaries_cache = {}
_indexing_article_summaries_cache_lock = threading.Lock()


def _summary_translation_payload(translations):
    if isinstance(translations, str):
        try:
            translations = json.loads(translations)
        except (TypeError, ValueError):
            translations = {}
    if not isinstance(translations, dict):
        return {}

    result = {}
    for lang in ("en", "zh", "ja", "ko"):
        values = translations.get(lang)
        if not isinstance(values, dict):
            continue
        summary = {}
        if values.get("title"):
            summary["title"] = values["title"]
        excerpt = values.get("excerpt") or values.get("meta_description")
        if excerpt:
            summary["excerpt"] = excerpt
        if summary:
            result[lang] = summary
    return result


def _map_summary_row(row):
    d = dict(zip(ARTICLE_SUMMARY_COLUMNS, row))
    date_value = d.get("date")
    date_text = (
        date_value.isoformat()
        if hasattr(date_value, "isoformat")
        else str(date_value)
        if date_value
        else None
    )
    locale_state = article_locale_state({
        "title": d.get("title"),
        "content": _normalized_bounded_policy_text(
            d.get("policy_content"),
            2000,
        ),
        "excerpt": d.get("excerpt"),
        "meta_description": _normalized_bounded_policy_text(
            d.get("policy_meta_description"),
            400,
        ),
        "cover_image": d.get("cover_image"),
        "translations": _normalized_policy_translations(
            d.get("locale_policy_translations") or {}
        ),
        "status": d.get("status") or "published",
        "_policy_failure_marker": (
            "ai generated failed"
            if d.get("locale_policy_failure_marker")
            else ""
        ),
    })
    return {
        "id":           str(d["id"]),
        "slug":         d["slug"],
        "title":        d["title"],
        "excerpt":      d["excerpt"],
        "category":     d["category"],
        "coverImage":   d["cover_image"],
        "date":         date_text,
        "readTime":     d["read_time"],
        "translations": _summary_translation_payload(d.get("translations") or {}),
        "views":        d["views"],
        **locale_state,
    }


def _map_indexing_summary_row(row):
    d = dict(zip(INDEXING_ARTICLE_SUMMARY_COLUMNS, row))
    indexable_langs = indexable_article_langs({
        "title": d.get("title"),
        "content": _normalized_bounded_policy_text(
            d.get("policy_content"),
            2000,
        ),
        "meta_description": _normalized_bounded_policy_text(
            d.get("policy_meta_description"),
            400,
        ),
        "cover_image": d.get("cover_image"),
        "translations": _normalized_policy_translations(
            d.get("locale_policy_translations") or {}
        ),
        "status": d.get("status"),
        "_policy_failure_marker": (
            "ai generated failed"
            if d.get("locale_policy_failure_marker")
            else ""
        ),
    })
    return {
        "slug": d.get("slug"),
        "title": d.get("title"),
        "category": d.get("category"),
        "coverImage": d.get("cover_image"),
        "status": d.get("status"),
        "updatedAt": d.get("updated_at"),
        "indexableLangs": indexable_langs,
    }


def init_data_dirs():
    init_db()


def load_articles():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"{SELECT_ALL} WHERE status = 'published' ORDER BY date DESC")
            return [_map_row(r, ARTICLE_COLUMNS) for r in cur.fetchall()]
    except Exception as e:
        L.error(f"load_articles 失败: {e}")
        return []
    finally:
        release_connection(conn)


def load_articles_by_slugs(slugs):
    slugs = [slug for slug in slugs if slug]
    if not slugs:
        return []

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"{SELECT_ALL} WHERE slug = ANY(%s) AND status = 'published'", (slugs,))
            articles_by_slug = {
                article["slug"]: article
                for article in (_map_row(r, ARTICLE_COLUMNS) for r in cur.fetchall())
            }
            return [articles_by_slug[slug] for slug in slugs if slug in articles_by_slug]
    except Exception as e:
        L.error(f"load_articles_by_slugs 失败: {e}")
        return []
    finally:
        release_connection(conn)


def _regex_alternation(values):
    return "|".join(
        re.escape(value)
        for value in sorted(set(values), key=lambda value: (-len(value), value))
    )


def _numeric_entity_pattern(codepoints):
    codepoints = tuple(codepoints)
    decimal = _regex_alternation(str(codepoint) for codepoint in codepoints)
    hexadecimal = _regex_alternation(
        representation
        for codepoint in codepoints
        for representation in (format(codepoint, "x"), format(codepoint, "X"))
    )
    return (
        rf"(?:&#0*(?:{decimal})(?![0-9]);?"
        rf"|&#[xX]0*(?:{hexadecimal})(?![0-9A-Fa-f]);?)"
    )


def _regex_trie(values):
    terminal = ""
    root = {}
    for value in sorted(set(values)):
        node = root
        for character in value:
            node = node.setdefault(character, {})
        node[terminal] = {}

    def render(node):
        branches = [
            re.escape(character) + render(child)
            for character, child in sorted(node.items())
            if character != terminal
        ]
        if not branches:
            return ""
        suffix = (
            branches[0]
            if len(branches) == 1
            else rf"(?:{'|'.join(branches)})"
        )
        if terminal in node:
            return rf"(?:{suffix})?"
        return suffix

    return render(root)


def _named_entity_pattern(names):
    return rf"&{_regex_trie(names)}"


_HTML_WHITESPACE_CODEPOINTS = (
    9, 10, 12, 13, 32, 160, 5760,
    *range(8192, 8203),
    8232, 8233, 8239, 8287, 12288,
)
_HTML_INVALID_NUMERIC_CANDIDATES = (
    *range(0x20),
    *range(0x7F, 0xA0),
    *range(0xFDD0, 0xFDF0),
    *(
        plane + tail
        for plane in range(0, 0x110000, 0x10000)
        for tail in (0xFFFE, 0xFFFF)
        if plane + tail <= 0x10FFFF
    ),
)
_HTML_INVALID_NUMERIC_CODEPOINTS = tuple(
    codepoint
    for codepoint in _HTML_INVALID_NUMERIC_CANDIDATES
    if unescape(f"&#{codepoint};") == ""
)
_HTML_WHITESPACE_ENTITY_NAMES = tuple(
    name for name, decoded in html5.items() if decoded.isspace()
)
_HTML_TWO_CHAR_ENTITY_NAMES = tuple(
    name
    for name, decoded in html5.items()
    if len(decoded) == 2 and not decoded.isspace()
)
_HTML_ONE_CHAR_ENTITY_NAMES = tuple(
    name
    for name, decoded in html5.items()
    if len(decoded) == 1 and not decoded.isspace()
)

_HTML_INVALID_NUMERIC_DECIMAL_PATTERN = (
    r"(?:[1-8]|11|1[4-9]|2[0-9]|3[01]|127|"
    r"6497[6-9]|649[89][0-9]|6500[0-7]|6553[45]|"
    r"13107[01]|19660[67]|26214[23]|32767[89]|39321[45]|"
    r"45875[01]|52428[67]|58982[23]|65535[89]|72089[45]|"
    r"78643[01]|85196[67]|91750[23]|98303[89]|"
    r"104857[45]|111411[01])"
)
_HTML_INVALID_NUMERIC_HEXADECIMAL_PATTERN = (
    r"(?:[1-8]|[bBeEfF]|1[0-9A-Fa-f]|7[fF]|"
    r"[fF][dD][d-eD-E][0-9A-Fa-f]|"
    r"(?:[1-9A-Fa-f]|10)?[fF]{3}[e-fE-F])"
)
HTML_INVALID_NUMERIC_ENTITY_PATTERN = (
    rf"(?:&#0*{_HTML_INVALID_NUMERIC_DECIMAL_PATTERN}(?![0-9]);?"
    rf"|&#[xX]0*{_HTML_INVALID_NUMERIC_HEXADECIMAL_PATTERN}"
    rf"(?![0-9A-Fa-f]);?)"
)
HTML_NUMERIC_ENTITY_PATTERN = r"(?:&#[0-9]+;?|&#[xX][0-9A-Fa-f]+;?)"
HTML_WHITESPACE_ENTITY_PATTERN = (
    rf"(?:{_numeric_entity_pattern(_HTML_WHITESPACE_CODEPOINTS)}"
    rf"|{_named_entity_pattern(_HTML_WHITESPACE_ENTITY_NAMES)})"
)
HTML_WHITESPACE_ENTITY_PREFILTER_PATTERN = (
    rf"(?:{_numeric_entity_pattern(_HTML_WHITESPACE_CODEPOINTS)}"
    rf"|{_named_entity_pattern(name[:4] for name in _HTML_WHITESPACE_ENTITY_NAMES)})"
)
HTML_TWO_CHAR_ENTITY_PATTERN = _named_entity_pattern(_HTML_TWO_CHAR_ENTITY_NAMES)
HTML_ONE_CHAR_ENTITY_PATTERN = (
    rf"(?:{HTML_NUMERIC_ENTITY_PATTERN}"
    rf"|{_named_entity_pattern(_HTML_ONE_CHAR_ENTITY_NAMES)})"
)
HTML_NAMED_ENTITY_MAX_TOKEN_LENGTH = max(
    len(f"&{name}") for name in html5
)
HTML_INVALID_NUMERIC_BARRIER = "<i>"
HTML_POLICY_SOURCE_UNIT_MAX_LENGTH = (
    HTML_NAMED_ENTITY_MAX_TOKEN_LENGTH
    + len(HTML_INVALID_NUMERIC_BARRIER)
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_POLICY_WHITESPACE_RE = re.compile(r"\s+")
_HTML_INVALID_NUMERIC_BARRIER_RE = re.compile(
    re.escape(HTML_INVALID_NUMERIC_BARRIER)
)
_HTML_INVALID_NUMERIC_ENTITY_RE = re.compile(
    HTML_INVALID_NUMERIC_ENTITY_PATTERN
)
_HTML_WHITESPACE_ENTITY_RE = re.compile(HTML_WHITESPACE_ENTITY_PATTERN)
_HTML_NUMERIC_ENTITY_RE = re.compile(HTML_NUMERIC_ENTITY_PATTERN)
_HTML_NAMED_ENTITY_CANDIDATE_RE = re.compile(
    r"&([A-Za-z][A-Za-z0-9]{0,31};?)"
)


@lru_cache(maxsize=4096)
def _named_entity_candidate_surrogate(candidate):
    for end in range(len(candidate), 0, -1):
        decoded = html5.get(candidate[:end])
        if decoded is None:
            continue
        if decoded.isspace():
            replacement = " "
        else:
            replacement = "x" * len(decoded)
        return replacement + candidate[end:]
    return f"&{candidate}"


def _named_entity_surrogate(match):
    return _named_entity_candidate_surrogate(match.group(1))


def _normalized_bounded_policy_text(value, limit):
    normalized = str(value or "")
    has_invalid_barrier = HTML_INVALID_NUMERIC_BARRIER in normalized
    normalized = _HTML_NAMED_ENTITY_CANDIDATE_RE.sub(
        _named_entity_surrogate,
        normalized,
    )
    normalized = _HTML_INVALID_NUMERIC_BARRIER_RE.sub("", normalized)
    if has_invalid_barrier:
        normalized = normalized.replace("&", "x")
    return _POLICY_WHITESPACE_RE.sub(" ", normalized).strip()[:limit]


def _normalized_policy_text(value, limit):
    normalized = _HTML_TAG_RE.sub(" ", str(value or ""))
    normalized = _HTML_INVALID_NUMERIC_ENTITY_RE.sub(
        HTML_INVALID_NUMERIC_BARRIER,
        normalized,
    )
    normalized = _HTML_WHITESPACE_ENTITY_RE.sub(" ", normalized)
    normalized = _HTML_NUMERIC_ENTITY_RE.sub("x", normalized)
    return _normalized_bounded_policy_text(normalized, limit)


def _normalized_policy_translations(translations):
    if isinstance(translations, str):
        try:
            translations = json.loads(translations)
        except (TypeError, ValueError):
            translations = {}
    if not isinstance(translations, dict):
        return {}

    result = {}
    for lang, body_limit in (
        ("en", 1600),
        ("zh", 2000),
        ("ja", 1000),
        ("ko", 1000),
    ):
        values = translations.get(lang)
        if not isinstance(values, dict):
            continue
        normalized = dict(values)
        normalized["html_content"] = _normalized_bounded_policy_text(
            values.get("html_content"),
            body_limit,
        )
        normalized["meta_description"] = _normalized_bounded_policy_text(
            values.get("meta_description"),
            240,
        )
        result[lang] = normalized
    return result


def _marker_case_variants(character):
    case_variants = {character}
    if len(character.lower()) == 1:
        case_variants.add(character.lower())
    if len(character.upper()) == 1:
        case_variants.add(character.upper())
    return case_variants


def _marker_character_pattern(character):
    if character.isspace():
        invalid_numeric = rf"(?:{HTML_INVALID_NUMERIC_ENTITY_PATTERN})"
        whitespace = rf"(?:[[:space:]]|{HTML_WHITESPACE_ENTITY_PATTERN})"
        return rf"{whitespace}(?:{invalid_numeric}*{whitespace})*"

    case_variants = _marker_case_variants(character)
    alternatives = [_regex_alternation(case_variants)]
    alternatives.append(
        _numeric_entity_pattern(ord(value) for value in case_variants)
    )
    named = tuple(
        name for name, decoded in html5.items() if decoded in case_variants
    )
    if named:
        alternatives.append(_named_entity_pattern(named))
    return rf"(?:{'|'.join(alternatives)})"


def _entity_aware_marker_pattern(marker):
    gap = rf"(?:{HTML_INVALID_NUMERIC_ENTITY_PATTERN})*"
    return gap.join(
        _marker_character_pattern(character) for character in marker
    )


ENTITY_AWARE_FAILURE_MARKER_PATTERNS = tuple(
    _entity_aware_marker_pattern(marker) for marker in FAILURE_MARKERS
)
_FAILURE_MARKER_PREFIX_PATTERNS = tuple(
    _entity_aware_marker_pattern(marker[:2])
    for marker in FAILURE_MARKERS
)
FAILURE_MARKER_PREFILTER_PATTERN = (
    rf"(?:{'|'.join(_FAILURE_MARKER_PREFIX_PATTERNS)})"
)

# Without HTML entities, tag/whitespace normalization can only insert or
# collapse spaces. A contiguous non-space term from each marker must
# therefore already exist in the raw text for that marker to match.
_RAW_MARKER_TERMS = sorted({max(marker.split(), key=len) for marker in FAILURE_MARKERS})
_RAW_MARKER_PREFILTER = "|".join(
    "".join(f"(?:{_regex_alternation(_marker_case_variants(char))})" for char in term)
    for term in _RAW_MARKER_TERMS
)


def _sql_dollar_quote(value):
    delimiter = "$html_entity$"
    if delimiter in value:
        raise ValueError("HTML entity regex contains the SQL dollar-quote delimiter")
    return f"{delimiter}{value}{delimiter}"


_MARKER_PATTERN_SQL_ARRAY = (
    "ARRAY["
    + ", ".join(
        _sql_dollar_quote(pattern)
        for pattern in ENTITY_AWARE_FAILURE_MARKER_PATTERNS
    )
    + "]::text[]"
)
ENTITY_PATTERN_SOURCE = f"""
                CROSS JOIN (VALUES (
                    {_sql_dollar_quote(HTML_INVALID_NUMERIC_ENTITY_PATTERN)}::text,
                    {_sql_dollar_quote(HTML_WHITESPACE_ENTITY_PATTERN)}::text,
                    {_sql_dollar_quote(HTML_WHITESPACE_ENTITY_PREFILTER_PATTERN)}::text,
                    {_sql_dollar_quote(HTML_NUMERIC_ENTITY_PATTERN)}::text,
                    {_sql_dollar_quote(HTML_TWO_CHAR_ENTITY_PATTERN)}::text,
                    {_sql_dollar_quote(HTML_ONE_CHAR_ENTITY_PATTERN)}::text,
                    {_MARKER_PATTERN_SQL_ARRAY},
                    {_sql_dollar_quote(FAILURE_MARKER_PREFILTER_PATTERN)}::text
                )) AS entity_patterns(
                    invalid_numeric,
                    whitespace_entity,
                    whitespace_prefilter,
                    numeric_entity,
                    two_char_entity,
                    one_char_entity,
                    marker_patterns,
                    marker_prefilter
                )
"""


def _normalized_policy_sql(source, limit):
    def whitespace_entity_surrogate(expression):
        common_whitespace_replaced = (
            "REPLACE(REPLACE("
            f"{expression}, '&nbsp;', ' '"
            "), '&nbsp', ' ')"
        )
        return (
            "CASE WHEN "
            f"{common_whitespace_replaced} "
            "~ entity_patterns.whitespace_prefilter "
            "THEN REGEXP_REPLACE("
            f"{common_whitespace_replaced}, "
            "entity_patterns.whitespace_entity, ' ', 'g'"
            ") ELSE "
            f"{common_whitespace_replaced} END"
        )

    stripped_expression = (
        "REGEXP_REPLACE("
        f"{source}, '<[^>]+>', ' ', 'g'"
        ")"
    )
    common_invalid_barriered = (
        "CASE WHEN STRPOS("
        f"{stripped_expression}, '&#1;'"
        ") = 0 THEN "
        f"{stripped_expression} "
        "ELSE REPLACE("
        f"{stripped_expression}, '&#1;', "
        f"'{HTML_INVALID_NUMERIC_BARRIER}'"
        ") END"
    )
    entity_expression = (
        "CASE WHEN "
        f"{common_invalid_barriered} ~ entity_patterns.invalid_numeric "
        "THEN REGEXP_REPLACE("
        f"{common_invalid_barriered}, entity_patterns.invalid_numeric, "
        f"'{HTML_INVALID_NUMERIC_BARRIER}', 'g'"
        ") ELSE "
        f"{common_invalid_barriered} END"
    )
    entity_expression = whitespace_entity_surrogate(entity_expression)
    entity_expression = f"REPLACE({entity_expression}, '&#69;', 'x')"
    entity_expression = (
        "REGEXP_REPLACE("
        f"{entity_expression}, entity_patterns.numeric_entity, 'x', 'g'"
        ")"
    )
    entity_expression = (
        "REGEXP_REPLACE("
        f"{entity_expression}, "
        f"'(?:{HTML_INVALID_NUMERIC_BARRIER})*[[:space:]]+"
        f"(?:(?:{HTML_INVALID_NUMERIC_BARRIER})+[[:space:]]+)*"
        f"(?:{HTML_INVALID_NUMERIC_BARRIER})*', "
        "' ', 'g'"
        ")"
    )
    entity_expression = (
        "REGEXP_REPLACE("
        f"{entity_expression}, "
        f"'(?:{HTML_INVALID_NUMERIC_BARRIER})+', "
        f"'{HTML_INVALID_NUMERIC_BARRIER}', 'g'"
        ")"
    )
    without_entities = (
        "REGEXP_REPLACE("
        f"{stripped_expression}, '[[:space:]]+', ' ', 'g'"
        ")"
    )
    with_entities = entity_expression
    without_numeric_entities = (
        "REGEXP_REPLACE("
        f"{whitespace_entity_surrogate(stripped_expression)}, "
        "'[[:space:]]+', ' ', 'g'"
        ")"
    )
    entity_source_limit = (
        (limit * HTML_POLICY_SOURCE_UNIT_MAX_LENGTH)
        + HTML_POLICY_SOURCE_UNIT_MAX_LENGTH
        - 1
        if limit
        else 0
    )
    return (
        "CASE WHEN STRPOS("
        f"{stripped_expression}, '&'"
        ") = 0 THEN "
        f"LEFT(BTRIM({without_entities}), {limit}) "
        "ELSE "
        "CASE WHEN STRPOS("
        f"{stripped_expression}, '&#'"
        ") = 0 THEN "
        f"LEFT(BTRIM({without_numeric_entities}), {entity_source_limit}) "
        "ELSE "
        f"LEFT(BTRIM({with_entities}), {entity_source_limit}) "
        "END "
        "END"
    )


def _failure_marker_field_sql(source, *, raw_prefilter=False):
    normalized = (
        "REGEXP_REPLACE("
        "REGEXP_REPLACE("
        f"COALESCE({source}, ''), '<[^>]+>', ' ', 'g'"
        "), '[[:space:]]+', ' ', 'g'"
        ")"
    )
    check = (
        "(CASE WHEN "
        f"{normalized} ~ entity_patterns.marker_prefilter "
        "THEN "
        f"{normalized} ~ ANY(entity_patterns.marker_patterns) "
        "ELSE FALSE END)"
    )
    if not raw_prefilter:
        return check
    raw = f"COALESCE({source}, '')"
    return (
        f"(CASE WHEN STRPOS({raw}, '&') > 0 "
        f"OR {raw} ~ {_sql_dollar_quote(_RAW_MARKER_PREFILTER)} "
        f"THEN {check} ELSE FALSE END)"
    )


_POLICY_CONTENT_SQL = _normalized_policy_sql("COALESCE(content, '')", 2000)
_POLICY_META_SQL = _normalized_policy_sql(
    "COALESCE(NULLIF(meta_description, ''), NULLIF(excerpt, ''), '')",
    400,
)
_POLICY_ZH_META_SQL = _normalized_policy_sql(
    "COALESCE(NULLIF(meta_description, ''), NULLIF(excerpt, ''), '')",
    240,
)
_POLICY_TRANSLATION_BODY_SQL = {
    lang: _normalized_policy_sql(
        "COALESCE("
        f"NULLIF(translations #>> '{{{lang},html_content}}', ''), "
        f"NULLIF(translations #>> '{{{lang},content}}', ''), "
        f"NULLIF(translations #>> '{{{lang},body}}', ''), "
        "''"
        ")",
        body_limit,
    )
    for lang, body_limit in (("en", 1600), ("ja", 1000), ("ko", 1000))
}
_POLICY_TRANSLATION_META_SQL = {
    lang: _normalized_policy_sql(
        "COALESCE("
        f"NULLIF(translations #>> '{{{lang},meta_description}}', ''), "
        f"NULLIF(translations #>> '{{{lang},metaDescription}}', ''), "
        f"NULLIF(translations #>> '{{{lang},description}}', ''), "
        f"NULLIF(translations #>> '{{{lang},excerpt}}', ''), "
        "''"
        ")",
        240,
    )
    for lang in ("en", "ja", "ko")
}


def _summary_policy_fields(*, raw_prefilter=False):
    marker_checks = " OR ".join(
        _failure_marker_field_sql(field, raw_prefilter=raw_prefilter)
        for field in ("title", "excerpt", "meta_description", "content", "translations::text")
    )
    return f"""
                    {_POLICY_CONTENT_SQL} AS policy_content,
                    {_POLICY_META_SQL} AS policy_meta_description,
                    status,
                    jsonb_strip_nulls(jsonb_build_object(
                        'en', jsonb_strip_nulls(jsonb_build_object(
                            'title', translations #> '{{en,title}}',
                            'html_content', {_POLICY_TRANSLATION_BODY_SQL['en']},
                            'meta_description', {_POLICY_TRANSLATION_META_SQL['en']},
                            'seo_reviewed', translations #> '{{en,seo_reviewed}}'
                        )),
                        'zh', jsonb_strip_nulls(jsonb_build_object(
                            'title', title,
                            'html_content', {_POLICY_CONTENT_SQL},
                            'meta_description', {_POLICY_ZH_META_SQL},
                            'seo_reviewed', translations #> '{{zh,seo_reviewed}}'
                        )),
                        'ja', jsonb_strip_nulls(jsonb_build_object(
                            'title', translations #> '{{ja,title}}',
                            'html_content', {_POLICY_TRANSLATION_BODY_SQL['ja']},
                            'meta_description', {_POLICY_TRANSLATION_META_SQL['ja']},
                            'seo_reviewed', translations #> '{{ja,seo_reviewed}}'
                        )),
                        'ko', jsonb_strip_nulls(jsonb_build_object(
                            'title', translations #> '{{ko,title}}',
                            'html_content', {_POLICY_TRANSLATION_BODY_SQL['ko']},
                            'meta_description', {_POLICY_TRANSLATION_META_SQL['ko']},
                            'seo_reviewed', translations #> '{{ko,seo_reviewed}}'
                        ))
                    )) AS locale_policy_translations,
                    ({marker_checks}) AS locale_policy_failure_marker
"""


SUMMARY_POLICY_FIELDS = _summary_policy_fields()
INDEXING_POLICY_FIELDS = _summary_policy_fields(raw_prefilter=True)

def clear_indexing_article_summaries_cache():
    with _indexing_article_summaries_cache_lock:
        _indexing_article_summaries_cache.clear()


def _cached_indexing_article_summaries(limit, now):
    cached = _indexing_article_summaries_cache.get(limit)
    if cached is None:
        return None
    cached_at, summaries = cached
    if now - cached_at >= INDEXING_SUMMARY_CACHE_TTL:
        return None
    return summaries


def _fetch_indexing_article_summaries(limit):
    conn = None
    try:
        conn = get_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    slug,
                    title,
                    category,
                    cover_image,
                    updated_at,
""" + INDEXING_POLICY_FIELDS + """
                FROM articles
""" + ENTITY_PATTERN_SOURCE + """
                WHERE status = 'published'
                  AND slug IS NOT NULL
                  AND BTRIM(slug) <> ''
                ORDER BY date DESC
                LIMIT %s
                """,
                (limit,),
            )
            return [
                _map_indexing_summary_row(row)
                for row in cur.fetchall()
            ]
    except Exception as e:
        L.error(f"load_indexing_article_summaries failed: {e}")
        raise
    finally:
        if conn is not None:
            release_connection(conn)


def load_indexing_article_summaries(limit: int = 45000):
    normalized_limit = max(1, min(int(limit), 45000))
    if os.getenv('PUBLIC_CACHE_REDIS_URL'):
        from public_cache import cached

        def load():
            summaries = _fetch_indexing_article_summaries(normalized_limit)
            for entry in summaries:
                if isinstance(entry.get('updatedAt'), datetime):
                    entry['updatedAt'] = entry['updatedAt'].isoformat()
            return summaries

        return cached(f'indexing:{normalized_limit}', INDEXING_SUMMARY_CACHE_TTL, load)
    cached = _cached_indexing_article_summaries(
        normalized_limit,
        time.monotonic(),
    )
    if cached is not None:
        return cached

    with _indexing_article_summaries_cache_lock:
        cached = _cached_indexing_article_summaries(
            normalized_limit,
            time.monotonic(),
        )
        if cached is not None:
            return cached

        summaries = _fetch_indexing_article_summaries(normalized_limit)
        _indexing_article_summaries_cache[normalized_limit] = (
            time.monotonic(),
            summaries,
        )
        return summaries


def load_article_summaries(limit: int = 60, offset: int = 0, categories: list = None):
    """加载文章摘要列表，支持分页和分类过滤。
    - limit/offset：分页参数，默认取最新 60 篇
    - categories：分类过滤列表（如 ['Anime News', 'Release Dates']），None 则不过滤
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            SELECT_COLS = """
                SELECT
                    id,
                    slug,
                    title,
                    excerpt,
                    category,
                    cover_image,
                    date,
                    read_time,
                    jsonb_strip_nulls(jsonb_build_object(
                        'en', jsonb_strip_nulls(jsonb_build_object(
                            'title', translations #> '{en,title}',
                            'excerpt', COALESCE(translations #> '{en,excerpt}', translations #> '{en,meta_description}')
                        )),
                        'zh', jsonb_strip_nulls(jsonb_build_object(
                            'title', translations #> '{zh,title}',
                            'excerpt', COALESCE(translations #> '{zh,excerpt}', translations #> '{zh,meta_description}')
                        )),
                        'ja', jsonb_strip_nulls(jsonb_build_object(
                            'title', translations #> '{ja,title}',
                            'excerpt', COALESCE(translations #> '{ja,excerpt}', translations #> '{ja,meta_description}')
                        )),
                        'ko', jsonb_strip_nulls(jsonb_build_object(
                            'title', translations #> '{ko,title}',
                            'excerpt', COALESCE(translations #> '{ko,excerpt}', translations #> '{ko,meta_description}')
                        ))
                    )) AS translations,
                    views,
""" + SUMMARY_POLICY_FIELDS + """
                FROM articles
""" + ENTITY_PATTERN_SOURCE
            if categories:
                cur.execute(
                    SELECT_COLS + """
                WHERE status = 'published'
                  AND category = ANY(%s)
                ORDER BY date DESC
                LIMIT %s OFFSET %s
            """,
                    (list(categories), limit, offset)
                )
            else:
                cur.execute(
                    SELECT_COLS + """
                WHERE status = 'published'
                ORDER BY date DESC
                LIMIT %s OFFSET %s
            """,
                    (limit, offset)
                )
            return [_map_summary_row(r) for r in cur.fetchall()]
    except Exception as e:
        L.error(f"load_article_summaries 失败: {e}")
        return []
    finally:
        release_connection(conn)


def _article_search_statement(query, lang, limit, *, legacy=False):
    """Build the real query used by the endpoint and by the EXPLAIN benchmark."""
    select = """
                SELECT
                    id,
                    slug,
                    title,
                    excerpt,
                    category,
                    cover_image,
                    date,
                    read_time,
                    jsonb_strip_nulls(jsonb_build_object(
                        'en', jsonb_strip_nulls(jsonb_build_object(
                            'title', translations #> '{en,title}',
                            'excerpt', COALESCE(translations #> '{en,excerpt}', translations #> '{en,meta_description}')
                        )),
                        'zh', jsonb_strip_nulls(jsonb_build_object(
                            'title', translations #> '{zh,title}',
                            'excerpt', COALESCE(translations #> '{zh,excerpt}', translations #> '{zh,meta_description}')
                        )),
                        'ja', jsonb_strip_nulls(jsonb_build_object(
                            'title', translations #> '{ja,title}',
                            'excerpt', COALESCE(translations #> '{ja,excerpt}', translations #> '{ja,meta_description}')
                        )),
                        'ko', jsonb_strip_nulls(jsonb_build_object(
                            'title', translations #> '{ko,title}',
                            'excerpt', COALESCE(translations #> '{ko,excerpt}', translations #> '{ko,meta_description}')
                        ))
                    )) AS translations,
                    views,
""" + SUMMARY_POLICY_FIELDS + """
                FROM articles
""" + ENTITY_PATTERN_SOURCE
    pattern = f"%{query}%"
    if not legacy and lang == "en":
        return select + """
                CROSS JOIN (SELECT websearch_to_tsquery('english'::regconfig, %s) AS terms) search_query
                WHERE status = 'published' AND search_en @@ search_query.terms
                ORDER BY ts_rank(search_en, search_query.terms) DESC,
                         date DESC NULLS LAST, created_at DESC
                LIMIT %s
                """, (query, limit)
    if not legacy and lang in {"zh", "ja", "ko"}:
        # The only interpolated identifier is selected from the trusted locale set.
        column = f"search_{lang}"
        return select + f"""
                WHERE status = 'published'
                  AND ({column} %%> %s OR {column} ILIKE %s)
                ORDER BY ({column} ILIKE %s) DESC,
                         word_similarity(%s, {column}) DESC,
                         date DESC NULLS LAST, created_at DESC
                LIMIT %s
                """, (query, pattern, pattern, query, limit)
    return select + """
                WHERE status = 'published'
                  AND (
                    title ILIKE %s
                    OR slug ILIKE %s
                    OR excerpt ILIKE %s
                    OR category ILIKE %s
                    OR meta_description ILIKE %s
                    OR content ILIKE %s
                    OR keywords::text ILIKE %s
                    OR translations::text ILIKE %s
                  )
                ORDER BY
                  CASE
                    WHEN title ILIKE %s OR translations::text ILIKE %s THEN 0
                    WHEN slug ILIKE %s THEN 1
                    WHEN excerpt ILIKE %s OR meta_description ILIKE %s THEN 2
                    WHEN category ILIKE %s OR keywords::text ILIKE %s THEN 3
                    ELSE 4
                  END,
                  date DESC NULLS LAST,
                  created_at DESC
                LIMIT %s
                """, (pattern,) * 15 + (limit,)


def search_articles(query: str, lang: str = "zh", limit: int = 30):
    """Search published summaries while supporting databases without the new indexes."""
    query = (query or "").strip()[:120]
    if not query:
        return []
    lang = (lang or "").strip().lower()
    limit = max(1, min(int(limit or 30), 60))
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            try:
                cur.execute(*_article_search_statement(query, lang, limit))
            except (UndefinedColumn, UndefinedFunction):
                if lang not in {"en", "zh", "ja", "ko"}:
                    raise
                conn.rollback()
                L.warn(f"Indexed article search unavailable for {lang}; falling back to ILIKE")
                cur.execute(*_article_search_statement(query, lang, limit, legacy=True))
            return [_map_summary_row(r) for r in cur.fetchall()]
    except Exception as e:
        L.error(f"search_articles failed: {e}")
        return []
    finally:
        release_connection(conn)



def save_draft(article: dict):
    return publish_article(dict(article, status="draft"))


def save_quality_audit(cur, article_slug: str, audit: dict):
    """Persist one quality decision inside the caller's transaction."""
    import json
    from generation_policy import recover_optional_json

    safe_audit, _ = recover_optional_json(audit)
    audit = safe_audit if isinstance(safe_audit, dict) else {}

    def strict(value):
        safe, _ = recover_optional_json(value)
        return json.dumps(safe, ensure_ascii=False, allow_nan=False)

    cur.execute(
        """
        INSERT INTO article_quality_audits
            (article_slug, score, verdict, dimensions, vetoes, reasons,
             top_fixes, model_version, evaluated_at, judge_evidence,
             indexing_value_summary, recommended_action, required_changes,
             research_run_id, prompt_version, model_name, article_fingerprint, audit_payload)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (
            article_slug,
            int(audit["score"]) if audit.get("score") is not None else None,
            str(audit.get("verdict") or "BLOCK"),
            strict(audit.get("dimensions") or {}),
            strict(audit.get("vetoes") or []),
            strict(audit.get("reasons") or []),
            strict(audit.get("top_fixes") or []),
            str(audit.get("model_version") or "legacy"),
            audit.get("evaluated_at"),
            strict(audit["judge_evidence"]) if audit.get("judge_evidence") is not None else None,
            audit.get("indexing_value_summary"), audit.get("recommended_action"),
            strict(audit["required_changes"]) if audit.get("required_changes") is not None else None,
            audit.get("research_run_id"), audit.get("prompt_version"), audit.get("model_name"),
            audit.get("article_fingerprint"), strict(audit),
        ),
    )
    row = cur.fetchone()
    return row[0] if row and type(row[0]) is int else None


def _reviewed_audit(article):
    """Validate the attached review without inventing a substitute AI judgment."""
    from review_protocol import _ServerReviewDiagnostic, _ServerReviewTrace
    raw = article.get("quality_audit")
    diagnostic = article.get("_server_review_diagnostic")
    trusted_failure = isinstance(diagnostic, _ServerReviewDiagnostic)
    if not trusted_failure:
        diagnostic = article.get("_server_review_trace")
    trusted_trace = isinstance(diagnostic, _ServerReviewTrace)
    try:
        if trusted_failure:
            raise AgentContractError("controller could not complete the independent review")
        # The contract normalizer generates a new evaluated_at; it cannot stand
        # in for the original independent review's required server metadata.
        if not isinstance(raw, dict):
            raise AgentContractError("review metadata is unavailable")
        for key, max_length in (("prompt_version", 80), ("model_name", 120)):
            value = raw.get(key)
            if not isinstance(value, str) or not value.strip() or len(value) > max_length:
                raise AgentContractError("review " + key + " is unavailable")
        evaluated = raw.get("evaluated_at")
        if not isinstance(evaluated, str):
            raise AgentContractError("original review time is unavailable")
        try:
            datetime.fromisoformat(evaluated.replace("Z", "+00:00"))
        except ValueError as exc:
            raise AgentContractError("original review time is invalid") from exc
        if not raw.get("prompt_version") or not raw.get("evaluated_at"):
            raise AgentContractError("review metadata is unavailable")
        audit = validate_quality_judgment(raw)
        if raw.get("article_fingerprint") != article_review_fingerprint(article):
            raise AgentContractError("review binding is stale")
        for key in ("prompt_version", "article_fingerprint", "model_name", "evaluated_at", "research_run_id",
                    "review_actions", "verification_refs", "budget_usage"):
            if key in raw:
                audit[key] = copy.deepcopy(raw[key])
        if trusted_trace and diagnostic.get("article_fingerprint") == raw.get("article_fingerprint"):
            if "claim_checks" in diagnostic:
                audit["claim_checks"] = copy.deepcopy(diagnostic["claim_checks"])
        audit["review_available"] = True
        return audit
    except (AgentContractError, TypeError, AttributeError) as exc:
        audit = {"score": None, "verdict": "UNAVAILABLE", "dimensions": {}, "vetoes": [],
                "reasons": ["AI review unavailable: " + str(exc)], "top_fixes": ["Obtain a fresh independent review"],
                "review_available": False, "model_version": "ai-review-unavailable",
                "diagnostic_type": "quality_unavailable",
                # This is the server's unavailable-review decision time, not an AI evaluation.
                "evaluated_at": datetime.now(timezone.utc).isoformat()}
        if trusted_trace:
            for key in ("review_actions", "verification_refs", "budget_usage", "prompt_version",
                        "article_fingerprint", "failure_category", "model_name"):
                if key in diagnostic:
                    audit[key] = copy.deepcopy(diagnostic[key])
            try:
                matches = diagnostic.get("article_fingerprint") == article_review_fingerprint(article)
            except (AgentContractError, TypeError, ValueError):
                matches = False
            audit["review_binding_matches"] = matches
            if not matches:
                audit["reasons"].append("Diagnostic review binding does not match the current article")
        return audit


_PERSISTED_FIELDS = ("slug", "title", "content", "excerpt", "category", "status", "keywords",
                     "translations", "schema_data", "author", "cover_image", "date", "read_time", "meta_description")


class _ServerUpdateTarget(dict):
    """Non-JSON capability created only by a published-target server read."""


class _ServerDraftSource(dict):
    """Manual review source version, constructed only by the internal draft getter."""


class _ServerHistoryReceipt(dict):
    """Private detached history/audit metadata, never accepted from JSON."""


def _history_receipt(session, target=None):
    context = session.public_context()
    body = (dict(slug=target["slug"], title=target.get("title", ""),
                 content=target.get("content", ""), truncated=not target.get("body_complete"))
            if isinstance(target, _ServerUpdateTarget) else None)
    transport = build_history_context(context["articles"], target=body)
    meta = transport["related_articles_context"]
    receipt = _ServerHistoryReceipt(history_status=context["status"],
        history_search_count=context["search_count"], history_total_count=meta["total_count"],
        history_included_count=meta["included_count"], history_omitted_count=meta["omitted_count"],
        history_summary_chars=meta["summary_chars"], history_target_chars=meta["target_chars"])
    usage = session.prompt_usage()
    receipt['history_stage_usage'] = usage
    receipt['history_statistics_basis'] = 'session_snapshot_no_prompt'
    for stage in ('write', 'review', 'research'):
        if usage[stage]:
            actual = usage[stage][-1]
            receipt.update(history_statistics_basis=stage,
                history_total_count=actual['observed_count'], history_included_count=actual['input_article_count'],
                history_omitted_count=actual['omitted_count'], history_summary_chars=actual['summary_json_chars'],
                history_target_chars=actual['target_json_chars'])
            break
    if isinstance(target, _ServerUpdateTarget):
        version = target.get("updated_at")
        receipt.update(canonical_target_slug=target["slug"],
            canonical_target_version=version.isoformat() if hasattr(version, "isoformat") else str(version),
            canonical_target_complete=target.get("body_complete") is True)
    return receipt


async def publish_draft_fresh(slug, generator_factory=None):
    from manual_publishing import publish_draft_fresh as fresh
    return await fresh(slug, generator_factory=generator_factory)


def public_article_payload(article):
    fields = ("id", "slug", "title", "content", "excerpt", "category", "status", "author",
              "coverImage", "date", "readTime", "metaDescription", "keywords", "translations",
              "schemaData", "views", "availableLangs", "indexableLangs", "canonicalLang")
    return {key: copy.deepcopy(article[key]) for key in fields if key in article}


def update_article_fields(slug, body, *, expected_version=None):
    """Partial public edits invalidate only the locale evidence they actually touch."""
    aliases = {"coverImage": "cover_image", "metaDescription": "meta_description",
               "schemaData": "schema_data", "readTime": "read_time"}
    allowed = {"title", "content", "excerpt", "category", "cover_image", "meta_description",
               "schema_data", "keywords", "author", "read_time", "translations"}
    changes = {aliases.get(key, key): copy.deepcopy(value) for key, value in body.items()
               if aliases.get(key, key) in allowed}
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"{SELECT_ALL} WHERE slug = %s FOR UPDATE", (slug,))
            row = cur.fetchone()
            if row is None:
                raise ValueError("Article not found")
            current = dict(zip(ARTICLE_COLUMNS, row))
            if expected_version is not None and current.get("updated_at") != expected_version:
                raise ValueError("Article changed while the cover edit was pending")
            translations = copy.deepcopy(current.get("translations") or {})
            touched = set()
            locale_changes = changes.pop("translations", None)
            if locale_changes is not None:
                if not isinstance(locale_changes, dict):
                    raise ValueError("translations must be an object")
                for lang, fields in locale_changes.items():
                    if lang not in ("en", "zh", "ja", "ko") or not isinstance(fields, dict):
                        raise ValueError("Invalid translation locale")
                    public_fields = {key: value for key, value in fields.items() if key in
                                     ("title", "html_content", "content", "body", "excerpt",
                                      "meta_description", "metaDescription", "description")}
                    existing = translations.get(lang) if isinstance(translations.get(lang), dict) else {}
                    if any(existing.get(key) != value for key, value in public_fields.items()):
                        translations[lang] = dict(existing, **public_fields)
                        touched.add(lang)
            changes = {key: value for key, value in changes.items() if current.get(key) != value}
            if set(changes) & {"title", "content", "excerpt", "meta_description"}:
                touched.add("zh")
            if set(changes) & {"cover_image", "category", "schema_data", "keywords", "author", "read_time"}:
                touched.update(translations)
                touched.update(("en", "zh"))
            for lang in touched:
                if not isinstance(translations.get(lang), dict):
                    translations[lang] = {}
                translations[lang]["seo_reviewed"] = False
            if touched:
                changes["translations"] = translations
            if changes:
                fields = tuple(changes)
                values = tuple(json.dumps(changes[key], ensure_ascii=False) if key in ("translations", "schema_data")
                               else changes[key] for key in fields)
                cur.execute(f"""UPDATE articles SET {', '.join(key + ' = %s' for key in fields)},
                    updated_at = CURRENT_TIMESTAMP WHERE slug = %s""", values + (slug,))
            conn.commit()
        clear_indexing_article_summaries_cache()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        release_connection(conn)


def _persistence_values(article):
    from generation_policy import recover_optional_json
    values = []
    for key in _PERSISTED_FIELDS:
        value = article.get(key)
        if key in ("translations", "schema_data"):
            safe, _ = recover_optional_json(value or {})
            value = json.dumps(safe, ensure_ascii=False, allow_nan=False)
        values.append(value)
    return tuple(values)


def _invalidate_review(article, audit, reason):
    for lang in ("en", "zh"):
        article.setdefault("translations", {}).setdefault(lang, {})["seo_reviewed"] = False
    article["status"] = "draft"
    audit["binding_valid"] = False
    audit["reasons"].append(reason)
    audit["top_fixes"].append("Obtain a fresh review before publishing this revision")


def _revision_slug(slug, suffix=None):
    tail = '-revision-' + (suffix or uuid.uuid4().hex[:12])
    return str(slug or 'article')[:255 - len(tail)].rstrip('-') + tail


def publish_article(article: dict):
    from harness_trace import trace_run, trace_span
    with trace_run('manual'):
        with trace_span('publish', slug=article.get('slug'),
                        research_run_id=article.get('research_run_id')) as span:
            saved = _publish_article(article)
            span.update(slug=saved.get('slug'), result_status=saved.get('status'))
            return saved


def _publish_article(article: dict):
    from generation_policy import recover_optional_json
    prepared = copy.deepcopy(article)
    audit = _reviewed_audit(prepared)
    # Server archive linkage survives judge/model failures without claiming an AI vote.
    if isinstance(article.get("research_run_id"), int):
        audit["research_run_id"] = article["research_run_id"]
    persistence_blockers = []
    for canonical, alias in (("cover_image", "coverImage"), ("schema_data", "schemaData"),
                             ("meta_description", "metaDescription"), ("read_time", "readTime")):
        if canonical in prepared and alias in prepared and prepared[canonical] != prepared[alias]:
            persistence_blockers.append("conflicting_" + alias)
        if canonical not in prepared and alias in prepared:
            prepared[canonical] = prepared[alias]
    repaired_json = False
    for field in ("translations", "schema_data"):
        value = prepared.get(field)
        safe, repaired = recover_optional_json(value)
        if value is not None and not isinstance(value, dict):
            safe, repaired = {}, True
        prepared[field] = safe or {}
        repaired_json = repaired_json or repaired
    if repaired_json:
        persistence_blockers.append("invalid_optional_json")
        # Do not silently retain a SHIP for any changed public snapshot, even if
        # malformed unknown locale metadata was excluded from its fingerprint.
        unavailable = dict(prepared)
        unavailable.pop("quality_audit", None)
        audit = _reviewed_audit(unavailable)
        audit["reasons"].append("invalid_optional_json: unsafe optional JSON omitted from real draft")
        if isinstance(article.get("research_run_id"), int):
            audit["research_run_id"] = article["research_run_id"]
    # The generator finalizes this display date before review. Never silently add
    # today's date to a reviewed snapshot (drafts may retain a null date).
    try:
        value = prepared.get("date")
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("not a finalized display date")
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        persistence_blockers.append("invalid_reviewed_date")
        audit["rejected_public_fields"] = {"date": recover_optional_json(prepared.get("date"))[0]}
        audit["reasons"].append("Unusable draft date retained in private diagnostics: " + str(prepared.get("date")))
        prepared["date"] = None  # nullable DATE; no fallback date or published snapshot mutation
    gate = check_publish_eligibility(prepared)
    if not isinstance(prepared.get("translations"), dict):
        prepared["translations"] = {}
        persistence_blockers.append("invalid_translations")
    for lang in ("en", "zh"):
        if not isinstance(prepared["translations"].get(lang), dict):
            prepared["translations"][lang] = {}
            persistence_blockers.append("invalid_" + lang + "_translation")
    blockers = gate["blockers"] + persistence_blockers
    audit["technical_blockers"] = blockers
    audit["reasons"].extend("Technical gate: " + code for code in blockers)
    audit["top_fixes"].extend("Resolve technical blocker: " + code for code in blockers)
    timing_feedback = date_revision_feedback(gate.get("date_findings", ()))
    if timing_feedback:
        audit["top_fixes"].append(timing_feedback)
    approved = audit["review_available"] and audit["verdict"] == "SHIP" and not blockers
    prepared["status"] = "published" if approved and article.get("status", "published") == "published" else "draft"
    for lang in ("en", "zh"):
        prepared.setdefault("translations", {}).setdefault(lang, {})["seo_reviewed"] = bool(approved)
    audit["binding_valid"] = audit["review_available"] and not persistence_blockers
    receipt = article.get("_history_receipt")
    if isinstance(receipt, _ServerHistoryReceipt):
        audit.update(copy.deepcopy(receipt))
    guard = article.get("_update_target")
    if isinstance(guard, _ServerUpdateTarget) and guard.get("body_complete") is not True:
        _invalidate_review(prepared, audit, "Canonical target context was incomplete; automatic overwrite is forbidden")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            row = None
            independent_revision = False
            was_published = isinstance(article.get('_update_target'), _ServerUpdateTarget)
            import editorial_runtime as runtime
            pipeline_claim = article.get('_generation_claim')
            pipeline_source = None
            pipeline_failure = None
            if pipeline_claim is not None:
                from generation_store import Claim, begin_publication
                if not isinstance(pipeline_claim, Claim):
                    raise ValueError('Invalid generation publication claim')
                pipeline_source = begin_publication(cur, pipeline_claim)
                pipeline_failure = pipeline_claim.artifacts.get('hold')
                independent_revision = True  # never upsert an unrelated draft
            if prepared['status']=='published':
                runtime.guard_publication(cur)
            guard = article.get("_update_target")
            if pipeline_source is not None and isinstance(guard, _ServerUpdateTarget) and prepared['status'] == 'draft':
                audit['canonical_target_slug'] = guard['slug']
                _invalidate_review(prepared, audit, 'Canonical article retained; saved an independent draft')
                prepared['slug'] = _revision_slug(guard['slug'], pipeline_claim.job_id.replace('-', '')[:12])
            source_guard = article.get("_draft_source")
            manual = isinstance(source_guard, _ServerDraftSource)
            source_row = None
            if manual:
                source_slug = source_guard["slug"]
                job_id = source_guard.get('job_id')
                audit["source_draft_slug"] = source_slug
                audit["source_draft_updated_at"] = str(source_guard["updated_at"])
                if article.get("_canonical_target_slug"):
                    audit["canonical_target_slug"] = article["_canonical_target_slug"]
                # Held only in this final, synchronous transaction. Another source
                # edit cannot commit between this comparison and the canonical save.
                cur.execute(f"{SELECT_ALL} WHERE slug = %s FOR UPDATE", (source_slug,))
                source_row = cur.fetchone()
                if source_row is None:
                    raise ValueError("Manual review source no longer exists")
                source = dict(zip(ARTICLE_COLUMNS, source_row))
                was_published = was_published or source.get('published_at') is not None
                if source["status"] != "draft" or source.get("updated_at") != source_guard["updated_at"]:
                    audit["binding_valid"] = False
                    audit["reasons"].append("Manual review source changed; no reviewed content was saved")
                    return _save_manual_diagnostic(cur, conn, source_row, source_slug, audit, job_id=job_id)
                if prepared["status"] != "published":
                    return _save_manual_diagnostic(cur, conn, source_row, source_slug, audit, job_id=job_id)
                if not isinstance(guard, _ServerUpdateTarget):
                    fields = tuple(key for key in _PERSISTED_FIELDS if key not in ("slug", "status"))
                    values = dict(zip(_PERSISTED_FIELDS, _persistence_values(prepared)))
                    cur.execute(f"""UPDATE articles SET
                        {', '.join(key + ' = %s' for key in fields)}, status = 'published',
                        published_at = COALESCE(published_at, CURRENT_TIMESTAMP), updated_at = CURRENT_TIMESTAMP
                        WHERE slug = %s AND status = 'draft' AND updated_at = %s
                        RETURNING {', '.join(ARTICLE_COLUMNS)}""",
                        tuple(values[key] for key in fields) + (source_slug, source_guard["updated_at"]))
                    row = cur.fetchone()
                    if row is None:
                        raise ValueError("Manual review source changed before save")
            if prepared["status"] == "published" and isinstance(guard, _ServerUpdateTarget):
                if (guard.get("slug") == prepared.get("slug") and guard.get("date") == prepared.get("date")
                        and guard.get("updated_at") is not None and guard.get("body_complete") is True):
                    fields = ("title", "content", "excerpt", "category", "keywords", "translations", "schema_data",
                              "author", "cover_image", "read_time", "meta_description")
                    values = dict(zip(_PERSISTED_FIELDS, _persistence_values(prepared)))
                    cur.execute(f"""UPDATE articles SET
                        {', '.join(key + ' = %s' for key in fields)}, updated_at = CURRENT_TIMESTAMP
                        WHERE slug = %s AND status = 'published' AND updated_at = %s
                        RETURNING {', '.join(ARTICLE_COLUMNS)}""",
                        tuple(values[key] for key in fields) + (guard["slug"], guard["updated_at"]))
                    row = cur.fetchone()
                if row is None:
                    if manual:
                        audit["binding_valid"] = False
                        audit["reasons"].append("Canonical target changed; no reviewed content was saved")
                        return _save_manual_diagnostic(cur, conn, source_row, source_guard["slug"], audit, job_id=job_id)
                    independent_revision = True
                    if pipeline_source is not None:
                        pipeline_failure = 'canonical_changed'
                    _invalidate_review(prepared, audit, "Canonical target changed; saved as independent revision: " + str(guard.get("slug")))
                    audit["canonical_target_slug"] = guard.get("slug")
                    prepared["slug"] = _revision_slug(prepared.get("slug"))
            for attempt in range(4):
                if row is not None:
                    break
                if prepared['status']=='published' and (runtime.active() or runtime.current_run()):
                    # Lock the existing row before an upsert; unpublishing does
                    # not erase its first publication timestamp.
                    cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                                ('animepulse:first-publication:'+prepared['slug'],))
                    cur.execute('SELECT status,published_at FROM articles WHERE slug=%s FOR UPDATE',
                                (prepared['slug'],))
                    history = cur.fetchone()
                    was_published = bool(history and (history[0]=='published' or history[1] is not None))
                conflict_sql = "ON CONFLICT (slug) DO NOTHING" if independent_revision else f"""
                    ON CONFLICT (slug) DO UPDATE SET
                        {', '.join(key + ' = EXCLUDED.' + key for key in _PERSISTED_FIELDS if key != 'slug')},
                        published_at = COALESCE(articles.published_at, EXCLUDED.published_at),
                        updated_at = CURRENT_TIMESTAMP
                    WHERE articles.status != 'published'
                """
                cur.execute(f"""
                    INSERT INTO articles ({', '.join(_PERSISTED_FIELDS)}, published_at)
                    VALUES ({', '.join(['%s'] * len(_PERSISTED_FIELDS))},
                            {'CURRENT_TIMESTAMP' if prepared['status'] == 'published' else 'NULL'})
                    {conflict_sql}
                    RETURNING {', '.join(ARTICLE_COLUMNS)}
                """, _persistence_values(prepared))
                row = cur.fetchone()  # fetch before audit SQL resets RETURNING
                if row is None:
                    independent_revision = True
                    audit.setdefault("canonical_target_slug", article.get("slug"))
                    _invalidate_review(prepared, audit, "Published slug collision; canonical was preserved: " + str(article.get("slug")))
                    prepared["slug"] = _revision_slug(article.get("slug"))
            if row is None:
                raise RuntimeError("Revision draft collision retry limit reached")
            if manual and prepared['status'] == 'published' and source_guard.get('job_id'):
                audit['publish_job_id'] = source_guard['job_id']
            if pipeline_source is not None:
                audit['generation_job_id'] = pipeline_claim.job_id
            audit_id = save_quality_audit(cur, prepared["slug"], audit)
            if pipeline_source is not None:
                from generation_store import finish_publication
                finish_publication(cur, pipeline_claim, pipeline_source, slug=prepared['slug'],
                                   status=prepared['status'], audit_id=audit_id, audit=audit,
                                   failure=pipeline_failure)
            if dict(zip(ARTICLE_COLUMNS,row)).get('status')=='published':
                runtime.record_publication(cur,prepared['slug'],
                    is_new=not was_published)
            conn.commit()
            phase = ('new_publication' if not was_published else 'update') if prepared['status'] == 'published' else 'draft'
            _trace_publication_handoff(prepared['slug'], audit, audit_id, prepared['status'], phase=phase)
            saved = _map_row(row, ARTICLE_COLUMNS)
            saved['_new_publication'] = (saved.get('status')=='published'
                                        and not was_published)
            saved["quality_audit"] = audit
            if manual:
                saved["_manual_published"] = True
            if saved["status"] == "published":
                try:
                    if manual and source_guard.get('job_id'):
                        notify_search_engines(saved, wait=True)
                    else:
                        notify_search_engines(saved)
                except Exception as exc:
                    L.warn(f"Index notification failed: {exc}")
            clear_indexing_article_summaries_cache()
            return saved
    except Exception:
        conn.rollback()
        raise
    finally:
        release_connection(conn)


def _save_manual_diagnostic(cur, conn, source_row, source_slug, audit, *, job_id=None):
    """Append evidence without overwriting the current source/canonical content."""
    audit_id = save_quality_audit(cur, source_slug, audit)
    outcome = None
    if job_id:
        from publish_queue import record_review_outcome
        outcome = record_review_outcome(cur, job_id, audit)
    conn.commit()
    saved = _map_row(source_row, ARTICLE_COLUMNS)
    _trace_publication_handoff(source_slug, audit, audit_id, saved.get('status'), phase='diagnostic_only')
    saved["quality_audit"] = audit
    saved["_manual_published"] = False
    if outcome is not None:
        saved['_publish_job_outcome'] = outcome
    return saved


def _trace_publication_handoff(slug, audit, audit_id, status, *, phase):
    from harness_trace import trace_span
    # Only after the transaction commits: observations are not publication authority.
    with trace_span('publication_handoff', slug=slug, audit_id=audit_id,
            research_run_id=audit.get('research_run_id'),
            article_fingerprint=audit.get('article_fingerprint'), verdict=audit.get('verdict'),
            result_status=status, phase=phase):
        pass


def unpublish_article(slug: str):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"""
                UPDATE articles
                SET status = 'draft', updated_at = CURRENT_TIMESTAMP
                WHERE slug = %s
                RETURNING {', '.join(ARTICLE_COLUMNS)}
            """, (slug,))
            conn.commit()
            row = cur.fetchone()
            if row is None:
                raise ValueError(f"Article not found: {slug}")
            L.info(f"[UNPUBLISHED] slug={slug}")
            return _map_row(row, ARTICLE_COLUMNS)
    finally:
        release_connection(conn)


def delete_article(slug: str):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM articles WHERE slug = %s", (slug,))
            if cur.rowcount == 0:
                raise ValueError(f"Article not found: {slug}")
            conn.commit()
            L.warn(f"[DELETED] slug={slug}")
            return True
    finally:
        release_connection(conn)


def get_drafts():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"{SELECT_ALL} WHERE status = 'draft' ORDER BY updated_at DESC")
            return [_map_row(r, ARTICLE_COLUMNS) for r in cur.fetchall()]
    except Exception as e:
        L.error(f"get_drafts 失败: {e}")
        return []
    finally:
        release_connection(conn)


def increment_article_views(slug: str):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE articles SET views = views + 1 WHERE slug = %s", (slug,))
            conn.commit()
    except Exception as e:
        L.error(f"increment_article_views 失败 [{slug}]: {e}")
    finally:
        release_connection(conn)


def get_article(slug: str, background_tasks=None, track_view: bool = True):
    if track_view:
        if background_tasks:
            background_tasks.add_task(increment_article_views, slug)
        else:
            increment_article_views(slug)
        
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"{SELECT_ALL} WHERE slug = %s AND status = 'published'", (slug,))
            row = cur.fetchone()
            return _map_row(row, ARTICLE_COLUMNS) if row else None
    except Exception as e:
        L.error(f"get_article 失败 [{slug}]: {e}")
        return None
    finally:
        release_connection(conn)


def get_unprocessed_scraped_item():
    from editorial_discovery import _ELIGIBLE
    from source_catalog import StoredCandidate
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT id, slug, title, link, date, author, category,
                       cover_image, extra_images, html_content, text_content, keywords,operational_metadata
                FROM scraped_news
                WHERE """+_ELIGIBLE+"""
                ORDER BY created_at DESC
                LIMIT 1
            """)
            row = cur.fetchone()
            if not row:
                return None
            return StoredCandidate({
                "id": row[0], "slug": row[1], "title": row[2],
                "link": row[3], "date": row[4], "author": row[5],
                "category": row[6], "cover_image": row[7],
                "extra_images": row[8] or [],
                "html_content": row[9], "text_content": row[10], "keywords": row[11],
                "operational_metadata": row[12] or {},
            })
    except Exception as e:
        L.error(f"get_unprocessed_scraped_item 失败: {e}")
        return None
    finally:
        release_connection(conn)


def mark_scraped_item_processed(item_id: int, expected_hash=None):
    if not expected_hash or item_id is None: return False
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""UPDATE scraped_news SET is_processed = TRUE,
                operational_metadata=operational_metadata || %s::jsonb WHERE id = %s
                AND operational_metadata->'verified_fetch'->>'sha256'=%s""",
                (json.dumps({'processed_hash':expected_hash}),item_id,expected_hash))
            updated = cur.rowcount == 1
            conn.commit()
            return updated
    finally:
        release_connection(conn)


def _load_update_target(slug, *, history_session):
    """Mint update authority only from an observed, version-bound bounded read."""
    if not isinstance(history_session, HistorySession):
        raise AgentContractError("Update requires a trusted history session")
    values = history_session.target_state(slug)
    if values is None:
        raise AgentContractError("Research update target was not observed")
    if not values.get("body_read") or not str(values.get("content") or "").strip():
        raise AgentContractError("Canonical published body is unavailable")
    value = values.get("original_date")
    date_text = value.isoformat() if hasattr(value, "isoformat") else str(value or "")
    try:
        publish_date = datetime.fromisoformat(date_text.replace("Z", "+00:00")).date().isoformat()
    except ValueError as exc:
        raise AgentContractError("Canonical publish date is unavailable") from exc
    if values.get("updated_at") is None:
        raise AgentContractError("Canonical server version is unavailable")
    return _ServerUpdateTarget(slug=values["slug"], date=publish_date,
        updated_at=values["updated_at"], content=values["content"], title=values["title"],
        body_complete=values.get("body_complete") is True, published_at=values.get("published_at"))


async def _bind_update_target(slug, *, history_session):
    """Read a selected target once through the caller's shared tool/time budget."""
    from agent_harness import AgentHarness, ToolSpec
    if not isinstance(history_session, HistorySession):
        raise AgentContractError("Update requires a trusted history session")
    state = history_session.target_state(slug)
    if state is None:
        raise AgentContractError("Research update target was not observed")
    if not state.get("body_read"):
        runtime = AgentHarness(stage='history', seconds=180, tools={
            'get_site_article': ToolSpec(history_session.get_site_article, 'slug')})
        await runtime.call_tool(dict(action='get_site_article', arguments={'slug': slug},
            reason='Program selected UPDATE_EXISTING target context before writing.'))
    return _load_update_target(slug, history_session=history_session)


async def process_candidate(source, *, generator_factory=None, recent_articles=None,
                            force_draft=False, forced_category=None, mark_processed=True):
    from harness_trace import trace_run, trace_span
    with trace_run('manual'):
        with trace_span('candidate', candidate_id=source.get('id') if isinstance(source, dict) else None) as span:
            saved = await _process_candidate(source, generator_factory=generator_factory,
                recent_articles=recent_articles, force_draft=force_draft,
                forced_category=forced_category, mark_processed=mark_processed)
            if isinstance(saved, dict):
                span.update(slug=saved.get('slug'), result_status=saved.get('status'),
                            research_run_id=saved.get('research_run_id'))
            else:
                span.update(result_status='no_article')
            return saved


async def _prepare_candidate_source(source):
    from source_catalog import prepare_seed,source_retry_eligible
    from editorial_discovery import save_prepared_source
    if not source_retry_eligible(source): return copy.deepcopy(source),True
    item = await asyncio.to_thread(prepare_seed,source)
    if item.get('id') is not None:
        processed = save_prepared_source(item)
        item['_source_previous_hash'] = item['_verified_source']['sha256']
        item['_source_previous_metadata'] = copy.deepcopy(item['operational_metadata'])
    else:
        processed = False
    meta = item.get('operational_metadata') or {}
    return item, processed or bool(meta.get('exhausted'))


async def _research_for_candidate(item, generator, session, *, allow_checkpoint):
    from agent_persistence import (RESEARCH_CHECKPOINT_KEY, RESEARCH_CHECKPOINT_POLICY,
        ResearchCheckpointConflict, claim_research_checkpoint, load_research_checkpoint,
        research_checkpoint_history, research_checkpoint_marker, research_checkpoint_source)
    from agent_prompts import RESEARCH_PROMPT_VERSION
    from harness_trace import trace_span
    from research_agent import ResearchTools, initial_history_observation

    source = research_checkpoint_source(item) if allow_checkpoint else None
    meta = item["operational_metadata"] if source else {}
    marker = meta.get(RESEARCH_CHECKPOINT_KEY)
    with trace_span("research_handoff", candidate_id=item.get("id")) as handoff:
        reason = None
        if RESEARCH_CHECKPOINT_KEY in meta:
            if not isinstance(marker, dict) or marker.get("source") != source:
                reason = "source_or_marker_changed"
            elif marker.get("policy") != RESEARCH_CHECKPOINT_POLICY:
                reason = "policy_changed"
            else:
                handoff.update(research_run_id=marker.get("research_run_id"))
                archive = load_research_checkpoint(item["id"], marker)
                if archive is None:
                    reason = "archive_unusable"
                else:
                    # Actual fresh site history, never reconstructed from old tool output.
                    await initial_history_observation(item, ResearchTools(history_session=session))
                    old_dossier, expires_at = archive
                    history = research_checkpoint_history(session)
                    if not history or history != marker.get("history"):
                        reason = "history_changed"
                    else:
                        outcome = claim_research_checkpoint(item["id"], marker, expires_at=expires_at)
                        if outcome == "claimed":
                            handoff.update(decision=old_dossier["decision"], result_status="checkpoint_hit")
                            return old_dossier, marker["research_run_id"]
                        if outcome == "conflict":
                            handoff.update(result_status="checkpoint_conflict", failure_category="source_or_marker_changed")
                            return None
                        reason = "archive_expired"
            handoff.update(result_status="checkpoint_miss", failure_category=reason)

        dossier = validate_research_dossier(await generator._research_candidate(item, history_session=session))
        history = None
        if source and dossier["decision"] == "WRITE_NEW":
            if dossier.get("prompt_version") == RESEARCH_PROMPT_VERSION:
                history = research_checkpoint_history(session, dossier=dossier)
            try:
                research_run_id = save_research_run(item, dossier, handoff_source=source, checkpoint_history=history)
            except ResearchCheckpointConflict:
                handoff.update(result_status="checkpoint_conflict", failure_category="source_or_marker_changed")
                return None
            if history:
                marker = research_checkpoint_marker(research_run_id, source, history)
                handoff.update(research_run_id=research_run_id, decision=dossier["decision"],
                               result_status="checkpoint_saved")
                if claim_research_checkpoint(item["id"], marker) != "claimed":
                    handoff.update(result_status="checkpoint_conflict", failure_category="source_or_marker_changed")
                    return None
        else:
            research_run_id = save_research_run(item, dossier)

        status = "checkpoint_miss" if reason else "checkpoint_saved" if history else "fresh_research"
        handoff.update(research_run_id=research_run_id, decision=dossier["decision"], result_status=status)
        return dossier, research_run_id


async def _process_candidate(source, *, generator_factory=None, recent_articles=None,
                             force_draft=False, forced_category=None, mark_processed=True):
    """Run one candidate through research, generation, review and persistence.

    CLI entry points use this same processor as the scheduled pipeline.  A
    forced draft still performs the real research/judge work, but cannot mark
    the source processed, notify indexers, or warm a public page.
    """
    if not agentic_seo_enabled():
        L.warn("Agentic SEO is disabled; candidate processor stopped.")
        return None
    if not isinstance(source, dict):
        raise AgentContractError("candidate source must be an object")
    item = copy.deepcopy(source)
    if forced_category is not None:
        item["category"] = str(forced_category).strip()
        if not item["category"]:
            raise AgentContractError("forced_category must be non-empty")
    session = HistorySession()
    generator = (generator_factory or AIGenerator)()
    try:
        import editorial_runtime as runtime
        item, skip = await _prepare_candidate_source(item)
        if skip: return []
        source_hash = item['_verified_source']['sha256']
        run = runtime.current_run()
        researched = await _research_for_candidate(item, generator, session, allow_checkpoint=bool(
            run and run['kind'] == 'publish' and mark_processed and not force_draft
            and forced_category is None and not item.get('_trusted_direct'),
        ))
        if researched is None:
            return []
        dossier, research_run_id = researched
        from harness_trace import trace_span
        if dossier["decision"] == "ABANDON":
            L.info("Research ABANDON: " + dossier["reasoning_summary"])
            if mark_processed and not force_draft and source.get("id") is not None:
                mark_scraped_item_processed(source["id"],source_hash)
            return []
        target = None
        if dossier["decision"] == "UPDATE_EXISTING":
            target = await _bind_update_target(dossier["existing_article_slug"], history_session=session)
            item["existing_publish_date"] = target["date"]
        final_article = None
        generation_error = None
        for phase in range(2):  # at most one editorial revision
            generated = False
            for attempt in range(1, 4):  # format/translation retries have a separate budget
                try:
                    kwargs = {"research_dossier": dossier, "history_session": session}
                    if forced_category is not None:
                        # Preserve compatibility with injected legacy test/CLI
                        # generators while the production AIGenerator binds the
                        # category before its gate and judge.
                        import inspect
                        parameters = inspect.signature(generator.generate_article).parameters
                        if ("forced_category" in parameters
                                or any(parameter.kind == inspect.Parameter.VAR_KEYWORD
                                       for parameter in parameters.values())):
                            kwargs["forced_category"] = forced_category
                    with trace_span('generation', research_run_id=research_run_id,
                                    phase=phase, attempt=attempt):
                        final_article = await generator.generate_article(item, **kwargs)
                    generated = True
                    break
                except AgentContractError as exc:
                    generation_error = exc
                    from review_protocol import attach_review_diagnostic
                    # Judge already exhausted its own contract budget. Never semantic retry.
                    if isinstance(getattr(exc, "article", None), dict):
                        final_article = copy.deepcopy(exc.article)
                    if final_article is not None:
                        final_article["status"] = "draft"
                        final_article.pop("quality_audit", None)
                        attach_review_diagnostic(final_article, exc)
                    L.warn(f"AI contract unavailable: {exc}")
                    break
                except GenerationAuditError as exc:
                    generation_error = exc
                    if isinstance(getattr(exc, "article", None), dict):
                        final_article = copy.deepcopy(exc.article)
                    if attempt < 3:
                        item = add_generation_retry_feedback(item, exc, attempt + 1)
                    else:
                        L.warn(f"Format/translation attempts exhausted: {exc}")
                        if final_article is not None:
                            final_article["status"] = "draft"
                            final_article.pop("quality_audit", None)
            if not generated:
                break
            audit = _reviewed_audit(final_article)
            timing_feedback = date_revision_feedback(
                (final_article.get("technical_publish_gate") or {}).get("date_findings", ()),
            )
            verdict = audit["verdict"]
            if audit["review_available"] and phase == 0 and (
                verdict == "REVIEW" or (verdict == "SHIP" and timing_feedback)
            ):
                feedback = build_quality_retry_feedback(audit) if verdict == "REVIEW" else ""
                item = add_generation_retry_feedback(
                    item, RuntimeError("\n".join(part for part in (feedback, timing_feedback) if part)), 1,
                )
                continue
            final_article["status"] = (
                "published" if audit["review_available"] and verdict == "SHIP" and not timing_feedback else "draft"
            )
            break
        if final_article is None:
            L.warn("Generation returned no actual draft; no fabricated failure article saved.")
            if source.get('id') is not None:
                from editorial_discovery import defer_source
                defer_source(source['id'],error=generation_error,expected_hash=source_hash)
            return None
        if target:
            final_article["_update_target"] = target
        final_article["_history_receipt"] = _history_receipt(session, target)
        final_article["research_run_id"] = research_run_id
        if isinstance(final_article.get("quality_audit"), dict):
            final_article["quality_audit"]["research_run_id"] = research_run_id
        if force_draft:
            final_article["status"] = "draft"
        saved = publish_article(final_article)
    except Exception as exc:
        if source.get('id') is not None:
            from editorial_discovery import defer_source
            try: defer_source(source['id'],error=exc,expected_hash=locals().get('source_hash'))
            except Exception as marker_error: L.warn(f'Source retry marker failed: {marker_error}')
        L.error(f"Pipeline failed before a saved result was returned: {exc}")
        return []

    # Publication has returned its committed server result. Auxiliary failures
    # must neither hide that result nor claim the transaction had no effects.
    if mark_processed and not force_draft and source.get("id") is not None:
        try:
            if saved.get('status')=='draft' and not saved.get('quality_audit',{}).get('review_available'):
                from editorial_discovery import defer_source
                defer_source(source['id'],draft_slug=saved['slug'],expected_hash=source_hash)
            else:
                if mark_scraped_item_processed(source["id"],source_hash) is False:
                    L.warn(f"Article {saved.get('slug')} already saved; source version changed, not marked processed")
        except Exception as exc:
            L.warn(f"Article {saved.get('slug')} already saved ({saved.get('status')}); "
                   f"source processed marker failed: {exc}")
    if not force_draft and saved.get("status") == "published":
        try:
            _warm_published_article(saved["slug"])
        except Exception as exc:
            L.warn(f"Article {saved.get('slug')} already saved ({saved.get('status')}); "
                   f"cache warm scheduling failed: {exc}")
    return saved


async def run_pipeline(tier_mode="default", authorized=False, generator_factory=None):
    from harness_trace import trace_run, trace_span
    with trace_run('manual'):
        with trace_span('pipeline'):
            return await _run_pipeline(tier_mode, authorized, generator_factory)


async def _run_pipeline(tier_mode="default", authorized=False, generator_factory=None):
    if not agentic_seo_enabled():
        L.warn("Agentic SEO is disabled; pipeline stopped.")
        return []
    if not authorized and not enabled("AUTO_PUBLISH_ENABLED"):
        L.warn("Automatic publishing is disabled.")
        return []
    import editorial_runtime as runtime
    if runtime.active():
        return await _run_editorial_pipeline(generator_factory)
    L.section("Agentic research and independent review pipeline")
    if tier_mode == "tier1":
        scrape_tier1()
    else:
        scrape_all_news()
    source = get_unprocessed_scraped_item()
    if not source:
        return []
    try:
        saved = await process_candidate(source, generator_factory=generator_factory)
    except Exception as exc:
        L.error(f"Pipeline failed before a saved result was returned: {exc}")
        return []
    return [saved] if saved else []


async def _run_editorial_pipeline(generator_factory=None):
    """One shared budget and run receipt, no separate bypass publisher for recovery."""
    import editorial_runtime as runtime
    from editorial_discovery import load_candidates, select_candidates, defer_source
    from source_catalog import identity
    generator = (generator_factory or AIGenerator)()
    candidates = load_candidates()
    try:
        selected = await select_candidates(candidates,generator._agent_model_call,limit=3)
    except Exception as exc:
        L.warn('Candidate selection unavailable ('+type(exc).__name__+')')
        selected = []
    results, attempted = [],set()
    for source in selected:
        if not runtime.budget_available(): break
        attempted.add(source['id'])
        try:
            source, skip = await _prepare_candidate_source(source)
            if skip: continue
        except Exception as exc:
            defer_source(source['id'],error=exc)
            continue
        meta = source.get('operational_metadata') or {}
        draft_slug = meta.get('draft_slug')
        if meta.get('draft_source_hash') != (meta.get('verified_fetch') or {}).get('sha256'):
            draft_slug = None
        if draft_slug:
            from manual_publishing import publish_draft_fresh
            try:
                saved = await publish_draft_fresh(draft_slug,generator_factory)
            except Exception as exc:
                defer_source(source['id'],error=exc,draft_slug=draft_slug,expected_hash=meta['draft_source_hash'])
                saved = None
            else:
                try:
                    if saved and saved.get('_manual_published') is True:
                        if mark_scraped_item_processed(source['id'],meta['draft_source_hash']) is False:
                            L.warn('Draft already published; newer source version not marked processed')
                    else: defer_source(source['id'],draft_slug=draft_slug,expected_hash=meta['draft_source_hash'])
                except Exception as exc:
                    L.warn(f'Draft publication result preserved; source marker failed: {exc}')
        else:
            saved = await process_candidate(source,generator_factory=generator_factory)
        if isinstance(saved,dict):
            results.append(saved)
            if saved.get('_new_publication'):
                return results
    context = runtime.current_run()
    if not context or context['kind']!='publish':
        return results
    runtime.settle_failure(context['run_id'])
    if not runtime.claim_fallback(context['run_id']):
        return results
    backups = [s for s in candidates if s['id'] not in attempted and identity(s.get('link'))
               and s.get('text_content') and not (s.get('operational_metadata') or {}).get('draft_slug')]
    if not backups:
        return results
    chosen = await select_candidates(backups,generator._agent_model_call,limit=1,trusted_direct=True)
    if chosen and runtime.budget_available():
        source = chosen[0]
        source['_trusted_direct'] = True
        saved = await process_candidate(source,generator_factory=generator_factory)
        if isinstance(saved,dict): results.append(saved)
    return results

async def edit_article_cover(slug: str, edit_prompt: str):
    """
    精修文章封面图片并更新数据库
    """
    from generator import AIGenerator
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT cover_image, updated_at FROM articles WHERE slug = %s", (slug,))
            row = cur.fetchone()
            if not row or not row[0]:
                L.warn(f"找不到文章或文章没有封面: {slug}")
                return False
                
            old_image_path = row[0]
            original_version = row[1]
            if original_version is None:
                L.warn("Legacy cover source version is unavailable")
                return False
    except Exception as e:
        L.error(f"更新封面出错: {e}")
        conn.rollback()
        return False
    finally:
        release_connection(conn)
    try:
        # No borrowed connection or row lock is held while the image service runs.
        new_image_path = await AIGenerator().edit_image(old_image_path, edit_prompt, slug)
        if not new_image_path:
            return False
        update_article_fields(slug, {"cover_image": new_image_path}, expected_version=original_version)
        # Old media can be shared by a canonical URL or another article; retain it.
        return new_image_path
    except Exception as exc:
        L.error(f"更新封面出错: {exc}")
        return False

if __name__ == "__main__":
    if agentic_seo_enabled() and enabled('AUTO_PUBLISH_ENABLED'):
        import editorial_runtime as runtime
        runtime.activate()
        with runtime.budget_scope():
            asyncio.run(run_pipeline())
