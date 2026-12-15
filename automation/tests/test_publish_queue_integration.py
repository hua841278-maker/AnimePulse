"""Opt-in integration tests with disposable PostgreSQL and Redis instances."""
import asyncio
import json
import os
import subprocess
import sys
from uuid import uuid4
from urllib.parse import urlsplit

import pytest
from rq import SimpleWorker
from rq.job import Job
from rq.timeouts import TimerDeathPenalty


pytestmark = pytest.mark.skipif(
    os.getenv('ANIMEPULSE_RUN_QUEUE_INTEGRATION') != '1' or os.getenv('PYTHON_DOTENV_DISABLED') != '1',
    reason='requires explicit test database/Redis configuration with dotenv loading disabled',
)


@pytest.fixture(autouse=True)
def require_disposable_services():
    database = urlsplit(os.environ['DATABASE_URL'])
    assert database.hostname == '127.0.0.1' and database.path == '/animepulse_test'
    for key in ('PUBLISH_QUEUE_REDIS_URL', 'PUBLIC_CACHE_REDIS_URL'):
        assert urlsplit(os.environ[key]).hostname == '127.0.0.1'


@pytest.mark.parametrize('edit_when', [None, 'before_review', 'during_review', 'review_blocks'])
def test_worker_protects_draft_version_and_updates_public_cache(monkeypatch, tmp_path, edit_when):
    from PIL import Image
    import cache_warmer
    import editorial_runtime
    import publisher
    import technical_publish_gate
    from api_server import app, require_admin
    from database import DATABASE_URL, get_connection, release_connection
    from fastapi.testclient import TestClient
    from generator import AIGenerator
    from publish_queue import get_queue
    from review_protocol import attach_review_trace
    from rq.serializers import JSONSerializer
    from test_agentic_publisher import dossier, review

    class TestWorker(SimpleWorker):
        death_penalty_class = TimerDeathPenalty

    reviewed = []

    def change_draft():
        connection = get_connection()
        try:
            with connection, connection.cursor() as cur:
                cur.execute("UPDATE articles SET title = %s WHERE slug = %s", ('Edited draft', slug))
        finally:
            release_connection(connection)

    async def judge(self, article, dossier, *, history_session):
        reviewed.append(article['slug'])
        if edit_when == 'during_review':
            change_draft()
        audit = review(article, verdict='BLOCK' if edit_when == 'review_blocks' else 'SHIP')
        attach_review_trace(article, audit)
        return audit

    monkeypatch.setattr(AIGenerator, '_judge_article', judge)
    monkeypatch.setattr(publisher, 'notify_search_engines', lambda *a, **k: None)
    monkeypatch.setattr(cache_warmer, 'warm_article', lambda *a, **k: None)
    monkeypatch.setattr(technical_publish_gate, '_DEFAULT_MEDIA_ROOT', tmp_path)
    monkeypatch.setattr(editorial_runtime, '_active', False)
    monkeypatch.setenv('AGENTIC_SEO_ENABLED', '1')
    monkeypatch.setenv('ANIME_AGENT_TRACE_ENABLED', '0')
    Image.new('RGB', (4, 4), 'red').save(tmp_path / 'cover.png')

    assert os.environ['PUBLIC_CACHE_REDIS_URL']
    queue = get_queue()
    slug = f'queue-test-{uuid4().hex}'
    research = dict(dossier(), prompt_version='test-v1', research_model='offline-model')
    run_id = publisher.save_research_run({}, research)
    content = '<p>' + 'An official source confirmed the premiere and cast information. ' * 24 + '</p>'
    metadata = 'The official announcement confirms the premiere date and cast details for this article.'
    translations = {lang: {'title': 'Test title', 'html_content': content,
                           'meta_description': metadata} for lang in ('zh', 'en')}
    connection = get_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute('''INSERT INTO articles
                    (slug, title, content, status, cover_image, date, category, author, meta_description, translations)
                    VALUES (%s, %s, %s, 'draft', '/uploads/cover.png', CURRENT_DATE,
                            'News', 'AnimePulse', %s, %s)''',
                               (slug, 'Offline queue test', content, metadata, json.dumps(translations)))
                publisher.save_quality_audit(cursor, slug, {
                    'research_run_id': run_id, 'verdict': 'BLOCK', 'evaluated_at': '2026-11-14T00:00:00Z',
                })
    finally:
        release_connection(connection)

    monkeypatch.setitem(app.dependency_overrides, require_admin, lambda: {'role': 'admin'})
    client = TestClient(app)
    assert slug not in client.get('/api/articles').text

    first = client.post(f'/api/publish/{slug}')
    second = client.post(f'/api/publish/{slug}')
    assert first.status_code == second.status_code == 202
    assert first.json()['job_id'] == second.json()['job_id']
    status_url = first.headers['Location']
    assert client.get(status_url).json()['state'] == 'queued'
    if edit_when == 'before_review':
        change_draft()

    # The API records acceptance in PostgreSQL; only the dispatcher talks to RQ.
    from publish_queue import dispatch_due
    assert first.json()['job_id'] not in queue.job_ids
    assert dispatch_due() >= 1

    worker = TestWorker([queue], connection=queue.connection, serializer=JSONSerializer)
    assert worker.work(burst=True)
    state = client.get(status_url).json()
    job = Job.fetch(first.json()['job_id'], connection=queue.connection, serializer=JSONSerializer)
    if edit_when == 'review_blocks':
        assert state['state'] == 'blocked', (state, job.exc_info)
        assert reviewed == [slug]
        job.delete()
        connection = get_connection()
        try:
            with connection, connection.cursor() as cur:
                cur.execute("UPDATE draft_publish_jobs SET dispatched_at = NOW() - interval '1 minute' WHERE job_id = %s",
                            (job.id,))
        finally:
            release_connection(connection)
        dispatch_due()
        assert job.id not in queue.job_ids
        assert client.get(status_url).json() == state
        assert slug not in client.get('/api/articles').text
        return
    if edit_when:
        assert state['state'] in {'failed', 'blocked'}
        assert len(reviewed) == int(edit_when == 'during_review')
        assert slug not in client.get('/api/articles').text
        connection = get_connection()
        try:
            with connection.cursor() as cur:
                cur.execute("SELECT title, status FROM articles WHERE slug = %s", (slug,))
                assert cur.fetchone() == ('Edited draft', 'draft')
        finally:
            release_connection(connection)
        return
    assert state['state'] == 'published', (state, job.exc_info)
    assert reviewed == [slug]
    progress = client.get(f'{status_url}/events')
    assert progress.status_code == 200
    assert [line for line in progress.text.splitlines() if line.startswith('id:')] == [
        'id: 1', 'id: 2', 'id: 3', 'id: 4',
    ]
    resumed = client.get(f'{status_url}/events', headers={'Last-Event-ID': '2'})
    assert [line for line in resumed.text.splitlines() if line.startswith('id:')] == ['id: 3', 'id: 4']
    assert slug in client.get('/api/articles').text
    assert client.get(f'/api/articles/{slug}').status_code == 200
    sitemap = client.get('/sitemap.xml')
    assert sitemap.status_code == 200
    assert slug in sitemap.text

    job.delete()
    assert client.get(status_url).json()['state'] == 'published'

    subprocess.run([sys.executable, '-B', '-c',
                    'import sys; from publisher import unpublish_article; '
                    'raise SystemExit(0 if unpublish_article(sys.argv[1]) else 1)', slug],
                   env={**os.environ, 'DATABASE_URL': DATABASE_URL}, check=True)
    assert slug not in client.get('/api/articles').text
    assert client.get(f'/api/articles/{slug}').status_code == 404
    assert slug not in client.get('/sitemap.xml').text
    assert client.get('/sitemap.xml').headers['Cache-Control'] == 'no-store'

    monkeypatch.setenv('PUBLIC_CACHE_REDIS_URL', 'redis://127.0.0.1:1/0')
    assert client.get('/api/articles').status_code == 200


