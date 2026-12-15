"""Candidate-scoped history reads and bounded, detached writer transport."""

import copy
import json
import logging
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import date, datetime
import re

import psycopg2
from psycopg2.extras import RealDictCursor


class HistoryUnavailable(Exception):
    """History could not be read; unlike a successful empty search."""


SUMMARY_JSON_LIMIT = 8000
TARGET_JSON_LIMIT = 12000
BODY_READ_LIMIT = 12000
_usage_log = logging.getLogger('article_history.usage')
if not _usage_log.handlers:
    _usage_log.addHandler(logging.StreamHandler())
_usage_log.setLevel(logging.INFO)
_usage_log.propagate = False


def _json_date(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError("history public data must be JSON serializable")


def _serialized(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, default=_json_date)


def _summary(row):
    """Project known public metadata only; never visit body/translation fields."""
    if not isinstance(row, Mapping):
        raise TypeError("history summary must be an object")
    public = {}
    for key, limit in (("slug", None), ("url", None), ("title", 200), ("category", 80)):
        value = row.get(key)
        if value is not None:
            if not isinstance(value, str):
                raise TypeError("history %s must be text" % key)
            public[key] = value if limit is None else value[:limit]
    if row.get("date") is not None:
        public["date"] = row["date"]
    excerpt = row.get("excerpt") or row.get("meta_description") or ""
    if not isinstance(excerpt, str):
        raise TypeError("history excerpt must be text")
    public["excerpt"] = excerpt[:240]
    # Validate and detach kept fields, not arbitrary raw row contents.
    return json.loads(_serialized(public))


def _bounded_target(target):
    if target is None:
        return None, False
    public = _summary(target)
    body = target.get("content", "")
    if not isinstance(body, str):
        raise TypeError("history target content must be text")
    clipped = target.get("truncated", False)
    if not isinstance(clipped, bool):
        raise TypeError("history target truncated must be boolean")
    public.update(content="", truncated=clipped)
    if len(_serialized(public)) > TARGET_JSON_LIMIT:
        return None, True  # Never invent a shortened identity.
    public["content"] = body
    if len(_serialized(public)) <= TARGET_JSON_LIMIT:
        return public, clipped
    public["truncated"] = True
    low, high = 0, len(body)
    while low < high:
        middle = (low + high + 1) // 2
        public["content"] = body[:middle]
        if len(_serialized(public)) <= TARGET_JSON_LIMIT:
            low = middle
        else:
            high = middle - 1
    public["content"] = body[:low]
    return public, True


def build_history_context(peers, *, target=None):
    """Bound summaries and explicit body separately without mutating source rows.

    This is transport, not proof that a lookup occurred or an update is allowed.
    The fixed 8k + 12k partitions leave metadata room within the 24k envelope.
    """
    recent = [] if peers is None else peers
    if not isinstance(recent, (list, tuple)):
        raise TypeError("history peers must be a list")
    selected = target.get("slug") if isinstance(target, Mapping) else None
    ordered = (sorted(recent, key=lambda row: not (isinstance(row, Mapping) and row.get("slug") == selected))
               if selected else recent)
    included, seen = [], set()
    for row in ordered:
        if len(included) == 10:
            break
        identity = row.get("slug") if isinstance(row, Mapping) else None
        if isinstance(identity, str) and identity in seen:
            continue
        public = _summary(row)
        if len(_serialized(included + [public])) <= SUMMARY_JSON_LIMIT:
            included.append(public)
            if identity:
                seen.add(identity)
    update_target, truncated = _bounded_target(target)
    result = {"related_articles": included, "related_articles_context": {
        "total_count": len(recent), "included_count": len(included),
        "omitted_count": len(recent) - len(included),
        "summary_chars": len(_serialized(included)),
        "target_chars": len(_serialized(update_target)) if update_target is not None else 0,
        "target_truncated": truncated,
        "note": "Bounded summaries/body only; not complete articles or a complete site index. "
                "Omitted records and a truncated target are incomplete context, not negative evidence.",
    }}
    if update_target is not None:
        result["update_target"] = update_target
    return result


_STOPWORDS = frozenset("""a an the and or of for to in on with is are be at by from
    this that it as new latest news update updates anime animation manga official
    breaking about more 动漫 动画 漫画 最新 新闻 消息 官方 更新 作品 アニメ ニュース 애니메이션 뉴스""".split())
_EVENTS = frozenset("""season trailer teaser release released releases announce announces
    announced announcement premiere premieres air airs airing episode episodes sequel
    renewal renewed film movie adaptation cast staff delay delayed cancellation
    pv 第二季 第三季 续作 定档 上映 播出 预告 公开 制作 决定 放送 公開 劇場版 시즌 예고 공개""".split())
_QUOTED = re.compile(r'《([^》]+)》|「([^」]+)」|『([^』]+)』|“([^”]+)”|"([^\"]+)"')
_TOKENS = re.compile(r"[^\W_]+(?:[-_][^\W_]+)*", re.UNICODE)


def _query_terms(candidate):
    """Deterministic phrases/keywords first; no model or mutable input state."""
    if isinstance(candidate, str):
        texts, keywords = [candidate], []
    elif isinstance(candidate, Mapping):
        texts = [candidate.get(key) for key in ("title", "topic")]
        raw = candidate.get("keywords", [])
        keywords = [raw] if isinstance(raw, str) else raw if isinstance(raw, (list, tuple)) else []
    else:
        texts, keywords = [], []
    texts = [value for value in texts if isinstance(value, str)]
    keywords = [value for value in keywords if isinstance(value, str)]
    quoted = [next(value for value in match.groups() if value is not None)
              for text in texts + keywords for match in _QUOTED.finditer(text)]
    tokens = [match.group() for text in texts for match in _TOKENS.finditer(_QUOTED.sub(" ", text))]
    events = [term for term in tokens if term.casefold() in _EVENTS]
    terms, seen = [], set()
    for value in quoted + events + keywords + tokens:
        term = " ".join(value.split())[:80]
        key = term.casefold()
        words = _TOKENS.findall(key)
        if (not key or key in seen or not words
                or all(word in _STOPWORDS or word.isdecimal() for word in words)):
            continue
        seen.add(key)
        terms.append((term, key not in _EVENTS, key in _EVENTS))
        if len(terms) == 8:
            break
    return terms


def _literal_pattern(term):
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def open_history_connection(dsn):
    """No pool, retry, health probe, or write-capable transaction."""
    return psycopg2.connect(
        dsn, connect_timeout=5,
        options="-c default_transaction_read_only=on -c statement_timeout=3000 -c lock_timeout=1000",
    )


def _default_connection():
    from database import DATABASE_URL
    return open_history_connection(DATABASE_URL)


def _search_sql(terms, language, exclude_slug, limit):
    title_fields = ["a.title", "a.slug", "array_to_string(a.keywords, ' ')"]
    summary_fields = ["a.excerpt", "a.meta_description", "a.category"]
    for code in ("en", "zh", "ja", "ko"):
        title_fields.append("a.translations->'%s'->>'title'" % code)
        summary_fields.extend("a.translations->'%s'->>'%s'" % (code, field)
                              for field in ("excerpt", "meta_description"))

    def matches(fields):
        return "(" + " OR ".join("COALESCE(%s, '') ILIKE q.pattern ESCAPE E'\\\\'" % field
                                 for field in fields) + ")"

    title_match, summary_match = matches(title_fields), matches(summary_fields)
    values = ", ".join(["(%s, %s, %s)"] * len(terms))
    sql = """WITH query_terms(pattern, is_subject, is_event) AS (VALUES {values})
        SELECT a.slug,
               COALESCE(NULLIF(a.translations->%s->>'title', ''), a.title) AS title,
               a.date, a.category,
               LEFT(COALESCE(NULLIF(a.translations->%s->>'excerpt', ''),
                             NULLIF(a.translations->%s->>'meta_description', ''),
                             NULLIF(a.excerpt, ''), NULLIF(a.meta_description, ''), ''), 240) AS excerpt,
               a.updated_at
        FROM articles a
        CROSS JOIN LATERAL (
            SELECT COUNT(*) FILTER (WHERE {title_match}) AS title_hits,
                   COUNT(*) FILTER (WHERE q.is_subject AND {title_match}) AS subject_hits,
                   COUNT(*) FILTER (WHERE q.is_event AND {title_match}) AS event_hits,
                   COUNT(*) FILTER (WHERE {summary_match}) AS summary_hits
            FROM query_terms q
        ) hits
        WHERE a.status = 'published' AND a.slug <> %s
          AND (title_hits > 0 OR summary_hits > 0)
        ORDER BY CASE WHEN subject_hits > 0 AND event_hits > 0 THEN 0
                      WHEN title_hits > 0 THEN 1 ELSE 2 END,
                 title_hits DESC, summary_hits DESC, a.date DESC NULLS LAST, a.slug ASC
        LIMIT %s""".format(values=values, title_match=title_match, summary_match=summary_match)
    params = [item for term, subject, event in terms for item in (_literal_pattern(term), subject, event)]
    return sql, tuple(params + [language, language, language, exclude_slug, limit])


def _public_summary(row):
    public = {}
    for key in ("slug", "title", "date", "category", "excerpt"):
        value = row.get(key)
        if value is None:
            continue
        if isinstance(value, (date, datetime)):
            value = value.isoformat()
        if isinstance(value, str):
            public[key] = value[:240] if key == "excerpt" else value
    return public


class HistorySession:
    """One candidate/session's capped public evidence and server-owned identities.

    An injected no-argument connection_factory returns a dedicated DB-API
    connection; this adapter always owns its rollback and close lifecycle.
    """

    def __init__(self, connection_factory=None, *, language="en"):
        self.connection_factory = _default_connection if connection_factory is None else connection_factory
        self.language = language if language in ("en", "zh", "ja", "ko") else "en"
        self._observed = {}
        self._targets = {}
        self._status = "not_searched"
        self._terms = []
        self._search_count = 0
        self._prompt_usage = {stage: [] for stage in ('research', 'write', 'review')}
        self._omitted_usage = dict.fromkeys(self._prompt_usage, 0)

    def record_prompt_usage(self, stage, prompt):
        """Count only history present in this exact prompt; never retain its text."""
        if stage not in self._prompt_usage:
            raise ValueError('Unknown history prompt stage')
        data = json.loads(prompt)
        actions = {'find_similar_articles', 'get_site_article'}
        def history_rows(rows):
            return [row for row in rows if isinstance(row, dict) and row.get('action') in actions]
        summaries, bodies, observations, parts = [], [], [], {}
        meta = {}
        if stage == 'write':
            parts = {key: data[key] for key in
                     ('related_articles', 'related_articles_context', 'update_target') if key in data}
            summaries.append(parts.get('related_articles', []))
            meta = parts.get('related_articles_context', {})
            if isinstance(parts.get('update_target'), dict):
                bodies.append(parts['update_target'])
        elif stage == 'research':
            observations = history_rows(data.get('observations', []))
            parts = {'observations': observations}
        else:
            parts = {key: data[key] for key in ('peer_articles', 'site_history') if key in data}
            summaries.append(parts.get('peer_articles', []))
            for source, key in ((data.get('research_dossier', {}), 'research_actions'),
                                (data, 'review_observations')):
                selected = history_rows(source.get(key, []))
                if selected:
                    parts[key] = selected
                    observations.extend(selected)
        for observation in observations:
            result = observation.get('result')
            if observation['action'] == 'find_similar_articles' and isinstance(result, list):
                summaries.append(result)
            elif observation['action'] == 'get_site_article' and isinstance(result, dict):
                if isinstance(result.get('result'), dict):
                    result = result['result']
                if isinstance(result.get('content'), str):
                    bodies.append(result)
        rows = [row for group in summaries for row in group if isinstance(row, dict)]
        identities = {row['slug'] for row in rows + bodies if isinstance(row.get('slug'), str)}
        body_chars = sum(len(row.get('content', '')) for row in bodies)
        # Some review adapters also return locale body fields; count each actual
        # occurrence, without counting titles, URLs, or the complete new draft.
        body_chars += sum(len(value) for row in bodies
            for locale in row.get('translations', {}).values() if isinstance(locale, dict)
            for key, value in locale.items()
            if key in ('html', 'html_content', 'content', 'body') and isinstance(value, str))
        omitted = max(meta.get('omitted_count', 0), len(self._observed) - len(identities), 0)
        truncation = []
        if meta.get('target_truncated') or any(row.get('truncated') is True for row in bodies):
            truncation.append('target_truncated')
        if any(row.get('truncated') is True for row in observations):
            truncation.append('observation_budget')
        for row in bodies:
            state = self._targets.get(row.get('slug'), {})
            length = state.get('body_length')
            if state.get('body_read') and state.get('db_body_complete') is False:
                truncation.append('body_read_limit')
            if (type(length) is int and
                    (len(state.get('content', '')) < min(BODY_READ_LIMIT, length)
                     or stage == 'write' and len(row.get('content', '')) < len(state.get('content', '')))):
                truncation.append('target_json_budget')
        truncation = list(dict.fromkeys(truncation))
        reasons = []
        if self._search_count:
            reasons.append('retrieval_subset')
        if omitted:
            reasons.append('summary_budget')
        if rows and not bodies:
            reasons.append('summary_only')
        if not identities:
            reasons.append('no_history_in_prompt')
        record = dict(input_article_count=len(identities), observed_count=len(self._observed),
            summary_record_count=len(rows), body_record_count=len(bodies), omitted_count=omitted,
            summary_json_chars=sum(len(_serialized(group)) for group in summaries),
            target_json_chars=sum(len(_serialized(row)) for row in bodies),
            history_json_chars=len(_serialized(parts)), body_chars=body_chars,
            omission_reasons=reasons, truncation_reasons=truncation)
        if len(self._prompt_usage[stage]) < 64:
            self._prompt_usage[stage].append(record)
        else:
            self._omitted_usage[stage] += 1
        _usage_log.info('History prompt usage ' + _serialized(dict(stage=stage, **record)))

    def prompt_usage(self):
        """Detached, capped scalar-only records; never a publication capability."""
        return copy.deepcopy(dict(self._prompt_usage, omitted_records=self._omitted_usage))

    @contextmanager
    def _read_cursor(self):
        connection = cursor = None
        try:
            try:
                connection = self.connection_factory()
                cursor = connection.cursor(cursor_factory=RealDictCursor)
                yield cursor
            finally:
                try:
                    if cursor is not None:
                        cursor.close()
                finally:
                    if connection is not None:
                        try:
                            connection.rollback()
                        finally:
                            connection.close()
        except Exception:
            self._status = "unavailable"
            raise HistoryUnavailable("history read unavailable") from None

    def search(self, candidate_or_topic, *, limit=5, exclude_slug=""):
        terms = _query_terms(candidate_or_topic)
        self._terms = [term for term, _, _ in terms]
        self._search_count += 1
        if not terms:
            self._status = "no_terms"
            return []
        limit = max(1, min(10, int(limit)))
        sql, params = _search_sql(terms, self.language, exclude_slug, limit)
        with self._read_cursor() as cursor:
            cursor.execute(sql, params)
            rows = cursor.fetchall()
        # Do not publish observations until every cleanup step succeeded.
        result, seen = [], set()
        for row in rows:
            public = _public_summary(row)
            slug = public.get("slug")
            if not slug or slug == exclude_slug or slug in seen:
                continue
            seen.add(slug)
            if slug not in self._observed and len(self._observed) >= 10:
                continue
            self._observed[slug] = {"summary": dict(public), "updated_at": row.get("updated_at")}
            self._targets[slug] = {
                "slug": slug, "title": public.get("title", ""),
                "original_date": row.get("date"), "updated_at": row.get("updated_at"),
                "content": "", "body_read": False, "body_complete": False,
                "db_body_complete": False, "body_length": None,
            }
            result.append(public)
            if len(result) == limit:
                break
        self._status = "ok"
        return result

    def target_state(self, slug):
        """Detached server metadata; never include this receipt in model input.

        body_complete means the *returned public body*, including JSON clipping,
        was complete. db_body_complete only describes the bounded SQL fragment.
        Neither is a publication capability; the caller must recheck on write.
        """
        return copy.deepcopy(self._targets.get(slug))

    def observe_stored_target(self, slug, expected_version):
        """Re-observe a trusted persisted revision's *original* target version.

        Internal manual-review path only; intentionally absent from model tools.
        The caller must first validate the server audit's slug and completeness.
        Never reload a newer version when this exact metadata read misses.
        """
        if not isinstance(slug, str) or not slug.strip():
            raise ValueError("Stored canonical identity is unavailable")
        if isinstance(expected_version, datetime):
            version = expected_version
        elif (isinstance(expected_version, str) and len(expected_version) <= 64
              and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?", expected_version)):
            try:
                version = datetime.fromisoformat(expected_version.replace("Z", "+00:00"))
            except ValueError:
                raise ValueError("Stored canonical version is invalid") from None
        else:
            raise ValueError("Stored canonical version is unavailable")
        with self._read_cursor() as cursor:
            cursor.execute("""SELECT a.slug,
                COALESCE(NULLIF(a.translations->%s->>'title', ''), a.title) AS title,
                a.date, a.category,
                LEFT(COALESCE(NULLIF(a.translations->%s->>'excerpt', ''), a.excerpt, ''), 240) AS excerpt,
                a.updated_at FROM articles a
                WHERE a.slug = %s AND a.status = 'published' AND a.updated_at = %s""",
                (self.language, self.language, slug, version))
            row = cursor.fetchone()
        if row is None or row.get("slug") != slug or row.get("updated_at") != version:
            return False
        if slug not in self._observed and len(self._observed) >= 10:
            return False
        public = _public_summary(row)
        self._observed[slug] = {"summary": public, "updated_at": row["updated_at"]}
        self._targets[slug] = dict(slug=slug, title=public.get("title", ""),
            original_date=row.get("date"), updated_at=row["updated_at"], content="",
            body_read=False, body_complete=False, db_body_complete=False, body_length=None)
        return True

    def get_site_article(self, slug):
        """Read only a previously compared public identity at its observed version."""
        if slug not in self._observed:
            return {"status": "not_observed", "result": None}
        observed = self._observed[slug]
        target = self._targets[slug]
        target.update(content="", body_read=False, body_complete=False,
                      db_body_complete=False, body_length=None)
        version = observed["updated_at"]
        with self._read_cursor() as cursor:
            # Private/nonexistent rows do not even load a body fragment.
            cursor.execute("SELECT status, updated_at FROM articles WHERE slug = %s", (slug,))
            state = cursor.fetchone()
            if state is None:
                return {"status": "not_found", "result": None}
            if state.get("status") != "published":
                return {"status": "not_public", "result": None}
            if state.get("updated_at") != version:
                return {"status": "stale", "result": None}
            body = "COALESCE(NULLIF(a.translations->%s->>'html_content', ''), a.content, '')"
            cursor.execute(
                """SELECT a.slug, a.date, a.updated_at, a.published_at,
                          LEFT({body}, {limit}) AS content,
                          CHAR_LENGTH({body}) AS content_length
                   FROM articles a WHERE a.slug = %s AND a.status = 'published'
                     AND a.updated_at IS NOT DISTINCT FROM %s""".format(body=body, limit=BODY_READ_LIMIT),
                (self.language, self.language, slug, version),
            )
            row = cursor.fetchone()
            if row is None:
                # A failed version/visibility predicate is not evidence of which
                # condition changed. Classify without loading any new body.
                cursor.execute("SELECT status, updated_at FROM articles WHERE slug = %s", (slug,))
                current = cursor.fetchone()
                if current is None:
                    return {"status": "not_found", "result": None}
                return {"status": "not_public" if current.get("status") != "published" else "stale",
                        "result": None}
            if row.get("updated_at") != version or row.get("slug") != slug:
                return {"status": "stale", "result": None}
            content = row.get("content")
            length = row.get("content_length")
            if not isinstance(content, str) or type(length) is not int or length < len(content):
                raise ValueError("invalid bounded body result")
            content = content[:BODY_READ_LIMIT]  # Also bound a faulty driver boundary.
            db_complete = length == len(content)
            public, _ = _bounded_target(dict(observed["summary"], content=content, truncated=not db_complete))
            if public is None:
                return {"status": "context_too_large", "result": None}
        # Mint body-read metadata only after every cleanup step succeeded.
        target.update(content=public["content"], body_read=True,
                      body_complete=not public["truncated"], db_body_complete=db_complete,
                      body_length=length, published_at=row.get("published_at"))
        return public

    def public_context(self):
        return {"status": self._status, "search_count": self._search_count,
                "terms": list(self._terms),
                "articles": [dict(item["summary"]) for item in self._observed.values()]}
