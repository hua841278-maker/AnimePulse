"""Cache public responses in Redis using the committed PostgreSQL content version."""
import copy
import json
import os
import threading
import time
from functools import lru_cache
from hashlib import sha256
from uuid import uuid4

from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry


@lru_cache(maxsize=4)
def redis_client(url):
    return Redis.from_url(url, socket_connect_timeout=0.25, socket_timeout=0.25,
                          retry=Retry(NoBackoff(), 0))


def read_version():
    from database import get_connection, release_connection

    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT version::text FROM public_content_version WHERE singleton')
            return cursor.fetchone()[0]
    finally:
        release_connection(connection)


_VERSION_LOCK = threading.Lock()
_version_cache = {}
_MAX_VERSION_CACHE_ENTRIES = 2048
_INFLIGHT_LOCK = threading.Lock()
_inflight = {}
_LOCK_TTL_MS = 10000
_LOCK_POLL_SECONDS = 0.02


def reset_version_cache():
    with _VERSION_LOCK:
        _version_cache.clear()


def read_article_version(slug):
    """Per-article row version so updating one article leaves sibling caches warm."""
    from database import get_connection, release_connection

    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT version::text FROM article_content_versions WHERE slug = %s',
                (slug,),
            )
            row = cursor.fetchone()
            if row is not None:
                return row[0]
            cursor.execute('SELECT version::text FROM public_content_version WHERE singleton')
            return f'missing:{cursor.fetchone()[0]}'
    except Exception:
        return read_version()
    finally:
        release_connection(connection)


def current_version(slug=None):
    """Content version, scoped by article slug when provided and optionally memoised.

    PUBLIC_CACHE_VERSION_TTL (seconds, default 0) keeps the original behaviour:
    one single-row PostgreSQL read per request and immediate cross-process
    invalidation. A positive value removes that read from the hot path at the
    cost of serving content at most that many seconds stale after a write.
    """
    try:
        window = float(os.getenv('PUBLIC_CACHE_VERSION_TTL', '0'))
    except ValueError:
        window = 0.0
    reader = (lambda: read_version()) if slug is None else (lambda: read_article_version(slug))
    if window <= 0:
        return reader()
    scope = '__global__' if slug is None else f'slug:{slug}'
    now = time.monotonic()
    with _VERSION_LOCK:
        entry = _version_cache.get(scope)
        if entry is not None and now < entry[1]:
            return entry[0]
    value = reader()
    with _VERSION_LOCK:
        if len(_version_cache) >= _MAX_VERSION_CACHE_ENTRIES:
            expired = [k for k, (_, exp) in _version_cache.items() if exp <= now]
            for k in expired or [next(iter(_version_cache))]:
                _version_cache.pop(k, None)
        _version_cache[scope] = (value, now + window)
    return value


def _lookup(client, key):
    hit = client.get(key)
    return None if hit is None else json.loads(hit)


def _try_acquire_distributed_lock(client, lock_key):
    setter = getattr(client, 'set', None)
    if not callable(setter):
        return True, None, 0.0
    token = uuid4().hex
    started = time.monotonic()
    try:
        acquired = bool(setter(lock_key, token, nx=True, px=_LOCK_TTL_MS))
        return acquired, (token if acquired else None), started
    except RedisError:
        return True, None, started


def _release_distributed_lock(client, lock_key, token, started):
    if token is None:
        return
    deleter = getattr(client, 'delete', None)
    # Only delete while safely inside our own lease window so an expired leader
    # never deletes a newer holder's lock without issuing a Redis GET read.
    if callable(deleter) and (time.monotonic() - started) * 1000 < _LOCK_TTL_MS * 0.8:
        try:
            deleter(lock_key)
        except RedisError:
            pass


def _wait_for_peer_fill(client, key, wait_seconds):
    deadline = time.monotonic() + wait_seconds
    delay = _LOCK_POLL_SECONDS
    while time.monotonic() < deadline:
        time.sleep(min(delay, max(0.0, deadline - time.monotonic())))
        try:
            hit = _lookup(client, key)
            if hit is not None:
                return True, hit
        except (RedisError, ValueError, UnicodeError):
            return False, None
        delay = min(delay * 1.5, 0.1)
    return False, None


