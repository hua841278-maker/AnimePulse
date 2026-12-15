"""Benchmark GET /api/articles in a disposable, loopback-only Compose project.

Run from the repository with: python ops/benchmark_public_cache.py --samples 30
Requires local animepulse-backend:local, postgres:16-alpine and redis:7-alpine
images. Build the backend from the intended checkout first (docker compose build
api); the benchmark itself does not build or pull images. It reports the actual
backend image ID. No worker, scheduler, live data, CDN or production is involved.
"""
import argparse
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
from math import ceil
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
from time import perf_counter_ns
from uuid import UUID, uuid4


ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = '/api/articles'
FIXTURE_ROWS = 240
PAGE_SIZE = 60
VERSION_QUERY = 'SELECT version::text FROM public_content_version WHERE singleton'
FIXTURE_SQL = f"""
CREATE EXTENSION pg_stat_statements;
INSERT INTO articles (slug, title, content, excerpt, category, status, author,
                      date, read_time, meta_description, translations)
SELECT 'cache-bench-' || lpad(i::text, 3, '0'),
       'Fictional anime benchmark ' || i,
       '<p>' || repeat('Synthetic article body with no external source. ', 85) || i || '</p>',
       'Synthetic fixture excerpt ' || i,
       'Anime News', 'published', 'Benchmark fixture',
       DATE '2024-01-01' + i, 3, 'Synthetic description ' || i,
       jsonb_build_object('en', jsonb_build_object(
           'title', 'Fictional anime benchmark ' || i, 'excerpt', 'Synthetic fixture excerpt ' || i,
           'html_content', '<p>' || repeat('Synthetic translation fixture. ', 85) || i || '</p>'))
FROM generate_series(1, {FIXTURE_ROWS}) AS i;
"""
COUNTERS_SQL = f"""
SELECT COALESCE(sum(calls) FILTER (WHERE btrim(query) = '{VERSION_QUERY}'), 0),
       COALESCE(sum(calls) FILTER (
           WHERE query ~* 'FROM[[:space:]]+articles[[:space:]]'
             AND query ~* 'AS[[:space:]]+policy_content'
       ), 0)
FROM pg_stat_statements;
"""


def isolated_environment(environ):
    env = {
        key: value for key, value in environ.items()
        if key.upper() not in ('DOCKER_HOST', 'DOCKER_CONTEXT') and not key.upper().startswith('COMPOSE_')
    }
    env.update({
        'COMPOSE_DISABLE_ENV_FILE': 'true',
        'ANIMEPULSE_DATABASE_URL': 'postgresql://animepulse:animepulse@db:5432/animepulse',
        'ANIMEPULSE_PORT': '0',
        'ANIMEPULSE_SITE_URL': 'http://127.0.0.1',
        'ANIMEPULSE_UPLOADS': 'uploads',
        'ADMIN_EMAILS': '',
        'ENABLE_GENERATION_PIPELINE': '0',
        'ENABLE_PUBLISH_SCHEDULER': '0',
        'GOOGLE_CLIENT_ID': '',
        'JWT_SECRET': 'disposable-public-cache-benchmark-only',
    })
    return env


def local_docker_socket(endpoint):
    if not re.fullmatch(r'(?:unix:///[^\s]+|npipe:////\./pipe/[\w.-]+)', endpoint):
        raise ValueError('Benchmark requires a local Docker socket (Unix socket or Windows named pipe)')
    return endpoint


def loopback_port(binding):
    match = re.fullmatch(r'127\.0\.0\.1:(\d{1,5})', binding.strip())
    if not match or not 1 <= int(match[1]) <= 65535:
        raise ValueError(f'Expected one published IPv4 loopback port, got {binding!r}')
    return int(match[1])


def validate_compose_config(config):
    api_ports = config['services']['api'].get('ports', [])
    if (len(api_ports) != 1 or api_ports[0].get('host_ip') != '127.0.0.1'
            or api_ports[0].get('target') != 3001 or str(api_ports[0].get('published')) != '0'):
        raise ValueError('Compose API must publish exactly one ephemeral IPv4 loopback port')
    project = config['name']
    for resource_type in ('volumes', 'networks'):
        for resource in config.get(resource_type, {}).values():
            if resource.get('external') or not resource['name'].startswith(project + '_'):
                raise ValueError(f'Compose {resource_type} must be owned by the disposable project')
    for service in ('api', 'migrate', 'db', 'redis-cache'):
        for mount in config['services'][service].get('volumes', []):
            if mount.get('type') != 'volume' or mount.get('source') not in config.get('volumes', {}):
                raise ValueError('Compose benchmark must not mount host or shared data')


