"""Durable job, stage receipt and lease fencing for opt-in editorial generation."""
import hashlib
import json
import os
from dataclasses import dataclass
from uuid import UUID, uuid4

from psycopg2.extras import Json

from editorial_runtime import transaction
from source_catalog import StoredCandidate, VerifiedSource, valid_evidence


LEASE_SECONDS = 600
MAX_ATTEMPTS = 3
PIPELINE_POLICY = 'generation-v1'
STAGES = ('research', 'write', 'review', 'publish')
FAILURES = {'source_changed', 'canonical_changed', 'policy_changed', 'worker_interrupted',
            'review_unavailable', 'tool_failure', 'invalid_stage_output', 'internal_error'}
_SOURCE_FIELDS = ('id', 'slug', 'title', 'link', 'date', 'author', 'category', 'cover_image',
                  'extra_images', 'text_content', 'keywords', 'operational_metadata', 'is_processed')
_STATUS_FIELDS = ('job_id', 'source_id', 'source_revision', 'stage', 'state', 'attempt',
                  'interruptions', 'failure', 'result_slug', 'audit_id', 'created_at', 'updated_at', 'ready_at')
_STATUS_SQL = ('job_id::text,source_id,source_revision,stage,state,attempt,interruptions,failure,'
               'result_slug,audit_id,created_at::text,updated_at::text,ready_at::text')


class SourceNotReady(ValueError):
    pass


class LeaseLost(RuntimeError):
    pass


class StageConflict(RuntimeError):
    def __init__(self, reason):
        assert reason in {'source_changed', 'canonical_changed', 'policy_changed'}
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Claim:
    job_id: str
    lease_token: str
    source_id: int
    stage: str
    attempt: int
    source_fingerprint: str
    policy: str
    artifacts: dict


def enabled():
    from feature_flags import agentic_seo_enabled
    return (os.getenv('ENABLE_GENERATION_PIPELINE') == '1'
            and os.getenv('ENABLE_PUBLISH_SCHEDULER', '1') == '0' and agentic_seo_enabled())


def migrate(cur):
    cur.execute('''CREATE TABLE IF NOT EXISTS generation_jobs (
        job_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        source_id INTEGER NOT NULL,
        source_revision INTEGER NOT NULL CHECK (source_revision > 0),
        source_fingerprint TEXT NOT NULL,
        policy TEXT NOT NULL,
        stage TEXT NOT NULL DEFAULT 'research' CHECK (stage IN ('research','write','review','publish')),
        state TEXT NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','published','draft','abandoned','failed')),
        attempt INTEGER NOT NULL DEFAULT 0,
        interruptions INTEGER NOT NULL DEFAULT 0,
        lease_token UUID,
        lease_until TIMESTAMPTZ,
        failure TEXT,
        artifacts JSONB NOT NULL DEFAULT '{}',
        result_slug TEXT,
        audit_id INTEGER,
        ready_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(source_id, source_revision)
    )''')
    cur.execute('''CREATE INDEX IF NOT EXISTS generation_jobs_queued
        ON generation_jobs (ready_at, created_at, job_id) WHERE state='queued' ''')
    cur.execute('''CREATE INDEX IF NOT EXISTS generation_jobs_leased
        ON generation_jobs (lease_until, job_id) WHERE state='running' ''')


