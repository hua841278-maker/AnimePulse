"""Best-effort progress for admin publication, never a publication receipt."""
import asyncio
import json
import logging
from functools import lru_cache
from os import getenv

from psycopg2 import Error as DatabaseError
from redis import Redis
from redis.asyncio import Redis as AsyncRedis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry

_STAGES = {'queued': 1, 'reviewing': 2, 'quality_gate': 3, 'published': 4, 'blocked': 4, 'failed': 4}
_TERMINAL = {'published', 'blocked', 'failed'}
_OPTIONS = {'socket_connect_timeout': 1, 'socket_timeout': 2, 'decode_responses': True}
_HEARTBEAT = 15
_STREAM_LIFETIME = 300
_RETAIN_SECONDS = 900
_LOG = logging.getLogger(__name__)


def _keys(job_id):
    return f'animepulse:publish-events:{job_id}', f'animepulse:publish-progress:{job_id}'


@lru_cache(maxsize=4)
def _redis(url):
    return Redis.from_url(url, socket_connect_timeout=0.25, socket_timeout=0.5,
                          retry=Retry(NoBackoff(), 0))


# One fixed position per phase; retries don't create duplicate or backward events.
# Write the replay record before notifying subscribers, in the same Redis operation.
_APPEND = """
local last = redis.call('XREVRANGE', KEYS[1], '+', '-', 'COUNT', 1)
local next_id = tonumber(ARGV[1])
if #last ~= 0 and tonumber(string.match(last[1][1], '^(%d+)-')) >= next_id then
    return 0
end
if #last == 0 and next_id > 1 then
    redis.call('XADD', KEYS[1], '1-0', 'phase', 'queued')
end
redis.call('XADD', KEYS[1], ARGV[1] .. '-0', 'phase', ARGV[2])
redis.call('EXPIRE', KEYS[1], ARGV[3])
redis.call('PUBLISH', KEYS[2], ARGV[1])
return 1
"""


def record(job_id, phase):
    url = getenv('PUBLISH_QUEUE_REDIS_URL')
    if not url or phase not in _STAGES:
        return
    try:
        _redis(url).eval(_APPEND, 2, *_keys(job_id), _STAGES[phase], phase, _RETAIN_SECONDS)
    except RedisError:
        _LOG.debug('Publish progress Redis unavailable')


class RedisFeed:
    def __init__(self, url, job_id):
        self.url = url
        self.key, self.channel = _keys(job_id)

    async def __aenter__(self):
        self.redis = AsyncRedis.from_url(self.url, **_OPTIONS)
        self.pubsub = self.redis.pubsub()
        try:
            await self.pubsub.subscribe(self.channel)
            # Confirm subscription before replay, so no update can fall between them.
            ack = await self.pubsub.get_message(timeout=2)
            if not ack or ack['type'] != 'subscribe':
                raise RedisError('Progress subscription unavailable')
        except BaseException:
            await self.__aexit__()
            raise
        return self

    async def __aexit__(self, *_):
        try:
            await self.pubsub.aclose()
        finally:
            await self.redis.aclose()

    async def replay(self, cursor):
        rows = await self.redis.xrange(self.key, min=f'({cursor}-0', count=4)
        return [(int(key.split('-', 1)[0]), row.get('phase')) for key, row in rows]

    async def wait(self, timeout):
        return bool(await self.pubsub.get_message(timeout=timeout, ignore_subscribe_messages=True))


def frame(event_id, payload):
    return f'id: {event_id}\nevent: progress\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n'


async def event_stream(redis_url, job_id, cursor, initial, read_status):
    """Replay recent phases, using PostgreSQL/RQ status for the authoritative result."""
    if cursor >= 4:
        return
    current = initial
    clock = asyncio.get_running_loop().time
    deadline = clock() + _STREAM_LIFETIME
    if cursor == 0:
        cursor = 1
        yield frame(1, {'state': 'queued', 'phase': 'queued'})
    try:
        async with RedisFeed(redis_url, job_id) as feed:
            while clock() < deadline:
                for event_id, phase in await feed.replay(cursor):
                    if event_id <= cursor or _STAGES.get(phase) != event_id:
                        continue
                    if phase in _TERMINAL:
                        # A notification without a receipt is never proof of publication.
                        continue
                    cursor = event_id
                    yield frame(cursor, {'state': 'running', 'phase': phase})

                if current['state'] not in _TERMINAL:
                    current = await asyncio.to_thread(read_status, job_id) or current
                if current['state'] in _TERMINAL:
                    yield frame(4, {**current, 'phase': current['state']})
                    return
                remaining = deadline - clock()
                if remaining <= 0:
                    return
                if not await feed.wait(min(_HEARTBEAT, remaining)):
                    yield ': heartbeat\n\n'
    except (RedisError, DatabaseError):
        if current['state'] in _TERMINAL:
            yield frame(4, {**current, 'phase': current['state']})
        # Otherwise close the stream; the existing status endpoint remains usable.
