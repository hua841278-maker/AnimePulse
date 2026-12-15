"""SSE framing, resume and admin access, without Redis or model calls."""
import json

import pytest
from fastapi.testclient import TestClient


JOB = 'publish-' + 'a' * 64
PATH = f'/api/admin/publish-jobs/{JOB}/events'


def test_stream_requires_same_admin_authorization(monkeypatch):
    import api_server as api

    monkeypatch.setenv('PUBLISH_QUEUE_REDIS_URL', 'redis://test')
    monkeypatch.setattr(api, 'verify_jwt', lambda _: {'role': 'user'})
    client = TestClient(api.app)
    assert client.get(PATH).status_code == 401
    assert client.get(PATH, headers={'Authorization': 'Bearer fixture'}).status_code == 403


def test_stream_passes_resume_cursor_and_current_result(monkeypatch):
    import api_server as api
    import publish_events
    import publish_queue

    monkeypatch.setenv('PUBLISH_QUEUE_REDIS_URL', 'redis://test')
    monkeypatch.setattr(api, 'verify_jwt', lambda _: {'role': 'admin'})
    monkeypatch.setattr(publish_queue, 'status', lambda _: {'state': 'published', 'slug': 'draft'})

    async def frames(redis_url, job_id, cursor, initial, read_status):
        assert (redis_url, job_id, cursor, initial) == (
            'redis://test', JOB, 2, {'state': 'published', 'slug': 'draft'})
        assert read_status(job_id) == initial
        yield publish_events.frame(3, {'state': 'running', 'phase': 'quality_gate'})

    monkeypatch.setattr(publish_events, 'event_stream', frames)
    client = TestClient(api.app)
    headers = {'Authorization': 'Bearer fixture', 'Last-Event-ID': '2'}
    response = client.get(PATH, headers=headers)
    assert response.headers['content-type'].startswith('text/event-stream')
    assert response.headers['cache-control'] == 'no-store, no-transform'
    assert response.headers['x-accel-buffering'] == 'no'
    assert 'id: 3\n' in response.text
    assert client.get(PATH, headers={**headers, 'Last-Event-ID': 'junk'}).status_code == 400
    monkeypatch.setattr(publish_queue, 'status', lambda _: None)
    assert client.get(PATH, headers=headers).status_code == 404


@pytest.mark.asyncio
async def test_replay_skips_acknowledged_phases_and_keeps_durable_result(monkeypatch):
    import publish_events as events

    class Feed:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def replay(self, cursor):
            assert cursor == 1
            return [(2, 'reviewing'), (3, 'quality_gate')]

    monkeypatch.setattr(events, 'RedisFeed', lambda *_: Feed())
    outcome = {'state': 'blocked', 'message': '草稿已保留', 'quality_audit': {'top_fixes': ['fix']}}
    frames = [chunk async for chunk in events.event_stream('redis://test', JOB, 1, outcome, None)]
    assert [part.splitlines()[0] for part in frames] == ['id: 2', 'id: 3', 'id: 4']
    results = [json.loads(part.split('data: ', 1)[1]) for part in frames]
    assert [part['phase'] for part in results] == ['reviewing', 'quality_gate', 'blocked']
    assert results[-1]['quality_audit'] == outcome['quality_audit']


@pytest.mark.asyncio
async def test_stream_heartbeats_and_recovers_terminal_result_without_notification(monkeypatch):
    import publish_events as events

    class Feed:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def replay(self, cursor):
            return []

        async def wait(self, timeout):
            assert 0 <= timeout <= 15
            return False

    monkeypatch.setattr(events, 'RedisFeed', lambda *_: Feed())
    checks = iter([{'state': 'queued'}, {'state': 'published', 'slug': 'draft'}])
    frames = [chunk async for chunk in events.event_stream(
        'redis://test', JOB, 1, {'state': 'queued'}, lambda _: next(checks))]
    assert frames[0] == ': heartbeat\n\n'
    assert frames[1].startswith('id: 4\n')