@pytest.mark.asyncio
async def test_progress_notification_wakes_an_independent_process_reader():
    from publish_events import RedisFeed, _keys, event_stream
    from publish_queue import get_queue

    job_id = f'publish-{uuid4().hex}{uuid4().hex}'
    redis_url = os.environ['PUBLISH_QUEUE_REDIS_URL']
    key, _ = _keys(job_id)
    queue_redis = get_queue().connection
    try:
        async with RedisFeed(redis_url, job_id) as feed:
            assert await feed.replay(0) == []
            child = await asyncio.create_subprocess_exec(
                sys.executable, '-B', '-c',
                'import sys; from publish_events import record; '
                'job = sys.argv[1]; '
                'record(job, "reviewing"); record(job, "quality_gate"); record(job, "reviewing")',
                job_id,
            )
            assert await feed.wait(5)
            assert await asyncio.wait_for(child.wait(), timeout=8) == 0
            assert await feed.replay(2) == [(3, 'quality_gate')]
            assert 0 < queue_redis.ttl(key) <= 900
        result = {'state': 'blocked', 'message': '人工测试回执'}
        frames = [chunk async for chunk in event_stream(redis_url, job_id, 2, result, None)]
        assert [chunk.splitlines()[0] for chunk in frames] == ['id: 3', 'id: 4']
    finally:
        queue_redis.delete(key)