def redis_counters(info):
    values = dict(line.split(':', 1) for line in info.splitlines() if ':' in line and not line.startswith('#'))

    def calls(command):
        # Redis omits commandstats until that command has executed.
        fields = dict(field.split('=', 1) for field in values.get('cmdstat_' + command, 'calls=0').split(','))
        return int(fields['calls'])

    return int(values['keyspace_hits']), int(values['keyspace_misses']), calls('get'), calls('setex')


def verify_phase(mode, n, postgres, redis):
    expected_pg = (n, 0 if mode == 'warm_redis' else n)
    expected_redis = {'warm_redis': (n, 0, n, 0), 'cold_redis': (0, n, n, n), 'redis_down': None}[mode]
    if postgres != expected_pg:
        raise ValueError(f'{mode}: PostgreSQL version/article query counts {postgres}, expected {expected_pg}')
    if redis != expected_redis:
        raise ValueError(f'{mode}: Redis hit/miss/GET/SETEX counts {redis}, expected {expected_redis}')


def validate_response(status, cache_control, body, baseline=None):
    if status != 200:
        raise ValueError(f'{ENDPOINT} returned HTTP {status}')
    if cache_control != 'no-store':
        raise ValueError(f'{ENDPOINT} did not return Cache-Control: no-store')
    if baseline is None:
        value = json.loads(body)
        expected = [f'cache-bench-{i:03}' for i in range(FIXTURE_ROWS, FIXTURE_ROWS - PAGE_SIZE, -1)]
        if not isinstance(value, dict) or value.get('success') is not True or not isinstance(value.get('articles'), list):
            raise ValueError(f'{ENDPOINT} did not return the expected benchmark fixture')
        slugs = [item.get('slug') for item in value['articles'] if isinstance(item, dict)]
        if len(value['articles']) != PAGE_SIZE or slugs != expected:
            raise ValueError(f'{ENDPOINT} did not return the expected benchmark fixture')
    elif body != baseline:
        raise ValueError(f'{ENDPOINT} response differed from the fixture baseline')
    return PAGE_SIZE


def latency_stats(milliseconds):
    ordered = sorted(milliseconds)
    return {'n': len(ordered), 'median_ms': median(ordered), 'p95_ms': ordered[ceil(0.95 * len(ordered)) - 1]}


class Sandbox:
    def __init__(self):
        self.env = isolated_environment(os.environ)
        self.project = 'animepulse-cache-bench-' + uuid4().hex
        self.context = self.run('context', 'show')
        local_docker_socket(self.run('context', 'inspect', self.context, '--format', '{{(index .Endpoints "docker").Host}}'))

    def run(self, *args, timeout=35):
        result = subprocess.run(['docker', *args], cwd=ROOT, env=self.env, capture_output=True,
                                text=True, encoding='utf-8', errors='replace', timeout=timeout)
        if result.returncode:
            raise RuntimeError(f'docker {" ".join(args[:5])} failed: {result.stderr.strip() or result.stdout.strip()}')
        return result.stdout.strip()

    def docker(self, *args, timeout=35):
        return self.run('--context', self.context, *args, timeout=timeout)

    def compose(self, *args, timeout=35):
        return self.docker('compose', '-f', 'compose.yaml', '-f', 'ops/compose.public-cache-benchmark.yaml',
                           '-p', self.project, *args, timeout=timeout)

    def sql(self, statement):
        return self.compose('exec', '-T', 'db', 'psql', '-XAt', '-v', 'ON_ERROR_STOP=1',
                            '-U', 'animepulse', '-d', 'animepulse', '-c', statement)

    def redis(self, *args):
        return self.compose('exec', '-T', 'redis-cache', 'redis-cli', '--raw', *args)

    def pg_counts(self):
        return tuple(map(int, self.sql(COUNTERS_SQL).split('|')))


def http_request(connection, baseline=None):
    start = perf_counter_ns()
    connection.request('GET', ENDPOINT)
    response = connection.getresponse()
    body = response.read()
    elapsed_ms = (perf_counter_ns() - start) / 1_000_000
    validate_response(response.status, response.getheader('Cache-Control'), body, baseline)
    return elapsed_ms, body


def delta(before, after):
    return tuple(end - start for start, end in zip(before, after))


