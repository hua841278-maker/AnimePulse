"""Bounded operational observations, not trusted audit evidence. Default: no DB.

The caller owns trace boundaries. A missing terminal event stays incomplete;
this module never repairs traces or changes editorial receipts/budgets.
"""
import json
import logging
import math
import os
import queue
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4


EVENT_COLUMNS = ('event_id', 'run_id', 'span_id', 'parent_span_id', 'event_type',
                 'stage', 'status', 'created_at', 'duration_ms', 'payload')
_FIELDS = frozenset('candidate_id research_run_id audit_id slug article_fingerprint '
    'decision verdict prompt_version prompt_hash skill_versions skill_load_mode '
    'subagents re_review_dimensions harness_version model_name tool_name arguments '
    'result_status result_chars result_hash observation_id scope attempt token_log_id '
    'prompt_tokens completion_tokens total_tokens cached_tokens failure_category phase '
    'source_kind'.split())
_TOKENS = frozenset(('prompt_tokens', 'completion_tokens', 'total_tokens', 'cached_tokens'))
_SECRETS = re.compile(r'sk-[\w-]+|bearer\b|password|passwd|(?:postgres(?:ql)?|mysql)://|'
                      r'\bdsn\b|(?:api[_-]?key|secret|token)\s*[:=]', re.I)
# Apostrophes are legal userinfo: consume them before stripping credentials.
_URL = re.compile(r'https?://[^\s<>"]+', re.I)
_root = ContextVar('harness_trace_root', default=None)
_parent = ContextVar('harness_trace_parent', default=None)
_log = logging.getLogger(__name__)
_writes = queue.Queue(maxsize=128)
_writer_lock = threading.Lock()
_writer = None


def _warning(error):
    # No exception text, traceback, DSN or provider payload in diagnostics.
    try:
        _log.warning('harness trace unavailable (%s)', _label(type(error).__name__))
    except BaseException:
        pass  # A broken logging handler must not affect business/cancellation.


def _label(value):
    return re.sub(r'[^a-zA-Z0-9_.:-]', '_', value[:80]) if isinstance(value, str) else 'unknown'


def _url(value):
    parts = urlsplit(value)
    host = parts.hostname
    if parts.scheme.lower() not in ('http', 'https') or not host:
        raise ValueError('invalid trace URL')
    host = '[' + host + ']' if ':' in host else host
    port = ':' + str(parts.port) if parts.port else ''
    return urlunsplit((parts.scheme, host + port, parts.path, '', ''))


def _scalar(value):
    if isinstance(value, str):
        # Inspect before truncating; never stringify arbitrary provider objects.
        try:
            value = _URL.sub(lambda match: _url(match.group(0)), value[:8192])
        except ValueError:
            return None  # Never retain a sensitive tail from a malformed URL.
        return None if _SECRETS.search(value) else value[:512]
    if value is None or type(value) is bool:
        return value
    if type(value) in (int, float) and math.isfinite(value) and abs(value) <= 10**18:
        return value
    return None


def _payload(metadata):
    result = {'schema_version': 1}
    for key in _FIELDS.intersection(metadata):
        value = metadata[key]
        if key == 'arguments':
            if isinstance(value, dict):
                arguments = {}
                for name in ('query', 'url', 'topic', 'slug', 'skill'):
                    if name in value and isinstance(value[name], str):
                        try:
                            clean = _scalar(_url(value[name]) if name == 'url' else value[name])
                        except ValueError:
                            clean = None
                        if clean is not None:
                            arguments[name] = clean
                result[key] = arguments
        elif key in _TOKENS:
            result[key] = value if type(value) is int and 0 <= value <= 10**18 else None
        else:
            clean = _scalar(value)
            if clean is not None or value is None:
                result[key] = clean
    return result


