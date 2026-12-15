"""Durable workflow tests; all models and publisher network effects are scripted."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import pytest


def test_opt_in_endpoint_does_not_start_a_job_on_public_or_legacy_path(monkeypatch):
    from api_server import app, require_admin
    from fastapi.testclient import TestClient

    monkeypatch.delenv('ENABLE_GENERATION_PIPELINE', raising=False)
    client = TestClient(app)
    assert client.post('/api/admin/generation-jobs/123').status_code == 401
    monkeypatch.setitem(app.dependency_overrides, require_admin, lambda: {'role': 'admin'})
    assert client.post('/api/admin/generation-jobs/123').status_code == 404
    monkeypatch.setenv('ENABLE_GENERATION_PIPELINE', '1')
    monkeypatch.setenv('ENABLE_PUBLISH_SCHEDULER', '1')
    assert client.post('/api/admin/generation-jobs/123').status_code == 404
    monkeypatch.setenv('ENABLE_PUBLISH_SCHEDULER', '0')
    monkeypatch.setenv('AGENTIC_SEO_ENABLED', '0')
    assert client.post('/api/admin/generation-jobs/123').status_code == 404


@pytest.fixture
def isolated_db(monkeypatch):
    if os.environ.get('ANIMEPULSE_RUN_GENERATION_INTEGRATION') != '1':
        pytest.skip('needs disposable local PostgreSQL')
    dsn = urlsplit(os.environ['DATABASE_URL'])
    assert os.environ['PYTHON_DOTENV_DISABLED'] == '1'
    assert dsn.hostname == '127.0.0.1' and dsn.path == '/animepulse_test'
    monkeypatch.setenv('ENABLE_GENERATION_PIPELINE', '1')
    monkeypatch.setenv('ENABLE_PUBLISH_SCHEDULER', '0')
    monkeypatch.setenv('ANIME_AGENT_TRACE_ENABLED', '0')
    from editorial_runtime import transaction
    return transaction


def seed(transaction):
    slug = 'generation-test-' + uuid4().hex
    url = 'https://example.com/' + slug
    text = 'An official source confirmed the premiere and cast information. ' * 12
    metadata = {'verified_fetch': {'url': url, 'final_url': url, 'body_read': True,
                'sha256': hashlib.sha256(text.encode()).hexdigest(), 'source_kind': 'media'}}
    with transaction() as cur:
        cur.execute('''INSERT INTO scraped_news (slug,title,link,text_content,operational_metadata)
                       VALUES (%s,%s,%s,%s,%s) RETURNING id''',
                    (slug, slug, url, text, json.dumps(metadata)))
        return cur.fetchone()[0], slug


async def run_scripted_worker(stop_after_write=False, limit=None):
    from generation_pipeline import run_one
    from test_agentic_publisher import dossier, review
    import publisher
    import technical_publish_gate

    publisher.notify_search_engines = lambda *args, **kwargs: None
    technical_publish_gate._DEFAULT_MEDIA_ROOT = Path(os.environ['GENERATION_FIXTURE_MEDIA'])
    results = Path(os.environ['GENERATION_FIXTURE_CALLS'])
    canonical = os.environ.get('GENERATION_FIXTURE_CANONICAL')

    def log(stage):
        with results.open('a', encoding='utf-8') as output:
            output.write(stage + '\n')

    class ScriptedGenerator:
        async def _research_candidate(self, source, *, history_session):
            log('research')
            result = dict(dossier(), prompt_version='fixture', research_model='offline')
            if canonical:
                assert history_session.observe_stored_target(canonical, os.environ['GENERATION_FIXTURE_CANONICAL_VERSION'])
                result.update(decision='UPDATE_EXISTING', existing_article_slug=canonical)
            return result

        async def generate_article(self, source, *, research_dossier, history_session, write_only):
            assert write_only is True
            log('write')
            content = '<p>' + source['text_content'] * 2 + '</p>'
            meta = 'The official announcement confirms the premiere date and cast details for this article.'
            return dict(slug=canonical or source['slug'], title='Test article', content=content, excerpt=meta,
                        meta_description=meta, category='News', author='AnimePulse',
                        date='2026-11-21', read_time=2, cover_image='/uploads/cover.png',
                        keywords=[], schema_data={}, status='draft',
                        translations={lang: {'title': 'Test article', 'html_content': content,
                                            'meta_description': meta} for lang in ('en', 'zh')})

        async def _judge_article(self, article, dossier, *, history_session):
            log('review')
            return review(article, verdict=os.environ.get('GENERATION_FIXTURE_VERDICT', 'SHIP'))

    if stop_after_write:
        for _ in range(2):
            assert await run_one(generator_factory=ScriptedGenerator)
        os._exit(75)
    if limit is not None:
        for _ in range(limit):
            assert await run_one(generator_factory=ScriptedGenerator)
    else:
        while await run_one(generator_factory=ScriptedGenerator):
            pass


def test_process_restart_after_writer_does_not_rerun_research_or_write(isolated_db, monkeypatch, tmp_path):
    from PIL import Image
    from generation_store import submit, get_job

    source_id, slug = seed(isolated_db)
    first = submit(source_id)
    assert submit(source_id)['job_id'] == first['job_id']
    log = tmp_path / 'calls.txt'
    Image.new('RGB', (6, 6), 'red').save(tmp_path / 'cover.png')
    monkeypatch.setenv('GENERATION_FIXTURE_MEDIA', str(tmp_path))
    monkeypatch.setenv('GENERATION_FIXTURE_CALLS', str(log))
    monkeypatch.setenv('ANIME_AGENT_TRACE_ENABLED', '1')
    script = ('import asyncio; from test_generation_pipeline import run_scripted_worker; '
              'asyncio.run(run_scripted_worker({}))')
    interrupted = subprocess.run([sys.executable, '-B', '-c', script.format(True)], timeout=35)
    assert interrupted.returncode == 75
    assert get_job(first['job_id'])['stage'] == 'review'
    assert log.read_text().splitlines() == ['research', 'write']
    subprocess.run([sys.executable, '-B', '-c', script.format(False)], check=True, timeout=35)
    assert log.read_text().splitlines() == ['research', 'write', 'review']
    assert get_job(first['job_id'])['state'] == 'published'
    assert get_job(first['job_id'])['trace_run_id'] == 'generation:' + first['job_id']
    with isolated_db() as cur:
        cur.execute('SELECT status FROM articles WHERE slug=%s', (slug,))
        assert cur.fetchone() == ('published',)
        cur.execute("SELECT count(*) FROM article_quality_audits WHERE audit_payload->>'generation_job_id'=%s",
                    (first['job_id'],))
        assert cur.fetchone() == (1,)
        cur.execute('SELECT DISTINCT stage FROM agent_harness_events WHERE run_id=%s',
                    ('generation:' + first['job_id'],))
        assert {'research', 'write', 'review', 'publish'} <= {row[0] for row in cur.fetchall()}


@pytest.mark.asyncio
@pytest.mark.parametrize('change_stage,new_status', [('after_write', 'published'), ('after_review', 'published'),
                                                      ('after_write', 'draft'), ('after_review', 'draft')])
async def test_canonical_change_preserves_old_url_and_saves_independent_draft(
        isolated_db, monkeypatch, tmp_path, change_stage, new_status):
    from generation_store import submit, get_job
    from PIL import Image

    slug = ('canonical-fixture-' + uuid4().hex).ljust(255, 'a')
    with isolated_db() as cur:
        cur.execute('''INSERT INTO articles (slug,title,content,status,date,updated_at)
                       VALUES (%s,'Canonical original','<p>Canonical body.</p>','published',
                               '2026-11-21',CURRENT_TIMESTAMP) RETURNING updated_at''', (slug,))
        version = cur.fetchone()[0].isoformat()
    monkeypatch.setenv('GENERATION_FIXTURE_CANONICAL', slug)
    monkeypatch.setenv('GENERATION_FIXTURE_CANONICAL_VERSION', version)
    monkeypatch.setenv('GENERATION_FIXTURE_MEDIA', str(tmp_path))
    monkeypatch.setenv('GENERATION_FIXTURE_CALLS', str(tmp_path / 'calls.txt'))
    Image.new('RGB', (6, 6), 'red').save(tmp_path / 'cover.png')
    job_id = submit(seed(isolated_db)[0])['job_id']
    await run_scripted_worker(limit=2 if change_stage == 'after_write' else 3)
    with isolated_db() as cur:
        cur.execute('''UPDATE articles SET title='A newer canonical title',
                    status=%s WHERE slug=%s''', (new_status, slug))
    await run_scripted_worker()
    job = get_job(job_id)
    assert job['state'] == 'draft' and job['failure'] == 'canonical_changed'
    assert job['result_slug'] != slug
    with isolated_db() as cur:
        cur.execute('SELECT title,status FROM articles WHERE slug=%s', (slug,))
        assert cur.fetchone() == ('A newer canonical title', new_status)
        cur.execute('SELECT status FROM articles WHERE slug=%s', (job['result_slug'],))
        assert cur.fetchone() == ('draft',)


@pytest.mark.asyncio
async def test_review_block_is_a_draft_and_metrics_reports_editorial_rejection(isolated_db, monkeypatch, tmp_path):
    from generation_store import submit, get_job, metrics
    from PIL import Image

    monkeypatch.setenv('GENERATION_FIXTURE_MEDIA', str(tmp_path))
    monkeypatch.setenv('GENERATION_FIXTURE_CALLS', str(tmp_path / 'calls.txt'))
    monkeypatch.setenv('GENERATION_FIXTURE_VERDICT', 'BLOCK')
    Image.new('RGB', (6, 6), 'red').save(tmp_path / 'cover.png')
    job = submit(seed(isolated_db)[0])
    with isolated_db() as cur:
        cur.execute("UPDATE generation_jobs SET ready_at=NOW()-interval '6 minutes' WHERE job_id=%s", (job['job_id'],))
    assert 'queue_backlog' in metrics()['alerts']
    await run_scripted_worker()
    saved = get_job(job['job_id'])
    assert saved['state'] == 'draft' and saved['failure'] == 'editorial_rejection'
    assert any(row['failure'] == 'editorial_rejection' for row in metrics()['jobs'])
    assert 'queue_backlog' not in metrics()['alerts']


@pytest.mark.asyncio
async def test_changed_source_does_not_publish_and_can_be_submitted_as_new_business_revision(
        isolated_db, monkeypatch, tmp_path):
    from generation_store import submit, get_job
    from PIL import Image

    monkeypatch.setenv('GENERATION_FIXTURE_MEDIA', str(tmp_path))
    monkeypatch.setenv('GENERATION_FIXTURE_CALLS', str(tmp_path / 'calls.txt'))
    Image.new('RGB', (6, 6), 'red').save(tmp_path / 'cover.png')
    source_id, slug = seed(isolated_db)
    original = submit(source_id)
    await run_scripted_worker(limit=2)
    with isolated_db() as cur:
        cur.execute("UPDATE scraped_news SET title=title || ' corrected' WHERE id=%s", (source_id,))
    assert (await run_scripted_worker(limit=1)) is None
    outcome = get_job(original['job_id'])
    assert outcome['state'] == 'failed' and outcome['failure'] == 'source_changed'
    with isolated_db() as cur:
        cur.execute('SELECT 1 FROM articles WHERE slug=%s', (slug,))
        assert cur.fetchone() is None
    new = submit(source_id)
    assert new['source_revision'] == 2 and new['job_id'] != original['job_id']
    await run_scripted_worker()
    assert get_job(new['job_id'])['state'] == 'published'


def test_expired_lease_is_fenced_and_reported_separately_from_tool_failure(isolated_db):
    from generation_store import submit, claim_next, fail, get_job, metrics

    job = submit(seed(isolated_db)[0])
    old = claim_next()
    assert old.job_id == job['job_id']
    assert claim_next() is None
    with isolated_db() as cur:
        cur.execute("UPDATE generation_jobs SET lease_until=NOW()-interval '1 second' WHERE job_id=%s",
                    (old.job_id,))
    fresh = claim_next()
    assert fresh.job_id == old.job_id and fresh.lease_token != old.lease_token
    assert fail(old, 'tool_failure') is False
    assert fail(fresh, 'tool_failure') is True
    saved = get_job(old.job_id)
    assert saved['state'] == 'queued'
    assert saved['attempt'] == 2 and saved['interruptions'] == 1
    assert saved['failure'] == 'tool_failure'
    assert any(row['failure'] == 'tool_failure' for row in metrics()['jobs'])
    with isolated_db() as cur:
        cur.execute("UPDATE generation_jobs SET state='failed' WHERE job_id=%s", (old.job_id,))
