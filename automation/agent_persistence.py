"""Private research archives and official indexing observations; no network access."""
import copy
import hashlib
import json
from datetime import datetime, timedelta, timezone

from psycopg2.errors import LockNotAvailable

from agent_contracts import AgentContractError, validate_research_dossier
from agent_prompts import RESEARCH_PROMPT_VERSION
from database import get_connection, release_connection
from source_catalog import StoredCandidate, source_retry_eligible, valid_evidence


_AUDIT_COLUMNS = ("audit_payload", "research_run_id", "score", "verdict", "dimensions", "vetoes",
                  "reasons", "top_fixes", "model_version", "evaluated_at", "judge_evidence",
                  "indexing_value_summary", "recommended_action", "required_changes",
                  "prompt_version", "model_name", "article_fingerprint")


RESEARCH_CHECKPOINT_KEY = "research_checkpoint"
# Bump the checkpoint revision when research skills or history semantics change
# without a corresponding RESEARCH_PROMPT_VERSION bump.
RESEARCH_CHECKPOINT_POLICY = "v1:" + RESEARCH_PROMPT_VERSION
_CHECKPOINT_TTL = timedelta(hours=24)
_SOURCE_COLUMNS = ("link", "title", "date", "category", "keywords", "text_content", "html_content",
                   "operational_metadata", "is_processed")


class ResearchCheckpointConflict(RuntimeError):
    """The candidate changed while the research handoff was in progress."""


