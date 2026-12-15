import importlib
import pytest
from fastapi import HTTPException
from psycopg2 import OperationalError


@pytest.mark.asyncio
async def test_publish_endpoint_returns_accepted_with_job_location(monkeypatch):
    api = importlib.import_module('api_server')
    queue = importlib.import_module('publish_queue')
    monkeypatch.setenv('PUBLISH_QUEUE_REDIS_URL', 'redis://test')
    monkeypatch.setattr(queue, 'enqueue', lambda slug: f'publish-{slug}')
    result = await api.api_publish('draft', api.BackgroundTasks())
    assert result.status_code == 202
    assert result.headers['Location'] == '/api/admin/publish-jobs/publish-draft'


@pytest.mark.asyncio
async def test_submission_is_not_accepted_when_database_is_down(monkeypatch):
    api = importlib.import_module('api_server')
    queue = importlib.import_module('publish_queue')
    monkeypatch.setenv('PUBLISH_QUEUE_REDIS_URL', 'redis://test')

    def offline(slug):
        raise OperationalError('offline')

    monkeypatch.setattr(queue, 'enqueue', offline)
    with pytest.raises(HTTPException) as failure:
        await api.api_publish('draft', api.BackgroundTasks())
    assert failure.value.status_code == 503


def test_healthz_is_available_without_waiting_for_job_dependencies():
    from fastapi.testclient import TestClient
    from api_server import app

    client = TestClient(app)
    assert client.get('/healthz').json() == {'status': 'ok'}


def test_status_is_temporarily_unavailable_when_database_is_down(monkeypatch):
    api = importlib.import_module('api_server')
    queue = importlib.import_module('publish_queue')
    monkeypatch.setenv('PUBLISH_QUEUE_REDIS_URL', 'redis://test')

    def offline(job_id):
        raise OperationalError('offline')

    monkeypatch.setattr(queue, 'status', offline)
    with pytest.raises(HTTPException) as failure:
        api.api_publish_job('publish-example')
    assert failure.value.status_code == 503


def test_public_users_cannot_submit_or_query_draft_jobs(monkeypatch):
    from fastapi.testclient import TestClient
    from api_server import app

    monkeypatch.setenv('PUBLISH_QUEUE_REDIS_URL', 'redis://test')
    client = TestClient(app)
    assert client.post('/api/publish/example').status_code == 401
    assert client.get('/api/admin/publish-jobs/publish-example').status_code == 401