class Span:
    """Program-owned identities; update accepts only bounded allowed metadata."""
    def __init__(self, run_id, parent_span_id, stage, kind, sink, root=None):
        self._run_id, self._span_id = run_id, str(uuid4())
        self._parent_span_id = parent_span_id
        self._stage, self._kind, self._sink = _label(stage), _label(kind), sink
        self._metadata = {'schema_version': 1}
        self._started = time.monotonic()
        self._root = root
        self._closed = False
        # Serialize child delivery with root termination, including copied threads.
        self._lock = root._lock if root is not None else threading.RLock()

    @property
    def run_id(self):
        return self._run_id

    @property
    def span_id(self):
        return self._span_id

    @property
    def parent_span_id(self):
        return self._parent_span_id

    def update(self, **metadata):
        try:
            with self._lock:
                if not self._closed and not (self._root is not None and self._root._closed):
                    self._metadata.update(_payload(metadata))
        except BaseException as error:
            _warning(error)
        return self

    def _finish(self, phase, status):
        with self._lock:
            self._closed = True
            self._emit(phase, status)

    def _emit(self, phase, status):
        with self._lock:
            if self._sink is None or (self._root is not None and self._root._closed):
                return
            event = dict(event_id=str(uuid4()), run_id=self.run_id, span_id=self.span_id,
                parent_span_id=self.parent_span_id, event_type=self._kind + '_' + phase,
                stage=self._stage, status=status, created_at=datetime.now(timezone.utc).isoformat(),
                duration_ms=None if phase == 'start' else round((time.monotonic()-self._started)*1000, 3),
                payload=dict(self._metadata))
            try:
                self._sink(event)
            except BaseException as error:
                _warning(error)


@contextmanager
def _lifecycle(span):
    token = _parent.set(span)
    span._emit('start', 'running')
    try:
        yield span
    except BaseException as error:
        status = 'error' if isinstance(error, Exception) else 'cancelled'
        span.update(failure_category=_label(type(error).__name__))
        span._finish('error', status)
        raise
    else:
        span._finish('end', 'ok')
    finally:
        _parent.reset(token)


@contextmanager
def trace_run(kind='manual', run_id=None, sink=None):
    """Reuse an existing root, otherwise inherit only the scheduled run identity."""
    existing = _root.get()
    if existing is not None:
        yield existing
        return
    if run_id is None:
        from editorial_runtime import current_run
        scheduled = current_run()
        run_id = scheduled['run_id'] if scheduled else _label(kind) + ':' + str(uuid4())
        if scheduled:
            kind = scheduled.get('kind', kind)
    if sink is None and os.getenv('ANIME_AGENT_TRACE_ENABLED') == '1':
        sink = PostgresSink()
    root = Span(run_id, None, kind, 'run', sink).update(source_kind=kind)
    token = _root.set(root)
    try:
        with _lifecycle(root):
            yield root
    finally:
        _root.reset(token)


@contextmanager
def trace_span(stage, kind='stage', **metadata):
    """Observe one operation; without a root this is a no-op context."""
    root, parent = _root.get(), _parent.get()
    if root is not None and root._closed:
        root = None  # A copied worker context cannot reopen a finished run.
    span = Span(root.run_id if root else None, parent.span_id if parent else None,
                stage, kind, root._sink if root else None, root=root).update(**metadata)
    if root is None:
        try:
            yield span
        finally:
            span._closed = True
        return
    with _lifecycle(span):
        yield span


def connect(database_url=None, readonly=False):
    """Explicit short DB access only. Driver import is deliberately deferred."""
    import psycopg2
    dsn = os.getenv('DATABASE_URL') if database_url is None else database_url
    if not dsn:
        raise ValueError('DATABASE_URL is required for trace database access')
    options = '-c statement_timeout=1000 -c lock_timeout=1000'
    if readonly:
        options += ' -c default_transaction_read_only=on'
    return psycopg2.connect(dsn, connect_timeout=2, options=options)


def _write_events():
    while True:
        sink, state, event = _writes.get()
        try:
            with sink._condition:
                skip = state['failed'] or sink._disabled
            if not skip:
                sink._insert(event)
        except BaseException as error:
            with sink._condition:
                state['failed'] = True
            _warning(error)
        finally:
            with sink._condition:
                state['pending'] -= 1
                if event['event_type'] in ('run_end', 'run_error') and not state['failed'] and not state['pending']:
                    sink._runs.pop(event['run_id'], None)
                sink._pending -= 1
                sink._condition.notify_all()
            _writes.task_done()