def _source(cur, source_id, *, lock=False):
    query = 'SELECT ' + ','.join(_SOURCE_FIELDS) + ' FROM scraped_news WHERE id=%s'
    cur.execute(query + (' FOR UPDATE' if lock else ''), (source_id,))
    row = cur.fetchone()
    if row is None:
        raise LookupError('candidate unavailable')
    item = StoredCandidate(zip(_SOURCE_FIELDS, row))
    meta = item['operational_metadata'] or {}
    receipt = meta.get('verified_fetch') or {}
    item['_verified_source'] = VerifiedSource(receipt)
    if (meta.get('refresh_pending') or not receipt.get('final_url') or receipt.get('body_read') is not True
            or not valid_evidence(item)):
        raise SourceNotReady('candidate must have a verified source body')
    # The business key is (source_id, revision). This seal compares the
    # inputs that determine that revision; it is never a job identity.
    inputs = [item[field] for field in _SOURCE_FIELDS[:-2] if field != 'text_content']
    inputs.extend(receipt.get(field) for field in ('sha256', 'final_url', 'title', 'source_kind'))
    seal = hashlib.sha256(json.dumps(inputs, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    return item, seal


def submit(source_id):
    with transaction() as cur:
        item, seal = _source(cur, source_id, lock=True)
        cur.execute('''SELECT source_revision,source_fingerprint,job_id::text FROM generation_jobs
                       WHERE source_id=%s ORDER BY source_revision DESC LIMIT 1''', (source_id,))
        latest = cur.fetchone()
        if latest and latest[1] == seal:
            cur.execute('SELECT ' + _STATUS_SQL + ' FROM generation_jobs WHERE job_id=%s', (latest[2],))
        else:
            if item['is_processed']:
                raise SourceNotReady('candidate revision is already processed')
            cur.execute('''INSERT INTO generation_jobs (source_id,source_revision,source_fingerprint,policy)
                           VALUES (%s,%s,%s,%s) RETURNING ''' + _STATUS_SQL,
                        (source_id, latest[0]+1 if latest else 1, seal, PIPELINE_POLICY))
        return _job_status(cur.fetchone())


def _job_status(row):
    return {**dict(zip(_STATUS_FIELDS, row)), 'trace_run_id': 'generation:' + row[0]} if row else None


def get_job(job_id):
    try:
        job_id = str(UUID(job_id))
    except (ValueError, TypeError, AttributeError):
        return None
    with transaction() as cur:
        cur.execute('SELECT ' + _STATUS_SQL + ' FROM generation_jobs WHERE job_id=%s', (job_id,))
        return _job_status(cur.fetchone())


def claim_next():
    with transaction() as cur:
        cur.execute('''WITH stale AS (
            SELECT job_id FROM generation_jobs WHERE state='running' AND lease_until<=CURRENT_TIMESTAMP
            AND attempt>=%s ORDER BY lease_until LIMIT 25 FOR UPDATE SKIP LOCKED
        ) UPDATE generation_jobs g SET state='failed', failure='worker_interrupted',
            interruptions=g.interruptions+1, lease_token=NULL, lease_until=NULL, updated_at=CURRENT_TIMESTAMP
            FROM stale WHERE g.job_id=stale.job_id''', (MAX_ATTEMPTS,))
        cur.execute('''WITH next_job AS (
            SELECT job_id FROM generation_jobs WHERE (
              (state='queued' AND ready_at<=CURRENT_TIMESTAMP) OR
              (state='running' AND lease_until<=CURRENT_TIMESTAMP)) AND attempt<%s
            ORDER BY CASE WHEN state='running' THEN lease_until ELSE ready_at END, job_id
            LIMIT 1 FOR UPDATE SKIP LOCKED
        ) UPDATE generation_jobs g SET state='running', attempt=g.attempt+1,
            interruptions=g.interruptions+(g.state='running')::int,
            failure=CASE WHEN g.state='running' THEN 'worker_interrupted' ELSE g.failure END,
            lease_token=%s,lease_until=CURRENT_TIMESTAMP+make_interval(secs=>%s),updated_at=CURRENT_TIMESTAMP
            FROM next_job WHERE g.job_id=next_job.job_id
            RETURNING g.job_id::text,g.lease_token::text,g.source_id,g.stage,g.attempt,
                      g.source_fingerprint,g.policy,g.artifacts''',
                    (MAX_ATTEMPTS, str(uuid4()), LEASE_SECONDS))
        row = cur.fetchone()
        return Claim(*row) if row else None


_OWNED = "job_id=%s AND lease_token=%s AND state='running' AND stage=%s AND lease_until>CLOCK_TIMESTAMP()"


def _owner(claim):
    return (claim.job_id, claim.lease_token, claim.stage)


def _check_claim(cur, claim):
    cur.execute('SELECT 1 FROM generation_jobs WHERE ' + _OWNED + ' FOR UPDATE', _owner(claim))
    if not cur.fetchone():
        raise LeaseLost('stage lease expired or was reclaimed')


def current_source(claim, *, cur=None, lock=False):
    if claim.policy != PIPELINE_POLICY:
        raise StageConflict('policy_changed')
    if cur is None:
        with transaction() as cursor:
            return current_source(claim, cur=cursor)
    try:
        item, seal = _source(cur, claim.source_id, lock=lock)
    except (LookupError, SourceNotReady):
        raise StageConflict('source_changed') from None
    if item['is_processed'] or seal != claim.source_fingerprint:
        raise StageConflict('source_changed')
    return item


def _serialize(value):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    if len(data.encode()) > 1_500_000:
        raise ValueError('stage artifact exceeds checkpoint size limit')
    return data


def complete(claim, next_stage, artifacts, *, dossier=None):
    """Commit the stage artifact and advance together; archive research here too."""
    with transaction() as cur:
        _check_claim(cur, claim)
        item = current_source(claim, cur=cur, lock=True)
        if dossier is not None:
            from agent_persistence import insert_research_archive
            artifacts = {**artifacts, 'research_run_id': insert_research_archive(cur, item, dossier)}
        if next_stage == 'abandoned':
            _mark_processed(cur, item)
        cur.execute('''UPDATE generation_jobs SET stage=%s,state=%s,artifacts=%s::jsonb,
            attempt=0,failure=NULL,lease_token=NULL,lease_until=NULL,
            ready_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE ''' + _OWNED,
                    (claim.stage if next_stage == 'abandoned' else next_stage,
                     'abandoned' if next_stage == 'abandoned' else 'queued',
                     _serialize(artifacts), *_owner(claim)))
        if cur.rowcount != 1:
            raise LeaseLost('stage lease expired during commit')


def load_dossier(research_run_id, source_id):
    from agent_contracts import validate_research_dossier
    with transaction() as cur:
        cur.execute('SELECT dossier FROM agent_research_runs WHERE id=%s AND candidate_id=%s',
                    (research_run_id, source_id))
        row = cur.fetchone()
        if not row:
            raise ValueError('research checkpoint archive is unavailable')
        return validate_research_dossier(row[0])


def fail(claim, reason, *, terminal=False):
    if reason not in FAILURES:
        raise ValueError('unknown failure category')
    exhausted = terminal or claim.attempt >= MAX_ATTEMPTS
    with transaction() as cur:
        cur.execute('''UPDATE generation_jobs SET state=%s, failure=%s,lease_token=NULL,lease_until=NULL,
            ready_at=CURRENT_TIMESTAMP+make_interval(secs=>%s), updated_at=CURRENT_TIMESTAMP WHERE ''' + _OWNED,
                    ('failed' if exhausted else 'queued', reason, 15 * (2 ** (claim.attempt-1)), *_owner(claim)))
        return cur.rowcount == 1


def begin_publication(cur, claim):
    if claim.stage != 'publish' or not enabled():
        raise LeaseLost('only the publish stage may commit a publication')
    _check_claim(cur, claim)
    return current_source(claim, cur=cur, lock=True)


def finish_publication(cur, claim, item, *, slug, status, audit_id, audit, failure=None):
    if status == 'published' or (audit.get('review_available') and failure != 'canonical_changed'):
        _mark_processed(cur, item)
    outcome = None if status == 'published' else failure or (
        'editorial_rejection' if audit.get('review_available') and audit.get('verdict') != 'SHIP'
        else 'publish_guard' if audit.get('review_available') else 'review_unavailable')
    cur.execute('''UPDATE generation_jobs SET state=%s,result_slug=%s,audit_id=%s,failure=%s,
        lease_token=NULL,lease_until=NULL,updated_at=CURRENT_TIMESTAMP WHERE ''' + _OWNED,
                (status, slug, audit_id, outcome, *_owner(claim)))
    if cur.rowcount != 1:
        raise LeaseLost('publish lease expired during commit')


def _mark_processed(cur, item):
    cur.execute('''UPDATE scraped_news SET is_processed=TRUE,
        operational_metadata=operational_metadata || %s WHERE id=%s''',
                (Json({'processed_hash': item['_verified_source']['sha256']}), item['id']))


def metrics():
    """Status snapshot without content or sensitive exception text."""
    with transaction() as cur:
        cur.execute('''SELECT stage,state,failure,count(*),COALESCE(sum(interruptions),0)::bigint
            FROM generation_jobs GROUP BY stage,state,failure ORDER BY stage,state,failure''')
        jobs = [dict(zip(('stage', 'state', 'failure', 'count', 'interruptions'), row)) for row in cur.fetchall()]
        cur.execute('''SELECT count(*) FILTER (WHERE state='queued' AND ready_at<=CURRENT_TIMESTAMP),
            count(*) FILTER (WHERE state='running' AND lease_until<=CURRENT_TIMESTAMP),
            COALESCE(MAX(EXTRACT(EPOCH FROM CURRENT_TIMESTAMP-ready_at)) FILTER (
                WHERE state='queued' AND ready_at<=CURRENT_TIMESTAMP),0)::integer FROM generation_jobs''')
        ready, expired, oldest_seconds = cur.fetchone()
        return {'jobs': jobs, 'ready': ready, 'expired_leases': expired, 'oldest_ready_seconds': oldest_seconds,
                'alerts': [name for name, active in (('queue_backlog', oldest_seconds >= 300),
                                                   ('expired_leases', expired > 0)) if active]}