def test_submission_survives_queue_outage_and_retries_the_same_dispatch(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from fastapi.testclient import TestClient
    from api_server import app, require_admin
    from database import get_connection, release_connection
    from publish_queue import get_queue

    slug = f'queue-test-{uuid4().hex}'
    connection = get_connection()
    try:
        with connection:
            with connection.cursor() as cur:
                cur.execute("INSERT INTO articles (slug,title,content,status) VALUES (%s,%s,%s,'draft')",
                            (slug, 'Draft', '<p>News</p>'))
    finally:
        release_connection(connection)
    monkeypatch.setitem(app.dependency_overrides, require_admin, lambda: {'role': 'admin'})
    redis_url = os.environ['PUBLISH_QUEUE_REDIS_URL']
    monkeypatch.setenv('PUBLISH_QUEUE_REDIS_URL', 'redis://127.0.0.1:1/0')
    client = TestClient(app)
    path = f'/api/publish/{slug}'
    first = client.post(path)
    second = client.post(path)
    assert first.status_code == second.status_code == 202
    assert first.json()['job_id'] == second.json()['job_id']
    status_url = first.headers['Location']
    assert client.get(status_url).json()['state'] == 'queued'

    from publish_queue import dispatch_due
    assert dispatch_due() == 0
    monkeypatch.setenv('PUBLISH_QUEUE_REDIS_URL', redis_url)
    with ThreadPoolExecutor(max_workers=2) as dispatchers:
        list(dispatchers.map(lambda _: dispatch_due(), range(2)))
    job_id = first.json()['job_id']
    queue = get_queue()
    assert queue.job_ids.count(job_id) == 1
    assert client.get(status_url).json()['state'] == 'queued'
    Job.fetch(job_id, connection=queue.connection).delete(remove_from_queue=True)
    connection = get_connection()
    try:
        with connection, connection.cursor() as cur:
            cur.execute("UPDATE draft_publish_jobs SET dispatched_at = NOW() - interval '1 minute' WHERE job_id = %s",
                        (job_id,))
    finally:
        release_connection(connection)
    assert dispatch_due() >= 1
    assert queue.job_ids.count(job_id) == 1
    Job.fetch(job_id, connection=queue.connection).delete(remove_from_queue=True)
    connection = get_connection()
    try:
        with connection, connection.cursor() as cur:
            cur.execute('DELETE FROM draft_publish_jobs WHERE job_id = %s', (job_id,))
    finally:
        release_connection(connection)
