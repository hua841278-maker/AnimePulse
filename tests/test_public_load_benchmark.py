import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ops/benchmarks'))


def test_parse_k6_metrics_requires_all_read_paths():
    from run_public_load import parse_metrics

    row = {'p50_ms': 4.1, 'p95_ms': 7.2, 'rps': 21.4, 'requests': 100, 'failed_checks': 0}
    metrics = {**row, 'paths': {path: row for path in ('list', 'detail', 'search', 'sitemap')}}
    assert parse_metrics('runner output\nANIMEPULSE_LOAD=' + json.dumps(metrics)) == metrics
    del metrics['paths']['sitemap']
    with pytest.raises(ValueError, match='read paths'):
        parse_metrics('ANIMEPULSE_LOAD=' + json.dumps(metrics))


def test_cache_rate_does_not_invent_values_when_there_are_no_requests():
    from run_public_load import cache_result

    assert cache_result((1, 3), (9, 5)) == {'hits': 8, 'misses': 2, 'hit_rate': 0.8}
    assert cache_result((1, 3), (1, 3))['hit_rate'] is None
    assert cache_result(None, None) == {'hits': None, 'misses': None, 'hit_rate': None}


def test_load_failures_are_retained_instead_of_discarding_the_run():
    from run_public_load import parse_metrics

    row = {'p50_ms': 4.1, 'p95_ms': 5000, 'rps': 21.4, 'requests': 100, 'failed_checks': 4}
    metrics = {**row, 'paths': {path: row for path in ('list', 'detail', 'search', 'sitemap')}}
    assert parse_metrics('ANIMEPULSE_LOAD=' + json.dumps(metrics))['failed_checks'] == 4
