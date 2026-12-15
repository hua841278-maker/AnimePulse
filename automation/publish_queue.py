"""RQ producer, worker entry point and status for manual draft publication."""
import asyncio
import os
import re
from functools import lru_cache
from hashlib import sha256

from psycopg2.extras import Json
from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry
from rq import Queue
from rq.exceptions import DuplicateJobError, NoSuchJobError
from rq.job import Job
from rq.serializers import JSONSerializer

from database import get_connection, release_connection


QUEUE_NAME = 'animepulse-publish'
_QUEUE_FAILURE = {'state': 'failed', 'message': '发布未完成。请检查任务日志；修改草稿后可提交新版本。'}


@lru_cache(maxsize=4)
def redis_connection(url):
    return Redis.from_url(url, socket_connect_timeout=1, socket_timeout=2, retry=Retry(NoBackoff(), 0))


def get_queue():
    return Queue(QUEUE_NAME, connection=redis_connection(os.environ['PUBLISH_QUEUE_REDIS_URL']),
                 serializer=JSONSerializer)


def draft_revision(slug):
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT updated_at FROM articles WHERE slug = %s AND status = 'draft'", (slug,))
            row = cursor.fetchone()
    finally:
        release_connection(connection)
    if row is None:
        raise LookupError('Draft not found')
    if row[0] is None:
        raise ValueError('Draft version unavailable')
    return row[0].isoformat()


def enqueue(slug):
    revision = draft_revision(slug)
    job_id = 'publish-' + sha256(f'{slug}\0{revision}'.encode()).hexdigest()
    connection = get_connection()
    try:
        with connection, connection.cursor() as cur:
            cur.execute('''INSERT INTO draft_publish_jobs (job_id, slug, draft_revision)
                VALUES (%s, %s, %s) ON CONFLICT (slug, draft_revision) DO NOTHING''',
                        (job_id, slug, revision))
    finally:
        release_connection(connection)
    return job_id


def migrate(cursor):
    """The job row is also the durable record of what still needs dispatching."""
    cursor.execute('''CREATE TABLE IF NOT EXISTS draft_publish_jobs (
        job_id TEXT PRIMARY KEY,
        slug TEXT NOT NULL,
        draft_revision TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        dispatched_at TIMESTAMPTZ,
        dispatch_count INTEGER NOT NULL DEFAULT 0,
        outcome JSONB,
        UNIQUE (slug, draft_revision)
    )''')
    cursor.execute('''ALTER TABLE draft_publish_jobs
        ADD COLUMN IF NOT EXISTS dispatch_count INTEGER NOT NULL DEFAULT 0,
        ADD COLUMN IF NOT EXISTS outcome JSONB''')
    cursor.execute('''CREATE INDEX IF NOT EXISTS draft_publish_jobs_dispatch_due
        ON draft_publish_jobs (dispatched_at NULLS FIRST, created_at, job_id) WHERE outcome IS NULL''')
    cursor.execute("""CREATE INDEX IF NOT EXISTS article_quality_audits_publish_job
        ON article_quality_audits ((audit_payload->>'publish_job_id'), id DESC)
        WHERE audit_payload ? 'publish_job_id'""")
    # Direct maintenance writes must advance the revision of drafts and
    # published canonical targets. View-only updates do not fire this trigger.
    # BEFORE triggers cannot read generated columns on NEW; compare all other
    # columns to preserve the original whole-row no-op check.
    cursor.execute('''
        CREATE OR REPLACE FUNCTION advance_draft_publish_revision()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            NEW.updated_at := GREATEST(CLOCK_TIMESTAMP()::timestamp, NEW.updated_at,
                                       OLD.updated_at + interval '1 microsecond');
            RETURN NEW;
        END;
        $$;
        DROP TRIGGER IF EXISTS draft_publish_revision ON articles;
        DO $trigger$
        DECLARE
            old_columns text;
            new_columns text;
        BEGIN
            SELECT string_agg(format('OLD.%I', attname), ', ' ORDER BY attnum),
                   string_agg(format('NEW.%I', attname), ', ' ORDER BY attnum)
              INTO STRICT old_columns, new_columns
              FROM pg_catalog.pg_attribute
             WHERE attrelid = 'articles'::regclass AND attnum > 0
               AND NOT attisdropped AND attgenerated = '';
            EXECUTE format($create$
                CREATE TRIGGER draft_publish_revision BEFORE UPDATE OF
                    slug, title, content, excerpt, category, status, author, cover_image, date,
                    read_time, meta_description, keywords, translations, schema_data, published_at ON articles
                FOR EACH ROW WHEN (ROW(%s) IS DISTINCT FROM ROW(%s))
                EXECUTE FUNCTION advance_draft_publish_revision()
            $create$, old_columns, new_columns);
        END;
        $trigger$;
    ''')


