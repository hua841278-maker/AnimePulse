"""Run three repeatable k6 modes against a dedicated local Compose fixture."""
import argparse
from copy import deepcopy
import json
from math import isfinite
from pathlib import Path
import platform
import subprocess
import sys
from urllib.request import build_opener, ProxyHandler
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmark_public_cache import (ROOT, Sandbox, loopback_port, redis_counters,
                                    require_stopped_redis, validate_compose_config)

PATHS = {'list', 'detail', 'search', 'sitemap'}
K6_IMAGE = 'grafana/k6:0.57.0'
APP_IMAGE = 'animepulse-public-load:local'
BASE = ('-f', 'compose.yaml', '-f', 'ops/compose.public-cache-benchmark.yaml',
        '-f', 'ops/benchmarks/compose.public-load.yaml')


class LoadSandbox(Sandbox):
    def __init__(self):
        super().__init__()
        self.project = 'animepulse-load-bench-' + uuid4().hex
        self.env['ANIMEPULSE_BENCH_DISABLE_CACHE'] = '0'

    def compose(self, *args, timeout=35):
        return self.docker('compose', *BASE, '-p', self.project, *args, timeout=timeout)


def validate_sandbox(config):
    safe = deepcopy(config)
    for service, file in [('api', 'public_load_api.py'), ('k6', 'public_read_load.js')]:
        mounts = safe['services'][service].get('volumes', [])
        allowed = [m for m in mounts if m['type'] == 'bind' and m.get('read_only') is True
                   and Path(m['source']).resolve() == ROOT / 'ops/benchmarks' / file
                   and m['target'] == f'/bench/{file}']
        if len(allowed) != 1 or (service == 'k6' and len(mounts) != 1):
            raise ValueError(f'Expected only the benchmark fixture bind in {service}')
        safe['services'][service]['volumes'] = [mount for mount in mounts if mount not in allowed]
    validate_compose_config(safe)
    for name, image in [('api', APP_IMAGE), ('migrate', APP_IMAGE), ('k6', K6_IMAGE)]:
        if safe['services'][name]['image'] != image:
            raise ValueError(f'Unexpected image for {name}')


def parse_metrics(stdout):
    rows = [part.split('=', 1)[1] for part in stdout.splitlines() if part.startswith('ANIMEPULSE_LOAD=')]
    if len(rows) != 1:
        raise ValueError('Missing k6 JSON summary')
    result = json.loads(rows[0])
    if set(result.get('paths', {})) != PATHS:
        raise ValueError('Summary must cover all four read paths')
    for row in [result, *result['paths'].values()]:
        if row['requests'] <= 0 or any(not isfinite(row[k]) or row[k] < 0 for k in ('p50_ms', 'p95_ms')):
            raise ValueError('invalid k6 measurements')
    if result['rps'] <= 0 or not 0 <= result['failed_checks'] <= result['requests']:
        raise ValueError('invalid k6 request counts')
    return result


def cache_result(before, after):
    if before is None or after is None:
        return {'hits': None, 'misses': None, 'hit_rate': None}
    hits, misses = (a - b for b, a in zip(before, after))
    if hits < 0 or misses < 0:
        raise ValueError('Redis statistics reset during measurement')
    return {'hits': hits, 'misses': misses, 'hit_rate': hits / (hits + misses) if hits + misses else None}


def seed_sql(rows):
    return f"""
INSERT INTO articles (slug, title, content, excerpt, category, status, author, date, read_time, cover_image,
                      meta_description, translations, published_at)
SELECT 'load-bench-' || lpad(i::text, 5, '0'),
       '合成动漫资讯 ' || i, '<p>' || repeat('用于本地压测的合成正文，非线上新闻。', 95) || '</p>',
       '合成资讯压测摘要', 'News', 'published', 'Benchmark fixture',
       DATE '2023-01-01' + i % 365, 3, '/benchmark-fixture.webp',
       repeat('只用于本地可复现性能测量的动漫资讯测试数据。', 5),
       jsonb_build_object('en', jsonb_build_object(
           'title', (CASE WHEN i % 20 = 0 THEN 'Winter premiere' ELSE 'Fictional anime benchmark' END) || ' ' || i,
           'excerpt', 'Synthetic anime benchmark content for local repeatable workloads.',
           'meta_description', repeat('Synthetic animation release data for local tests. ', 3),
           'html_content', '<p>' || repeat('Synthetic anime article body for local performance tests. ', 75) || '</p>',
           'seo_reviewed', true)),
       TIMESTAMPTZ '2024-01-01T00:00:00Z' + make_interval(days => i % 365)
FROM generate_series(1, {rows}) AS i;
ANALYZE articles;
"""