def measure(sandbox, connection, baseline, key, mode, n):
    pg_before = sandbox.pg_counts()
    redis_before = None if mode == 'redis_down' else redis_counters(sandbox.redis('INFO', 'ALL'))
    timings = []
    for _ in range(n):
        if mode == 'cold_redis' and sandbox.redis('DEL', key) != '1':
            raise ValueError('Expected the exact versioned Redis key to exist before each cold sample')
        timings.append(http_request(connection, baseline)[0])
    pg = delta(pg_before, sandbox.pg_counts())
    redis = None if redis_before is None else delta(redis_before, redis_counters(sandbox.redis('INFO', 'ALL')))
    verify_phase(mode, n, pg, redis)
    return {
        **latency_stats(timings),
        'postgres': dict(zip(('version_queries', 'article_queries'), pg)),
        'redis': ({'state': 'stopped'} if redis is None else {
            'state': 'running', **dict(zip(('hits', 'misses', 'get_calls', 'setex_calls'), redis))
        }),
    }


def require_stopped_redis(sandbox, container):
    if sandbox.docker('inspect', '--format', '{{.State.Status}}', container) != 'exited':
        raise ValueError('Redis cache container is not stopped for fallback measurement')


def benchmark(n):
    sandbox = Sandbox()
    validate_compose_config(json.loads(sandbox.compose('config', '--format', 'json')))
    print(f'Using disposable Compose project {sandbox.project}', file=sys.stderr)
    try:
        sandbox.compose('up', '--no-build', '--pull', 'never', '--wait', '--wait-timeout', '120',
                        'api', 'redis-cache', timeout=135)
        port = loopback_port(sandbox.compose('port', 'api', '3001'))
        api_id = sandbox.compose('ps', '-q', 'api')
        image = sandbox.docker('inspect', '--format', '{{.Image}}', api_id)
        redis_id = sandbox.compose('ps', '-q', 'redis-cache')
        if sandbox.redis('PING') != 'PONG':
            raise ValueError('Dedicated Redis cache did not respond to PING')
        sandbox.sql(FIXTURE_SQL)
        version = UUID(sandbox.sql(VERSION_QUERY))
        key = f'animepulse:public:v1:{version}:{sha256(b"articles:default").hexdigest()}'

        connection = HTTPConnection('127.0.0.1', port, timeout=5)
        try:
            _, baseline = http_request(connection)
            if int(sandbox.redis('TTL', key)) <= 0:
                raise ValueError('Expected the initial request to populate its versioned Redis key')
            http_request(connection, baseline)  # Remove initial connection/route work from timing.
            modes = {}
            for mode in ('warm_redis', 'cold_redis'):
                print(f'Measuring {mode}: {n} HTTP requests', file=sys.stderr)
                modes[mode] = measure(sandbox, connection, baseline, key, mode, n)

            sandbox.compose('stop', '-t', '2', 'redis-cache')
            require_stopped_redis(sandbox, redis_id)
            http_request(connection, baseline)  # Check fallback readiness outside the sample window.
            print(f'Measuring redis_down: {n} HTTP requests', file=sys.stderr)
            modes['redis_down'] = measure(sandbox, connection, baseline, key, 'redis_down', n)
            require_stopped_redis(sandbox, redis_id)
        finally:
            connection.close()
        if sandbox.compose('ps', '-q', 'api') != api_id:
            raise ValueError('API container changed during the benchmark')
        return {
            'scope': 'loopback Docker Compose fixture only; no CDN or production traffic',
            'endpoint': ENDPOINT,
            'backend_image_id': image,
            'fixture_published_rows': FIXTURE_ROWS,
            'response': {'status': 200, 'cache_control': 'no-store', 'article_count': PAGE_SIZE,
                         'bytes': len(baseline), 'sha256': sha256(baseline).hexdigest()},
            'method': 'sequential HTTP request through full body read; nearest-rank p95; setup and probes excluded',
            'modes': modes,
        }
    finally:
        active_error = sys.exc_info()[0] is not None
        try:
            sandbox.compose('down', '--volumes', '--timeout', '3', timeout=90)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            if not active_error:
                raise
            print(f'Could not clean disposable project {sandbox.project}: {exc}', file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples', type=int, default=30, help='timed HTTP requests per mode (2-200; default 30)')
    args = parser.parse_args()
    if not 2 <= args.samples <= 200:
        parser.error('--samples must be between 2 and 200')
    try:
        print(json.dumps(benchmark(args.samples), indent=2))
    except (OSError, RuntimeError, ValueError, HTTPException, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f'Benchmark failed: {exc}\n')


if __name__ == '__main__':
    main()