def dispatch_due(limit=10):
    """Small bounded transactions let competing dispatchers claim different rows."""
    count = 0
    for _ in range(limit):
        connection = get_connection()
        try:
            with connection, connection.cursor() as cur:
                cur.execute('''SELECT job_id, slug, draft_revision, dispatched_at, dispatch_count
                    FROM draft_publish_jobs
                    WHERE outcome IS NULL AND (dispatched_at IS NULL OR
                        dispatched_at <= CURRENT_TIMESTAMP - interval '30 seconds')
                    ORDER BY dispatched_at NULLS FIRST, created_at, job_id
                    LIMIT 1 FOR UPDATE SKIP LOCKED''')
                job = cur.fetchone()
                if job is None:
                    return count
                job_id, slug, revision, dispatched_at, sends = job
                outcome = _committed_publication(cur, job_id) if dispatched_at is not None else None
                send = outcome is None
                if send and dispatched_at is not None:
                    queue = get_queue()
                    try:
                        queued_job = Job.fetch(job_id, connection=queue.connection, serializer=JSONSerializer)
                    except NoSuchJobError:
                        if sends >= 3:
                            outcome, send = _QUEUE_FAILURE, False
                    else:
                        send = False
                        job_status = queued_job.get_status(refresh=False)
                        if job_status == 'finished':
                            outcome = queued_job.return_value() or _QUEUE_FAILURE
                        elif job_status in {'failed', 'stopped', 'canceled'}:
                            outcome = _QUEUE_FAILURE
                if send:
                    try:
                        get_queue().enqueue(run, slug, revision, job_id=job_id, unique=True,
                                            job_timeout=300, result_ttl=900, failure_ttl=900)
                    except DuplicateJobError:
                        # An acknowledgment may have preceded a failed database commit.
                        pass
                cur.execute('''UPDATE draft_publish_jobs SET dispatched_at = CURRENT_TIMESTAMP,
                    dispatch_count = dispatch_count + %s, outcome = %s WHERE job_id = %s''',
                            (int(send), Json(outcome) if outcome is not None else None, job_id))
        except RedisError:
            return count  # Transaction rolled back; this item stays eligible.
        finally:
            release_connection(connection)
        count += int(send)
    return count


def _dispatch_record(job_id):
    connection = get_connection()
    try:
        with connection.cursor() as cur:
            cur.execute('SELECT dispatched_at, outcome FROM draft_publish_jobs WHERE job_id = %s', (job_id,))
            return cur.fetchone()
    finally:
        release_connection(connection)


def _committed_publication(cur, job_id):
    cur.execute('''SELECT article_slug FROM article_quality_audits
        WHERE audit_payload ? 'publish_job_id' AND audit_payload->>'publish_job_id' = %s
        ORDER BY id DESC LIMIT 1''', (job_id,))
    row = cur.fetchone()
    return {'state': 'published', 'slug': row[0]} if row else None


def committed_publication(job_id):
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            return _committed_publication(cursor, job_id)
    finally:
        release_connection(connection)


def record_review_outcome(cur, job_id, audit):
    """Persist the review terminal result in the same transaction as its audit."""
    unavailable = audit.get('verdict') == 'UNAVAILABLE'
    outcome = {
        'state': 'failed' if unavailable else 'blocked',
        'message': ('审核服务暂时不可用，草稿未发布。'
                    if unavailable else '审核未通过，已保留草稿。'),
        'quality_audit': {'top_fixes': (audit.get('top_fixes') or [])[:3]},
    }
    _record_outcome(cur, job_id, outcome)
    return outcome


def _record_outcome(cur, job_id, outcome):
    cur.execute('UPDATE draft_publish_jobs SET outcome = %s WHERE job_id = %s AND outcome IS NULL',
                (Json(outcome), job_id))


def run(slug, revision):
    from rq import get_current_job

    from cache_warmer import SITE_URL, warm_article
    from editorial_runtime import activate, session_lock
    from harness_trace import PostgresSink, trace_run
    from manual_publishing import publish_draft_fresh
    from publish_events import record

    job_id = get_current_job().id
    lock_key = int.from_bytes(bytes.fromhex(job_id[8:24]), 'big', signed=True)
    with session_lock(lock_key) as acquired:
        if not acquired:
            raise RuntimeError('Publication job is already running')
        committed = committed_publication(job_id)
        if committed is not None:
            return committed
        dispatch = _dispatch_record(job_id)
        if dispatch is None:
            raise LookupError('Publication job was not durably accepted')
        if dispatch[1] is not None:
            return dispatch[1]
        activate()
        sink = PostgresSink() if os.getenv('ANIME_AGENT_TRACE_ENABLED') == '1' else None
        try:
            with trace_run('manual', run_id=f'rq:{job_id}', sink=sink):
                article = asyncio.run(publish_draft_fresh(slug, expected_revision=revision, job_id=job_id))
        except (LookupError, ValueError):
            connection = get_connection()
            try:
                with connection, connection.cursor() as cur:
                    _record_outcome(cur, job_id, _QUEUE_FAILURE)
            finally:
                release_connection(connection)
            record(job_id, 'failed')
            raise
        finally:
            if sink is not None:
                sink.flush(timeout=2)
    if article.get('_manual_published') and article['status'] == 'published':
        record(job_id, 'published')
        try:
            warm_article(article['slug'], base_url=os.getenv('CACHE_WARM_BASE_URL', SITE_URL))
        except Exception:
            pass
        return {'state': 'published', 'slug': article['slug']}
    outcome = article['_publish_job_outcome']
    record(job_id, outcome['state'])
    return outcome


def status(job_id):
    if not re.fullmatch(r'publish-[0-9a-f]{64}', job_id):
        return None
    committed = committed_publication(job_id)
    if committed is not None:
        return committed
    dispatch = _dispatch_record(job_id)
    if dispatch is None:
        return None
    if dispatch[1] is not None:
        return dispatch[1]
    if dispatch[0] is None:
        return {'state': 'queued'}
    try:
        queue = get_queue()
        job = Job.fetch(job_id, connection=queue.connection, serializer=JSONSerializer)
        if job.origin != QUEUE_NAME:
            return {'state': 'queued'}
        job_status = job.get_status(refresh=False)
    except (NoSuchJobError, RedisError):
        return {'state': 'queued'}
    if job_status == 'started':
        return {'state': 'running'}
    # Never expose a volatile terminal result before PostgreSQL records it.
    return {'state': 'queued'}