def cached(resource, ttl, load, *, slug=None):
    if ttl <= 0:
        return load()
    client = redis_client(os.environ['PUBLIC_CACHE_REDIS_URL'])
    version = current_version(slug=slug)
    digest = sha256(resource.encode()).hexdigest()
    key = f'animepulse:public:v1:{version}:{digest}'
    try:
        hit = _lookup(client, key)
        if hit is not None:
            return hit
    except (RedisError, ValueError, UnicodeError):
        return load()

    with _INFLIGHT_LOCK:
        flight = _inflight.get(key)
        if flight is None:
            flight = {'event': threading.Event(), 'ok': False, 'value': None}
            _inflight[key] = flight
            leader = True
        else:
            leader = False

    if not leader:
        flight['event'].wait(timeout=_LOCK_TTL_MS / 1000.0)
        if flight['ok']:
            return copy.deepcopy(flight['value'])
        return load()

    lock_key = f'animepulse:public:lock:{version}:{digest}'
    token = None
    started = 0.0
    try:
        acquired, token, started = _try_acquire_distributed_lock(client, lock_key)
        if not acquired:
            filled, peer_value = _wait_for_peer_fill(client, key, min(2.0, _LOCK_TTL_MS / 1000.0))
            if filled:
                flight['value'] = peer_value
                flight['ok'] = True
                return copy.deepcopy(peer_value)
        value = load()
        if value is not None:
            try:
                client.setex(key, ttl, json.dumps(value, ensure_ascii=False))
            except (RedisError, ValueError, TypeError):
                pass
        flight['value'] = value
        flight['ok'] = True
        return value
    finally:
        _release_distributed_lock(client, lock_key, token, started)
        with _INFLIGHT_LOCK:
            _inflight.pop(key, None)
            flight['event'].set()



def migrate(cursor):
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS public_content_version (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            version uuid NOT NULL DEFAULT gen_random_uuid()
        );
        INSERT INTO public_content_version (singleton) VALUES (true) ON CONFLICT DO NOTHING;

        CREATE OR REPLACE FUNCTION bump_public_content_version()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE public_content_version SET version = gen_random_uuid() WHERE singleton;
            RETURN NULL;
        END;
        $$;

        DROP TRIGGER IF EXISTS articles_public_content_version ON articles;
        CREATE TRIGGER articles_public_content_version
        AFTER INSERT OR DELETE OR TRUNCATE OR UPDATE OF
            slug, title, content, excerpt, category, status, author, cover_image, date,
            read_time, meta_description, keywords, translations, schema_data, updated_at, published_at
        ON articles FOR EACH STATEMENT EXECUTE FUNCTION bump_public_content_version();

        DROP TRIGGER IF EXISTS anime_public_content_version ON anime_series;
        CREATE TRIGGER anime_public_content_version
        AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON anime_series
        FOR EACH STATEMENT EXECUTE FUNCTION bump_public_content_version();

        CREATE TABLE IF NOT EXISTS article_content_versions (
            slug text PRIMARY KEY,
            version uuid NOT NULL DEFAULT gen_random_uuid()
        );
        INSERT INTO article_content_versions (slug)
        SELECT slug FROM articles WHERE slug IS NOT NULL
        ON CONFLICT (slug) DO NOTHING;

        CREATE OR REPLACE FUNCTION bump_article_content_version()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                DELETE FROM article_content_versions WHERE slug = OLD.slug;
                RETURN OLD;
            END IF;
            IF TG_OP = 'UPDATE' AND OLD.slug IS DISTINCT FROM NEW.slug THEN
                DELETE FROM article_content_versions WHERE slug = OLD.slug;
            END IF;
            IF NEW.slug IS NOT NULL THEN
                INSERT INTO article_content_versions (slug, version)
                VALUES (NEW.slug, gen_random_uuid())
                ON CONFLICT (slug) DO UPDATE SET version = gen_random_uuid();
            END IF;
            RETURN NEW;
        END;
        $$;

        CREATE OR REPLACE FUNCTION clear_article_content_versions()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            DELETE FROM article_content_versions;
            RETURN NULL;
        END;
        $$;

        DROP TRIGGER IF EXISTS articles_row_content_version ON articles;
        CREATE TRIGGER articles_row_content_version
        AFTER INSERT OR DELETE OR UPDATE OF
            slug, title, content, excerpt, category, status, author, cover_image, date,
            read_time, meta_description, keywords, translations, schema_data, updated_at, published_at
        ON articles FOR EACH ROW EXECUTE FUNCTION bump_article_content_version();

        DROP TRIGGER IF EXISTS articles_truncate_content_version ON articles;
        CREATE TRIGGER articles_truncate_content_version
        AFTER TRUNCATE ON articles
        FOR EACH STATEMENT EXECUTE FUNCTION clear_article_content_versions();
    ''')