def _fingerprint(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _source_fingerprint(candidate):
    meta = candidate.get("operational_metadata")
    candidate_id = candidate.get("id")
    if (type(candidate_id) is not int or candidate_id <= 0 or not isinstance(meta, dict)
            or meta.get("refresh_pending") or candidate.get("is_processed")
            or not source_retry_eligible(candidate)):
        return None
    receipt, body = meta.get("verified_fetch"), candidate.get("text_content")
    if (not isinstance(receipt, dict) or receipt.get("body_read") is not True
            or receipt.get("url") != candidate.get("link") or not receipt.get("final_url")
            or not isinstance(body, str) or not body):
        return None
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    if (digest != receipt.get("sha256") or digest == meta.get("processed_hash")
            or (meta.get("draft_slug") and digest == meta.get("draft_source_hash"))):
        return None
    return _fingerprint([
        candidate_id, digest, receipt["url"], receipt["final_url"], receipt.get("title"), receipt.get("source_kind"),
        *(candidate.get(k) for k in ("title", "date", "category", "keywords", "topic", "html_content")),
    ])


def research_checkpoint_source(candidate):
    """Only a prepared, server-loaded candidate can start a checkpoint handoff."""
    if not isinstance(candidate, StoredCandidate) or not valid_evidence(candidate):
        return None
    if dict(candidate["_verified_source"]) != (candidate.get("operational_metadata") or {}).get("verified_fetch"):
        return None
    return _source_fingerprint(candidate)


def _only_initial_history_lookup(dossier):
    actions = dossier.get("research_actions")
    if not isinstance(actions, list) or any(not isinstance(action, dict) for action in actions):
        return False
    history_actions = [action for action in actions
                       if action.get("action") in ("find_similar_articles", "get_site_article")]
    return (len(history_actions) == 1 and history_actions[0].get("action") == "find_similar_articles"
            and history_actions[0].get("status") == "ok")


def research_checkpoint_history(session, *, dossier=None):
    """Fingerprint a single, successful lookup of public summaries (including zero matches)."""
    if dossier is not None and not _only_initial_history_lookup(dossier):
        return None
    context = session.public_context()
    if context["status"] != "ok" or context["search_count"] != 1:
        return None
    versions = []
    for article in context["articles"]:
        slug = article["slug"]
        state = session.target_state(slug)
        if not state or state["body_read"] or not isinstance(state["updated_at"], datetime):
            return None
        versions.append((slug, state["updated_at"].isoformat()))
    return _fingerprint([session.language, context["terms"], sorted(versions)])


def load_research_checkpoint(candidate_id, marker):
    """Load the archive pointed to by a private marker, without masking DB failures."""
    run_id = marker.get("research_run_id")
    if type(run_id) is not int or not 0 < run_id < 2**63:
        return None
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""SELECT dossier, prompt_version, model_name, created_at, decision
                FROM agent_research_runs WHERE id = %s AND candidate_id = %s""", (run_id, candidate_id))
            row = cur.fetchone()
    finally:
        release_connection(conn)
    if row is None:
        return None
    payload, prompt_version, model_name, created_at, decision = row
    if (not isinstance(created_at, datetime) or created_at.utcoffset() is None
            or not timedelta(0) <= datetime.now(timezone.utc) - created_at < _CHECKPOINT_TTL
            or decision != "WRITE_NEW" or prompt_version != RESEARCH_PROMPT_VERSION
            or not isinstance(model_name, str) or not model_name.strip()):
        return None
    try:
        dossier = validate_research_dossier(payload)
    except AgentContractError:
        return None
    if (dossier["decision"] != decision or dossier.get("prompt_version") != prompt_version
            or dossier.get("research_model") != model_name or not _only_initial_history_lookup(dossier)):
        return None
    return dossier, created_at + _CHECKPOINT_TTL


def _locked_checkpoint_source(cur, candidate_id, source, expected_marker):
    try:
        cur.execute(f"SELECT {', '.join(_SOURCE_COLUMNS)} FROM scraped_news WHERE id = %s FOR UPDATE NOWAIT",
                    (candidate_id,))
    except LockNotAvailable as exc:
        raise ResearchCheckpointConflict("Candidate is being changed") from exc
    row = cur.fetchone()
    if row is None:
        raise ResearchCheckpointConflict("Checkpoint candidate no longer exists")
    item = StoredCandidate(zip(_SOURCE_COLUMNS, row), id=candidate_id)
    meta = item["operational_metadata"]
    if _source_fingerprint(item) != source or meta.get(RESEARCH_CHECKPOINT_KEY) != expected_marker:
        raise ResearchCheckpointConflict("Checkpoint or candidate version changed")
    return dict(meta)


def _write_checkpoint_metadata(cur, candidate_id, meta):
    cur.execute("UPDATE scraped_news SET operational_metadata=%s::jsonb WHERE id = %s",
                (json.dumps(meta, ensure_ascii=False, allow_nan=False), candidate_id))
    if cur.rowcount != 1:
        raise ResearchCheckpointConflict("Checkpoint candidate no longer exists")


def research_checkpoint_marker(run_id, source, history):
    return dict(research_run_id=run_id, source=source, history=history, policy=RESEARCH_CHECKPOINT_POLICY)


def claim_research_checkpoint(candidate_id, marker, *, expires_at=None):
    """Consume exactly this marker while the source row is locked and the archive is fresh."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            meta = _locked_checkpoint_source(cur, candidate_id, marker["source"], marker)
            if expires_at is not None and datetime.now(timezone.utc) >= expires_at:
                conn.rollback()
                return "expired"
            del meta[RESEARCH_CHECKPOINT_KEY]
            _write_checkpoint_metadata(cur, candidate_id, meta)
        conn.commit()
        return "claimed"
    except ResearchCheckpointConflict:
        conn.rollback()
        return "conflict"
    except BaseException:
        conn.rollback()
        raise
    finally:
        release_connection(conn)


def _research_archive_values(candidate, dossier):
    dossier = validate_research_dossier(dossier)
    for field, limit in (("prompt_version", 80), ("research_model", 120)):
        value = dossier.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise AgentContractError(f"Research {field} must be nonblank text of at most {limit} characters")
    version = dossier["prompt_version"]
    public_candidate = {key: copy.deepcopy(candidate[key]) for key in
                        ("id", "slug", "title", "link", "date", "category", "text_content") if key in candidate}
    # Validate JSONB before borrowing a connection. Internal mappings must obey
    # the same finite JSON contract as model response strings.
    dossier_json = json.dumps(dossier, ensure_ascii=False, allow_nan=False)
    candidate_json = json.dumps(public_candidate, ensure_ascii=False, allow_nan=False, default=str)
    return (candidate.get('id'), dossier['decision'], dossier['topic'], dossier_json,
            version, dossier['research_model'], candidate_json)


def _insert_archive(cur, values):
    cur.execute('''INSERT INTO agent_research_runs
        (candidate_id, decision, topic, dossier, prompt_version, model_name, public_candidate)
        VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id''', values)
    row = cur.fetchone()
    if not row or not isinstance(row[0], int):
        raise RuntimeError('Research archive did not return its database id')
    return row[0]


def insert_research_archive(cur, candidate, dossier):
    """Attach a validated archive to the caller's stage transaction."""
    return _insert_archive(cur, _research_archive_values(candidate, dossier))


def save_research_run(candidate, dossier, *, handoff_source=None, checkpoint_history=None):
    values = _research_archive_values(candidate, dossier)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if handoff_source is not None:
                previous = candidate["operational_metadata"].get(RESEARCH_CHECKPOINT_KEY)
                meta = _locked_checkpoint_source(cur, candidate["id"], handoff_source, previous)
            archive_id = _insert_archive(cur, values)
            if handoff_source is not None:
                if checkpoint_history is not None:
                    meta[RESEARCH_CHECKPOINT_KEY] = research_checkpoint_marker(archive_id, handoff_source, checkpoint_history)
                    _write_checkpoint_metadata(cur, candidate["id"], meta)
                elif RESEARCH_CHECKPOINT_KEY in meta:
                    # A fresh research result has superseded this incompatible marker.
                    del meta[RESEARCH_CHECKPOINT_KEY]
                    _write_checkpoint_metadata(cur, candidate["id"], meta)
            conn.commit()
            return archive_id
    except Exception:
        conn.rollback()
        raise
    finally:
        release_connection(conn)


def get_draft_review_context(slug):
    """Read the actual revision and its latest complete audit and research archive."""
    from publisher import ARTICLE_COLUMNS, SELECT_ALL
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"{SELECT_ALL} WHERE slug = %s AND status = 'draft'", (slug,))
            row = cur.fetchone()
            if row is None:
                return None
            context = dict(zip(ARTICLE_COLUMNS, row))
            cur.execute(f"""SELECT {', '.join(_AUDIT_COLUMNS)} FROM article_quality_audits
                WHERE article_slug = %s ORDER BY id DESC LIMIT 1""", (slug,))
            audit_row = cur.fetchone()
            stored_audit = dict(zip(_AUDIT_COLUMNS, audit_row)) if audit_row else {}
            context["quality_audit"] = None
            if stored_audit:
                payload = stored_audit.pop("audit_payload", None)
                context["quality_audit"] = (copy.deepcopy(payload) if isinstance(payload, dict)
                                            else dict(stored_audit, legacy_context=True))
            context["research_run_id"] = stored_audit.get("research_run_id")
            context["research_dossier"] = None
            if context["research_run_id"] is not None:
                cur.execute("SELECT dossier FROM agent_research_runs WHERE id = %s", (context["research_run_id"],))
                research_row = cur.fetchone()
                if research_row:
                    context["research_dossier"] = copy.deepcopy(research_row[0])
            return context
    finally:
        release_connection(conn)