def _ensure_writer():
    global _writer
    with _writer_lock:
        if _writer is None:
            _writer = threading.Thread(target=_write_events, name='harness-trace-writer', daemon=True)
            _writer.start()


class PostgresSink:
    """Nonblocking bounded enqueue; one process-wide daemon owns short DB writes.

    Delivery may lag or be lost on exit. Failed/full runs never get a terminal
    event. The failed-run cache is bounded and saturates fail-closed. Normally a
    fresh sink is owned by each root, sharing failure state by run identity.
    No business path waits for flush().
    """
    QUEUE_CAPACITY, RUN_CAPACITY = 128, 256
    _runs, _disabled, _condition = {}, False, threading.Condition()

    def __init__(self, database_url=None):
        self._database_url = database_url
        self._pending = 0

    def __call__(self, event):
        with self._condition:
            if self._disabled:
                return
            run_id = event['run_id']
            if run_id not in self._runs and len(self._runs) >= self.RUN_CAPACITY:
                type(self)._disabled = True
                _warning(queue.Full())
                return
            state = self._runs.setdefault(run_id, {'failed': False, 'pending': 0})
            if state['failed']:
                return
            snapshot = dict(event, payload=_payload(event['payload']))
            try:
                _writes.put_nowait((self, state, snapshot))
                self._pending += 1
                state['pending'] += 1
            except queue.Full as error:
                state['failed'] = True
                _warning(error)
                return
        _ensure_writer()

    def flush(self, timeout=0.05):
        """Explicit bounded wait for tests/operations only; never used by tracing."""
        deadline = time.monotonic() + max(0, timeout)
        with self._condition:
            while self._pending:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
        return True

    def _insert(self, event):
        connection = connect(self._database_url)
        try:
            with connection:
                with connection.cursor() as cursor:
                    values = [event[key] for key in EVENT_COLUMNS]
                    values[-1] = json.dumps(_payload(event['payload']), ensure_ascii=False)
                    cursor.execute('INSERT INTO agent_harness_events (' + ', '.join(EVENT_COLUMNS) +
                        ') VALUES (' + ', '.join(['%s'] * len(EVENT_COLUMNS)) +
                        ') ON CONFLICT (event_id) DO NOTHING', values)
        finally:
            connection.close()


def migrate(cursor):
    """Explicit additive DDL. No startup path calls this function."""
    cursor.execute('''CREATE TABLE IF NOT EXISTS agent_harness_events (
        event_id UUID PRIMARY KEY, run_id TEXT NOT NULL, span_id UUID NOT NULL,
        parent_span_id UUID, event_type TEXT NOT NULL, stage TEXT NOT NULL,
        status TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL,
        duration_ms DOUBLE PRECISION, payload JSONB NOT NULL)''')
    cursor.execute('''CREATE INDEX IF NOT EXISTS agent_harness_events_run_order
        ON agent_harness_events (run_id, created_at, event_id)''')


def export_run(run_id, connection=None):
    """Read only; do not synthesize terminal events or contact any model/service."""
    owned = connection is None
    if owned:
        connection = connect(readonly=True)
    try:
        connection.set_session(readonly=True)
        with connection.cursor() as cursor:
            cursor.execute('SELECT ' + ', '.join(EVENT_COLUMNS) +
                ' FROM agent_harness_events WHERE run_id=%s ORDER BY created_at, event_id', (run_id,))
            events = []
            for row in cursor.fetchall():
                event = dict(zip(EVENT_COLUMNS, row))
                for key, value in event.items():
                    if isinstance(value, datetime):
                        event[key] = value.astimezone(timezone.utc).isoformat()
                    elif isinstance(value, UUID):
                        event[key] = str(value)
                if isinstance(event['payload'], str):
                    event['payload'] = json.loads(event['payload'])
                events.append(event)
        starts = {e['span_id'] for e in events if e['event_type'].endswith('_start')}
        ends = {e['span_id'] for e in events if e['event_type'].endswith(('_end', '_error'))}
        root_ended = any(e['event_type'] in ('run_end', 'run_error') for e in events)
        return dict(run_id=run_id, events=events, incomplete=not root_ended or bool(starts - ends))
    finally:
        if owned:
            connection.close()
