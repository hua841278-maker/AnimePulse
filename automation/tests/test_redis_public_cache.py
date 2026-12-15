import importlib
import threading
import time

from redis.exceptions import ConnectionError


def test_cache_misses_again_after_content_version_changes(monkeypatch):
    cache = importlib.import_module('public_cache')
    values = {}
    version = [1]

    class Redis:
        def get(self, key):
            return values.get(key)

        def setex(self, key, ttl, value):
            values[key] = value

    monkeypatch.setattr(cache, 'redis_client', lambda url: Redis())
    monkeypatch.setattr(cache, 'read_version', lambda: version[0])
    monkeypatch.setenv('PUBLIC_CACHE_REDIS_URL', 'redis://test')
    assert cache.cached('sitemap.xml', 60, lambda: 'old') == 'old'
    assert cache.cached('sitemap.xml', 60, lambda: 'unexpected') == 'old'
    version[0] += 1
    assert cache.cached('sitemap.xml', 60, lambda: 'new') == 'new'


def test_cache_outage_queries_the_database_once(monkeypatch):
    cache = importlib.import_module('public_cache')
    calls = []

    class Redis:
        def get(self, key):
            raise ConnectionError('redis offline')

    monkeypatch.setattr(cache, 'redis_client', lambda url: Redis())
    monkeypatch.setattr(cache, 'read_version', lambda: 1)
    monkeypatch.setenv('PUBLIC_CACHE_REDIS_URL', 'redis://test')

    def load():
        calls.append('database')
        return ['article']

    assert cache.cached('articles', 60, load) == ['article']
    assert calls == ['database']



def _fake_redis(values):
    class Redis:
        def get(self, key):
            return values.get(key)

        def setex(self, key, ttl, value):
            values[key] = value
    return Redis()


def test_concurrent_misses_run_the_loader_once(monkeypatch):
    cache = importlib.import_module('public_cache')
    values = {}
    monkeypatch.setattr(cache, 'redis_client', lambda url: _fake_redis(values))
    monkeypatch.setattr(cache, 'read_version', lambda: 1)
    monkeypatch.setenv('PUBLIC_CACHE_REDIS_URL', 'redis://test')
    calls = []

    def load():
        calls.append(1)
        time.sleep(0.1)
        return 'sitemap'

    results = []
    threads = [threading.Thread(target=lambda: results.append(cache.cached('sitemap.xml', 60, load)))
               for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == ['sitemap'] * 8
    assert len(calls) == 1


def test_version_ttl_skips_database_reads_until_expiry(monkeypatch):
    cache = importlib.import_module('public_cache')
    values = {}
    reads = []
    monkeypatch.setattr(cache, 'redis_client', lambda url: _fake_redis(values))
    monkeypatch.setattr(cache, 'read_version', lambda: reads.append(1) or 1)
    monkeypatch.setenv('PUBLIC_CACHE_REDIS_URL', 'redis://test')
    monkeypatch.setenv('PUBLIC_CACHE_VERSION_TTL', '30')
    cache.reset_version_cache()
    try:
        for _ in range(5):
            cache.cached('articles', 60, lambda: ['a'])
        assert len(reads) == 1
    finally:
        cache.reset_version_cache()


def test_version_ttl_defaults_to_one_read_per_request(monkeypatch):
    cache = importlib.import_module('public_cache')
    reads = []
    monkeypatch.setattr(cache, 'redis_client', lambda url: _fake_redis({}))
    monkeypatch.setattr(cache, 'read_version', lambda: reads.append(1) or 1)
    monkeypatch.setenv('PUBLIC_CACHE_REDIS_URL', 'redis://test')
    monkeypatch.delenv('PUBLIC_CACHE_VERSION_TTL', raising=False)
    for _ in range(3):
        cache.cached('articles', 60, lambda: ['a'])
    assert len(reads) == 3


def test_per_article_slug_version_isolates_sibling_article_caches(monkeypatch):
    cache = importlib.import_module('public_cache')
    values = {}
    row_versions = {'naruto': 'v-naruto-1', 'bleach': 'v-bleach-1'}
    monkeypatch.setattr(cache, 'redis_client', lambda url: _fake_redis(values))
    monkeypatch.setattr(cache, 'read_version', lambda: 'v-global-1')
    monkeypatch.setattr(cache, 'read_article_version', lambda slug: row_versions[slug])
    monkeypatch.setenv('PUBLIC_CACHE_REDIS_URL', 'redis://test')
    monkeypatch.delenv('PUBLIC_CACHE_VERSION_TTL', raising=False)
    cache.reset_version_cache()

    naruto_loads, bleach_loads = [], []
    assert cache.cached('article:naruto', 60, lambda: naruto_loads.append(1) or {'title': 'N1'}, slug='naruto') == {'title': 'N1'}
    assert cache.cached('article:bleach', 60, lambda: bleach_loads.append(1) or {'title': 'B1'}, slug='bleach') == {'title': 'B1'}
    assert len(naruto_loads) == 1 and len(bleach_loads) == 1

    # Editing naruto bumps only naruto's row version; bleach remains a warm Redis hit.
    row_versions['naruto'] = 'v-naruto-2'
    assert cache.cached('article:naruto', 60, lambda: naruto_loads.append(1) or {'title': 'N2'}, slug='naruto') == {'title': 'N2'}
    assert cache.cached('article:bleach', 60, lambda: bleach_loads.append(1) or {'title': 'B2'}, slug='bleach') == {'title': 'B1'}
    assert len(naruto_loads) == 2
    assert len(bleach_loads) == 1


def test_cross_process_distributed_lock_waits_for_peer_fill_instead_of_stampeding(monkeypatch):
    cache = importlib.import_module('public_cache')
    values = {}
    locks = {}
    state_lock = threading.Lock()

    class SharedRedis:
        def get(self, key):
            with state_lock:
                return values.get(key)

        def setex(self, key, ttl, value):
            with state_lock:
                values[key] = value

        def set(self, key, value, nx=False, px=None):
            with state_lock:
                if nx and key in locks:
                    return False
                locks[key] = value
                return True

        def delete(self, key):
            with state_lock:
                locks.pop(key, None)

    shared = SharedRedis()
    # Pre-hold the distributed lock as if Process A is currently computing sitemap.xml
    from hashlib import sha256
    digest = sha256(b'sitemap.xml').hexdigest()
    lock_key = f'animepulse:public:lock:v1:{digest}'
    cache_key = f'animepulse:public:v1:v1:{digest}'
    shared.set(lock_key, 'peer-process-token', nx=True, px=10000)

    monkeypatch.setattr(cache, 'redis_client', lambda url: shared)
    monkeypatch.setattr(cache, 'read_version', lambda: 'v1')
    monkeypatch.setenv('PUBLIC_CACHE_REDIS_URL', 'redis://test')

    def peer_writer():
        time.sleep(0.05)
        shared.setex(cache_key, 60, '"peer-sitemap"')
        shared.delete(lock_key)

    writer = threading.Thread(target=peer_writer)
    writer.start()
    follower_loads = []
    result = cache.cached('sitemap.xml', 60, lambda: follower_loads.append(1) or 'local-recompute')
    writer.join()
    assert result == 'peer-sitemap'
    assert follower_loads == []