_OBSERVATION_FIELDS = (
    "article_slug", "inspected_url", "age_bucket_days", "verdict", "normalized_state",
    "coverage_state", "robots_txt_state", "indexing_state", "page_fetch_state",
    "google_canonical", "user_canonical", "last_crawl_time", "raw_result", "inspected_at",
)


def save_indexing_observation(observation):
    item = dict(observation)
    if item.get("age_bucket_days") not in (3, 7, 14, 28):
        raise ValueError("Invalid indexing age bucket")
    item.setdefault("inspected_at", datetime.now(timezone.utc))
    if item.get("raw_result") is not None:
        item["raw_result"] = json.dumps(item["raw_result"], ensure_ascii=False)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"""INSERT INTO article_indexing_observations ({', '.join(_OBSERVATION_FIELDS)})
                VALUES ({', '.join(['%s'] * len(_OBSERVATION_FIELDS))})
                ON CONFLICT (article_slug, inspected_url, age_bucket_days) DO NOTHING RETURNING id""",
                tuple(item.get(field) for field in _OBSERVATION_FIELDS))
            row = cur.fetchone()
            conn.commit()
            return row[0] if row else None
    except Exception:
        conn.rollback()
        raise
    finally:
        release_connection(conn)


def list_published_inspection_targets():
    from publisher import ARTICLE_COLUMNS, SELECT_ALL, _map_row
    from seo_indexer import article_urls_for_slug
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"{SELECT_ALL} WHERE status = 'published'")
            rows = cur.fetchall()
            slugs = [dict(zip(ARTICLE_COLUMNS, row))["slug"] for row in rows]
            observed = {}
            if slugs:
                cur.execute("""SELECT article_slug, inspected_url, age_bucket_days
                    FROM article_indexing_observations WHERE article_slug = ANY(%s)""", (slugs,))
                for slug, url, bucket in cur.fetchall():
                    observed.setdefault((slug, url), []).append(bucket)
            targets = []
            for row in rows:
                stored = dict(zip(ARTICLE_COLUMNS, row))
                article = _map_row(row, ARTICLE_COLUMNS)
                langs = article["indexableLangs"]
                if not langs:
                    continue  # URLs helper defaults empty lists to all four locales.
                for url in article_urls_for_slug(stored["slug"], langs):
                    targets.append(dict(article_slug=stored["slug"], inspected_url=url,
                                        published_at=stored.get("published_at"),
                                        observed_buckets=sorted(observed.get((stored["slug"], url), []))))
            return targets
    finally:
        release_connection(conn)


class IndexingObservationRepository:
    list_published_inspection_targets = staticmethod(list_published_inspection_targets)
    save_indexing_observation = staticmethod(save_indexing_observation)
