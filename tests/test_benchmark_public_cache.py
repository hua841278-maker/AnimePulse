"""Local HTTP cache benchmark's safety and measurement checks."""
from importlib import import_module
import json

import pytest


@pytest.fixture
def benchmark():
    try:
        return import_module('ops.benchmark_public_cache')
    except ModuleNotFoundError as exc:
        if exc.name == 'ops.benchmark_public_cache':
            pytest.fail('The local public-cache benchmark CLI is missing')
        raise


@pytest.mark.parametrize('endpoint', ['npipe:////./pipe/dockerDesktopLinuxEngine', 'unix:///var/run/docker.sock'])
def test_accepts_local_docker_socket(benchmark, endpoint):
    assert benchmark.local_docker_socket(endpoint) == endpoint


@pytest.mark.parametrize('endpoint', ['tcp://localhost:2375', 'ssh://example.com', 'npipe:////server/pipe/docker'])
def test_rejects_non_local_docker_endpoints(benchmark, endpoint):
    with pytest.raises(ValueError, match='local Docker socket'):
        benchmark.local_docker_socket(endpoint)


def test_requires_a_single_ipv4_loopback_port(benchmark):
    assert benchmark.loopback_port('127.0.0.1:55432\n') == 55432
    for binding in ('0.0.0.0:55432', '127.0.0.1:0', '127.0.0.1:65536', '127.0.0.1:123\n0.0.0.0:123'):
        with pytest.raises(ValueError, match='loopback'):
            benchmark.loopback_port(binding)


def test_overrides_external_database_and_ignores_compose_env_files(benchmark):
    env = benchmark.isolated_environment({
        'ANIMEPULSE_DATABASE_URL': 'postgresql://prod.example/real',
        'ANIMEPULSE_PORT': '3001', 'ANIMEPULSE_UPLOADS': 'C:/production/uploads',
        'DOCKER_HOST': 'ssh://example.com', 'DOCKER_CONTEXT': 'remote',
        'COMPOSE_ENV_FILES': 'prod.env', 'COMPOSE_PROJECT_NAME': 'existing-project',
        'ENABLE_PUBLISH_SCHEDULER': '1', 'ENABLE_GENERATION_PIPELINE': '1', 'PATH': 'keep',
    })
    assert env['PATH'] == 'keep'
    assert env['ANIMEPULSE_DATABASE_URL'] == 'postgresql://animepulse:animepulse@db:5432/animepulse'
    assert env['ANIMEPULSE_UPLOADS'] == 'uploads'
    assert env['ANIMEPULSE_PORT'] == '0'
    assert env['ENABLE_PUBLISH_SCHEDULER'] == '0'
    assert env['ENABLE_GENERATION_PIPELINE'] == '0'
    assert env['COMPOSE_DISABLE_ENV_FILE'] == 'true'
    assert not {'DOCKER_HOST', 'DOCKER_CONTEXT', 'COMPOSE_ENV_FILES', 'COMPOSE_PROJECT_NAME'} & env.keys()


def test_rejects_a_nonloopback_compose_binding_before_startup(benchmark):
    with pytest.raises(ValueError, match='loopback'):
        benchmark.validate_compose_config({'services': {'api': {'ports': [
            {'host_ip': '0.0.0.0', 'target': 3001, 'published': '0'},
        ]}}})


def test_parses_redis_hits_misses_and_command_calls(benchmark):
    info = '\r\n'.join((
        '# Stats', 'keyspace_hits:18', 'keyspace_misses:9', '# Commandstats',
        'cmdstat_get:calls=27,usec=3,usec_per_call=1.0',
        'cmdstat_setex:calls=9,usec=5,usec_per_call=1.0',
    ))
    assert benchmark.redis_counters(info) == (18, 9, 27, 9)


@pytest.mark.parametrize('mode,pg,redis', [
    ('warm_redis', (4, 0), (4, 0, 4, 0)),
    ('cold_redis', (4, 4), (0, 4, 4, 4)),
    ('redis_down', (4, 4), None),
])
def test_requires_mode_specific_postgres_and_redis_evidence(benchmark, mode, pg, redis):
    benchmark.verify_phase(mode, 4, pg, redis)
    with pytest.raises(ValueError, match='PostgreSQL'):
        benchmark.verify_phase(mode, 4, (pg[0], pg[1] + 1), redis)
    with pytest.raises(ValueError, match='Redis'):
        benchmark.verify_phase(mode, 4, pg, (0, 0, 0, 0))


def test_requires_expected_nonempty_fixture_and_identical_response(benchmark):
    articles = [{'slug': f'cache-bench-{i:03}'} for i in range(240, 180, -1)]
    baseline = json.dumps({'success': True, 'articles': articles}).encode()
    assert benchmark.validate_response(200, 'no-store', baseline) == 60
    assert benchmark.validate_response(200, 'no-store', baseline, baseline) == 60
    with pytest.raises(ValueError, match='differed'):
        benchmark.validate_response(200, 'no-store', baseline.replace(b'240', b'241'), baseline)
    with pytest.raises(ValueError, match='fixture'):
        benchmark.validate_response(200, 'no-store', b'{"success":true,"articles":[]}')
    with pytest.raises(ValueError, match='HTTP 503'):
        benchmark.validate_response(503, 'no-store', baseline)
    with pytest.raises(ValueError, match='no-store'):
        benchmark.validate_response(200, 'public', baseline)


def test_reports_median_and_nearest_rank_p95(benchmark):
    assert benchmark.latency_stats([20, *range(1, 20)]) == {'n': 20, 'median_ms': 10.5, 'p95_ms': 19}