def warm(port):
    opener = build_opener(ProxyHandler({}))
    paths = ['/api/articles', '/api/search?q=winter%20premiere&lang=en&limit=12', '/sitemap.xml']
    paths.extend(f'/api/articles/load-bench-{i:05}' for i in range(1, 21))
    for path in paths:
        with opener.open(f'http://127.0.0.1:{port}{path}', timeout=5) as response:
            if response.status != 200 or not response.read():
                raise ValueError(f'Warmup failed: {path}')


def benchmark(rows, vus, seconds, rebuild=False):
    sandbox = LoadSandbox()
    validate_sandbox(json.loads(sandbox.compose('config', '--format', 'json')))
    if rebuild:
        sandbox.compose('build', 'api', timeout=600)
    for image in (APP_IMAGE, K6_IMAGE, 'postgres:16-alpine', 'redis:7-alpine'):
        sandbox.docker('image', 'inspect', image, '--format', '{{.Id}}')
    print(f'Using disposable Compose project {sandbox.project}', file=sys.stderr)
    try:
        sandbox.compose('up', '--no-build', '--pull', 'never', '--wait', 'api', 'redis-cache', timeout=90)
        def api_image():
            return sandbox.docker('inspect', '--format', '{{.Image}}', sandbox.compose('ps', '-q', 'api'))

        image = api_image()
        sandbox.sql(seed_sql(rows))
        redis = sandbox.compose('ps', '-q', 'redis-cache')
        modes = {}
        for mode in ('cache_on', 'redis_down', 'cache_off'):
            if mode == 'redis_down':
                sandbox.compose('stop', '-t', '2', 'redis-cache')
                require_stopped_redis(sandbox, redis)
            elif mode == 'cache_off':
                sandbox.env['ANIMEPULSE_BENCH_DISABLE_CACHE'] = '1'
                sandbox.compose('start', 'redis-cache')
                sandbox.compose('up', '--no-build', '--pull', 'never', '--no-deps',
                                '--wait', 'api', timeout=45)
            if api_image() != image:
                raise ValueError('API image changed during the test')
            port = loopback_port(sandbox.compose('port', 'api', '3001'))
            warm(port)
            before = None if mode == 'redis_down' else redis_counters(sandbox.redis('INFO', 'ALL'))[:2]
            print(f'Measuring {mode}: {vus} VUs for {seconds}s', file=sys.stderr)
            summary = parse_metrics(sandbox.compose(
                'run', '--rm', '--pull', 'never', '--no-deps', '-T', 'k6', 'run', '--quiet',
                '-e', f'LOAD_VUS={vus}', '-e', f'LOAD_SECONDS={seconds}', '/bench/public_read_load.js',
                timeout=seconds + 30))
            after = None if before is None else redis_counters(sandbox.redis('INFO', 'ALL'))[:2]
            summary['redis'] = cache_result(before, after)
            if mode == 'cache_on' and not summary['redis']['hits']:
                raise ValueError('Cache-on workload did not hit Redis')
            if mode == 'cache_off' and (summary['redis']['hits'] or summary['redis']['misses']):
                raise ValueError('Cache-off workload accessed Redis')
            if mode == 'redis_down':
                require_stopped_redis(sandbox, redis)
            modes[mode] = summary
        return {
            'environment': {'host': platform.platform(), 'docker': sandbox.docker(
                'info', '--format', '{{.OperatingSystem}}; {{.NCPU}} vCPU; {{.MemTotal}} bytes RAM')},
            'backend_image': image,
            'k6_image': K6_IMAGE,
            'fixture_articles': rows, 'virtual_users': vus, 'duration_seconds': seconds,
            'modes': modes,
        }
    finally:
        active_error = sys.exc_info()[0] is not None
        try:
            sandbox.compose('down', '--volumes', '--timeout', '3', timeout=55)
        except Exception as error:
            if not active_error:
                raise
            print(f'Could not clean benchmark fixture: {error}', file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows', type=int, default=1000)
    parser.add_argument('--vus', type=int, default=4)
    parser.add_argument('--seconds', type=int, default=15)
    parser.add_argument('--build', action='store_true', help='Build the dedicated backend image first')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if not (1000 <= args.rows <= 10000 and 1 <= args.vus <= 20 and 5 <= args.seconds <= 90):
        parser.error('use 1000–10000 rows, 1–20 VUs, and 5–90 seconds per mode')
    try:
        result = json.dumps(benchmark(args.rows, args.vus, args.seconds, args.build), ensure_ascii=False, indent=2) + '\n'
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f'Load benchmark failed: {error}\n')
    if args.output:
        args.output.write_text(result, encoding='utf-8')
    else:
        print(result, end='')


if __name__ == '__main__':
    main()
