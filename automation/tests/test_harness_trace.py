"""Offline contract tests: never connect to production or call a model."""
import asyncio
from contextvars import copy_context
import importlib
import importlib.util
import json
from pathlib import Path
import sys
import threading
import time
import types
from uuid import UUID

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'automation'))


def trace():
    return importlib.import_module('harness_trace')


def cli():
    spec = importlib.util.spec_from_file_location('harness_trace_cli', ROOT / 'ops/harness_trace.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def isolated_delivery_registry(monkeypatch):
    # Delivery failures are process-wide by run identity; isolate tests, not code.
    sink_class = trace().PostgresSink
    monkeypatch.setattr(sink_class, '_runs', {}, raising=False)
    monkeypatch.setattr(sink_class, '_disabled', False, raising=False)


class Cursor:
    def __init__(self, rows=()):
        self.sql = []
        self.rows = rows

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, sql, params=None):
        self.sql.append((sql, params))

    def fetchall(self):
        return self.rows


class Connection:
    def __init__(self, rows=()):
        self.cur = Cursor(rows)
        self.closed = False
        self.sessions = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def cursor(self):
        return self.cur

    def close(self):
        self.closed = True

    def set_session(self, **kwargs):
        self.sessions.append(kwargs)


def test_nested_identity_lifecycle_and_metadata_cannot_override():
    h, events = trace(), []
    with h.trace_run(sink=events.append) as root:
        with h.trace_run(run_id='ignored') as reused:
            assert reused is root
            with h.trace_span('research', run_id='spoof', span_id='spoof') as stage:
                with h.trace_span('search', kind='tool', tool_name='search') as tool:
                    tool.update(result_chars=42, event_id='spoof', status='spoof')
    assert [e['event_type'] for e in events] == [
        'run_start', 'stage_start', 'tool_start', 'tool_end', 'stage_end', 'run_end']
    assert all(e['run_id'] == root.run_id for e in events)
    assert stage.parent_span_id == root.span_id
    assert tool.parent_span_id == stage.span_id
    for event in events:
        UUID(event['event_id'])
        UUID(event['span_id'])
        assert event['payload']['schema_version'] == 1
        assert event['created_at'].endswith('+00:00')
    assert events[3]['duration_ms'] >= 0
    assert events[3]['status'] == 'ok'
    assert events[3]['payload']['result_chars'] == 42
    assert 'event_id' not in events[3]['payload']


def test_scheduled_identity_inherited_without_receipt_or_counter_writes(monkeypatch):
    import editorial_runtime
    events = []
    monkeypatch.setattr(editorial_runtime, 'transaction', lambda: pytest.fail('no accounting'))
    with editorial_runtime.run_scope('publish:scheduled', 'publish'):
        with trace().trace_run(sink=events.append) as root:
            assert root.run_id == 'publish:scheduled'
    assert events[0]['stage'] == 'publish'
    assert events[0]['payload']['source_kind'] == 'publish'
    with trace().trace_run(sink=events.append) as manual:
        assert manual.run_id.startswith('manual:')
    assert editorial_runtime.current_run() is None


def test_async_concurrent_roots_and_to_thread_inheritance():
    h, events = trace(), []

    async def work(name):
        with h.trace_run(run_id=name, sink=events.append) as root:
            with h.trace_span('outer') as outer:
                await asyncio.sleep(0)
                def threaded():
                    with h.trace_span('thread') as inner:
                        return inner.parent_span_id, inner.run_id
                parent, run_id = await asyncio.to_thread(threaded)
                assert parent == outer.span_id
                assert run_id == root.run_id

    async def run():
        await asyncio.gather(work('one'), work('two'))
    asyncio.run(run())
    roots = {e['run_id']: e['span_id'] for e in events if e['event_type'] == 'run_start'}
    assert set(roots) == {'one', 'two'}
    for event in events:
        if event['stage'] == 'outer':
            assert event['parent_span_id'] == roots[event['run_id']]


def test_sink_failure_does_not_change_business_result_or_log_secrets(caplog):
    def broken(event):
        raise RuntimeError('password=secret sk-private postgres://user:pass@host/db')
    with trace().trace_run(sink=broken):
        with trace().trace_span('safe'):
            value = 7
    assert value == 7
    assert 'RuntimeError' in caplog.text
    assert 'secret' not in caplog.text and 'postgres://' not in caplog.text


def test_business_error_and_cancellation_propagate_and_are_recorded():
    h, events = trace(), []
    with pytest.raises(ValueError):
        with h.trace_run(sink=events.append):
            with h.trace_span('broken'):
                raise ValueError('sk-private')
    assert [e['event_type'] for e in events][-2:] == ['stage_error', 'run_error']
    assert events[-1]['status'] == 'error'
    events.clear()
    with pytest.raises(asyncio.CancelledError):
        with h.trace_run(sink=events.append):
            with h.trace_span('cancelled'):
                raise asyncio.CancelledError('Bearer sensitive')
    assert events[-2]['status'] == events[-1]['status'] == 'cancelled'
    assert 'sensitive' not in json.dumps(events)


def test_cancellation_survives_sink_failure():
    def broken(event):
        raise OSError('private')
    with pytest.raises(asyncio.CancelledError):
        with trace().trace_run(sink=broken):
            raise asyncio.CancelledError()


def test_redaction_allowlist_url_summaries_and_size_bounds():
    h, events = trace(), []
    with h.trace_run(sink=events.append):
        with h.trace_span('search', kind='tool', prompt='FULL PROMPT', response='FULL RESPONSE',
                          body='ORIGINAL', api_key='sk-private',
                          arguments={'url': 'https://user:pass@example.org/page?key=private#token',
                                     'query': 'Bearer private', 'topic': 'x' * 50000,
                                     'slug': 'safe', 'password': 'private', 'unknown': 'no'},
                          decision='password=private', model_name='sk-private',
                          verdict='postgresql://user:pass@host/db'):
            pass
    payload = events[1]['payload']
    assert payload['arguments']['url'] == 'https://example.org/page'
    assert payload['arguments']['slug'] == 'safe'
    assert len(payload['arguments']['topic']) <= 512
    serialized = json.dumps(events)
    for secret in ('FULL PROMPT', 'FULL RESPONSE', 'ORIGINAL', 'private', 'password', 'unknown'):
        assert secret not in serialized
    assert len(serialized) < 10000


def test_unknown_token_values_stay_none_and_no_root_is_noop():
    h, events = trace(), []
    with h.trace_span('orphan') as span:
        span.update(total_tokens=10)
    with h.trace_run(sink=events.append):
        with h.trace_span('model', kind='model', prompt_tokens=None,
                          completion_tokens=0, total_tokens=None):
            pass
    assert events[1]['payload']['prompt_tokens'] is None
    assert events[1]['payload']['total_tokens'] is None
    assert events[1]['payload']['completion_tokens'] == 0


def test_late_update_after_span_end_is_noop():
    events = []
    with trace().trace_run(sink=events.append):
        with trace().trace_span('model', total_tokens=None) as span:
            pass
        span.update(total_tokens=999, result_status='late')
    assert events[-2]['payload']['total_tokens'] is None
    assert span._metadata['total_tokens'] is None
    assert 'result_status' not in span._metadata


def test_late_copied_context_cannot_append_spans_after_run_end():
    events = []
    with trace().trace_run(sink=events.append):
        inherited = copy_context()
    def late_work():
        with trace().trace_span('late-worker') as span:
            span.update(result_status='late')
    inherited.run(late_work)
    assert [event['event_type'] for event in events] == ['run_start', 'run_end']


@pytest.mark.parametrize('root_error', [False, True])
@pytest.mark.parametrize('worker_error', [False, True])
def test_existing_worker_span_cannot_change_trace_after_tool_timeout(root_error, worker_error):
    from agent_harness import AgentHarness, HarnessTimeout, ToolSpec
    h, events, spans = trace(), [], []
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def worker(query):
        try:
            with h.trace_span('late_existing_worker', total_tokens=None) as span:
                spans.append(span)
                entered.set()
                assert release.wait(2)
                span.update(total_tokens=999, result_status='late')
                if worker_error:
                    raise ValueError('late worker error')
            return query
        finally:
            finished.set()

    async def exercise():
        async def call_tool():
            runner = AgentHarness(stage='research', seconds=1, tools={
                'search': ToolSpec(worker, 'query', timeout_seconds=0.1)})
            await runner.call_tool({'action': 'search', 'arguments': {'query': 'offline'}})

        try:
            if root_error:
                with pytest.raises(HarnessTimeout):
                    with h.trace_run(sink=events.append):
                        await call_tool()
            else:
                with h.trace_run(sink=events.append):
                    with pytest.raises(HarnessTimeout):
                        await call_tool()
            assert entered.is_set()
            assert events[-1]['event_type'] == ('run_error' if root_error else 'run_end')
            snapshot = json.dumps(events)
            release.set()
            assert await asyncio.to_thread(finished.wait, 1)
            assert json.dumps(events) == snapshot
            assert spans[0]._metadata['total_tokens'] is None
            assert 'result_status' not in spans[0]._metadata
        finally:
            release.set()
    asyncio.run(exercise())


@pytest.mark.parametrize('field', ['url', 'query', 'topic'])
def test_url_userinfo_with_apostrophe_cannot_leak_password_or_query(field):
    events = []
    url = "https://alice:ab'CD1234@example.org/path?access_key=VALUE#fragment"
    value = url if field == 'url' else 'Read ' + url + ' now'
    with trace().trace_run(sink=events.append):
        with trace().trace_span('search', arguments={field: value}):
            pass
    payload = events[1]['payload']
    assert 'https://example.org/path' in payload['arguments'][field]
    for secret in ('alice', 'CD1234', 'access_key', 'VALUE', 'fragment'):
        assert secret not in json.dumps(events)


@pytest.mark.parametrize('field', ['url', 'query', 'topic'])
def test_malformed_url_is_dropped_without_leaving_a_sensitive_tail(field):
    events = []
    url = "https://alice:ab'CD1234@[broken/path?access_key=VALUE"
    with trace().trace_run(sink=events.append):
        with trace().trace_span('search', arguments={field: url}):
            pass
    assert field not in events[1]['payload']['arguments']


def test_disabled_default_never_imports_database_or_driver(monkeypatch):
    monkeypatch.delenv('ANIME_AGENT_TRACE_ENABLED', raising=False)
    monkeypatch.setitem(sys.modules, 'database', None)
    monkeypatch.setitem(sys.modules, 'psycopg2', None)
    with trace().trace_run():
        with trace().trace_span('offline'):
            pass


def test_enabled_sink_is_explicit_and_connections_are_short_lived(monkeypatch):
    connections, calls = [], []
    def connect(dsn, **kwargs):
        calls.append((dsn, kwargs))
        connection = Connection()
        connections.append(connection)
        return connection
    monkeypatch.setitem(sys.modules, 'psycopg2', types.SimpleNamespace(connect=connect))
    monkeypatch.setenv('DATABASE_URL', 'postgresql://not-used-in-real-db')
    monkeypatch.setenv('ANIME_AGENT_TRACE_ENABLED', '1')
    sink = trace().PostgresSink()
    monkeypatch.setattr(trace(), 'PostgresSink', lambda: sink)
    with trace().trace_run():
        pass
    assert sink.flush(timeout=1)
    assert len(connections) == 2 and all(c.closed for c in connections)
    assert all(kwargs['connect_timeout'] == 2 for _, kwargs in calls)
    assert all('statement_timeout=1000' in kwargs['options'] and
               'lock_timeout=1000' in kwargs['options'] for _, kwargs in calls)
    for connection in connections:
        sql = connection.cur.sql[0][0].upper()
        assert sql.startswith('INSERT INTO AGENT_HARNESS_EVENTS')
        assert 'ON CONFLICT (EVENT_ID) DO NOTHING' in sql
        assert 'CREATE TABLE' not in sql and 'CREATE INDEX' not in sql


def test_postgres_failure_is_bounded_to_one_attempt_per_root(monkeypatch, caplog):
    calls = []
    def unavailable(*args, **kwargs):
        calls.append(kwargs)
        raise OSError('password=private')
    monkeypatch.setitem(sys.modules, 'psycopg2', types.SimpleNamespace(connect=unavailable))
    monkeypatch.setenv('DATABASE_URL', 'postgresql://fake/db')
    monkeypatch.setenv('ANIME_AGENT_TRACE_ENABLED', '1')
    sink = trace().PostgresSink()
    with trace().trace_run(sink=sink):
        with trace().trace_span('research'):
            pass
    assert sink.flush(timeout=1)
    assert len(calls) == 1
    assert 'private' not in caplog.text


def test_failed_run_cannot_resume_writes_through_a_new_sink(monkeypatch):
    calls = []
    def connect(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise OSError('first delivery failed')
        return Connection()
    monkeypatch.setitem(sys.modules, 'psycopg2', types.SimpleNamespace(connect=connect))
    h = trace()
    for _ in range(2):
        sink = h.PostgresSink('postgresql://fake/db')
        with h.trace_run(run_id='scheduled:shared', sink=sink):
            pass
        assert sink.flush(timeout=1)
    assert len(calls) == 1


def test_overlapping_roots_keep_failed_run_state_until_queued_work_finishes(monkeypatch):
    h, entered, release, written = trace(), threading.Event(), threading.Event(), []
    def insert(sink, event):
        if not entered.is_set():
            entered.set()
            release.wait(1)
        if event['stage'] == 'fail' and event['event_type'] == 'stage_start':
            raise OSError('offline failure')
        written.append(event)
    monkeypatch.setattr(h.PostgresSink, '_insert', insert)
    first, second = h.PostgresSink(), h.PostgresSink()
    try:
        with h.trace_run(run_id='overlap', sink=first):
            assert entered.wait(1)
        with h.trace_run(run_id='overlap', sink=second):
            with h.trace_span('fail'):
                pass
    finally:
        release.set()
        assert first.flush(timeout=1) and second.flush(timeout=1)
    before = len(written)
    third = h.PostgresSink()
    with h.trace_run(run_id='overlap', sink=third):
        pass
    assert third.flush(timeout=1)
    assert len(written) == before


def test_postgres_sink_does_not_wait_for_database_in_business_path(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    def slow_connect(*args, **kwargs):
        entered.set()
        release.wait(0.5)
        return Connection()
    monkeypatch.setitem(sys.modules, 'psycopg2', types.SimpleNamespace(connect=slow_connect))
    sink = trace().PostgresSink('postgresql://fake/db')
    try:
        started = time.monotonic()
        with trace().trace_run(sink=sink):
            pass
        assert time.monotonic() - started < 0.2
        assert entered.wait(1)
        assert not sink.flush(timeout=0.001)
    finally:
        release.set()
        if hasattr(sink, 'flush'):
            assert sink.flush(timeout=1)


def test_queue_full_drops_run_terminal_and_has_one_bounded_worker(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    connections = []
    def slow_connect(*args, **kwargs):
        entered.set()
        release.wait(0.5)
        connection = Connection()
        connections.append(connection)
        return connection
    monkeypatch.setitem(sys.modules, 'psycopg2', types.SimpleNamespace(connect=slow_connect))
    h = trace()
    sink = h.PostgresSink('postgresql://fake/db')
    try:
        with h.trace_run(sink=sink):
            assert entered.wait(1)
            for _ in range(h.PostgresSink.QUEUE_CAPACITY + 16):
                with h.trace_span('overflow'):
                    pass
    finally:
        release.set()
        if hasattr(sink, 'flush'):
            assert sink.flush(timeout=1)
    written = [params[4] for connection in connections for _, params in connection.cur.sql]
    assert 'run_end' not in written
    workers = [t for t in threading.enumerate() if t.name == 'harness-trace-writer']
    assert len(workers) == 1 and workers[0].daemon


def test_failed_run_cache_is_bounded_and_fails_closed(monkeypatch):
    def unavailable(*args, **kwargs):
        raise OSError('private')
    monkeypatch.setitem(sys.modules, 'psycopg2', types.SimpleNamespace(connect=unavailable))
    h = trace()
    sink = h.PostgresSink('postgresql://fake/db')
    for index in range(h.PostgresSink.RUN_CAPACITY + 8):
        with h.trace_run(run_id='failure:' + str(index), sink=sink):
            pass
        assert sink.flush(timeout=1)
    assert len(sink._runs) <= h.PostgresSink.RUN_CAPACITY
    assert sink._disabled


def test_migrate_only_explicit_ddl_and_run_order_index():
    cursor = Cursor()
    trace().migrate(cursor)
    statements = ' '.join(sql for sql, _ in cursor.sql).upper()
    assert 'CREATE TABLE IF NOT EXISTS AGENT_HARNESS_EVENTS' in statements
    assert 'EVENT_ID UUID PRIMARY KEY' in statements
    assert '(RUN_ID, CREATED_AT, EVENT_ID)' in statements
    assert not any(term in statements for term in ('EDITORIAL_RUNS', 'UPDATE ', 'DELETE '))


@pytest.mark.parametrize('terminal,incomplete', [(None, True), ('run_end', False), ('run_error', False)])
def test_export_is_select_only_and_never_invents_end(terminal, incomplete):
    events = []
    with trace().trace_run(run_id='export', sink=events.append):
        pass
    if terminal is None:
        events = events[:1]
    else:
        events[-1]['event_type'] = terminal
    rows = [tuple(event[key] for key in trace().EVENT_COLUMNS) for event in events]
    connection = Connection(rows)
    exported = trace().export_run('export', connection=connection)
    assert exported['incomplete'] is incomplete
    assert exported['events'] == events
    assert exported['run_id'] == 'export'
    assert all(sql.lstrip().upper().startswith('SELECT ') for sql, _ in connection.cur.sql)
    assert connection.cur.sql[0][1] == ('export',)
    assert connection.sessions == [{'readonly': True}]
    assert not connection.closed
    json.dumps(exported)


def test_export_old_completed_root_does_not_hide_later_incomplete_root():
    h, events = trace(), []
    for _ in range(2):
        with h.trace_run(run_id='reentered', sink=events.append):
            pass
    rows = [tuple(event[key] for key in h.EVENT_COLUMNS) for event in events[:-1]]
    assert h.export_run('reentered', connection=Connection(rows))['incomplete']


@pytest.mark.parametrize('kind', ['stage', 'tool', 'model'])
def test_export_completed_root_with_open_child_stays_incomplete(kind):
    h, events = trace(), []
    with h.trace_run(run_id='open-child', sink=events.append):
        with h.trace_span('unfinished', kind=kind):
            pass
    events = [event for event in events if event['event_type'] != kind + '_end']
    rows = [tuple(event[key] for key in h.EVENT_COLUMNS) for event in events]
    exported = h.export_run('open-child', connection=Connection(rows))
    assert exported['incomplete'] is True
    assert exported['events'] == events


def test_export_completed_nested_spans_is_complete():
    h, events = trace(), []
    with h.trace_run(run_id='nested', sink=events.append):
        with h.trace_span('research'):
            with h.trace_span('search', kind='tool'):
                pass
    rows = [tuple(event[key] for key in h.EVENT_COLUMNS) for event in events]
    assert h.export_run('nested', connection=Connection(rows))['incomplete'] is False


def test_cli_help_needs_no_driver_or_config(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, 'psycopg2', None)
    monkeypatch.delenv('DATABASE_URL', raising=False)
    with pytest.raises(SystemExit) as error:
        cli().main(['--help'])
    assert error.value.code == 0
    assert 'migrate' in capsys.readouterr().out


def test_cli_export_reads_only_with_explicit_env_file(monkeypatch, tmp_path, capsys):
    env_file = tmp_path / 'isolated.env'
    env_file.write_text('DATABASE_URL="postgresql://user:private@fake/db"\n', encoding='utf-8')
    connection, calls = Connection(), []
    def connect(dsn, **kwargs):
        calls.append((dsn, kwargs))
        return connection
    monkeypatch.setitem(sys.modules, 'psycopg2', types.SimpleNamespace(connect=connect))
    assert cli().main(['--env-file', str(env_file), 'export', 'missing']) == 0
    output = capsys.readouterr().out
    assert json.loads(output)['incomplete'] is True
    assert 'private' not in output
    assert 'default_transaction_read_only=on' in calls[0][1]['options']
    assert connection.closed
    assert all(sql.lstrip().upper().startswith('SELECT ') for sql, _ in connection.cur.sql)


def test_cli_migrate_is_only_command_running_ddl(monkeypatch, tmp_path, capsys):
    env_file = tmp_path / 'isolated.env'
    env_file.write_text('DATABASE_URL=postgresql://fake/db\n', encoding='utf-8')
    connection = Connection()
    monkeypatch.setitem(sys.modules, 'psycopg2', types.SimpleNamespace(connect=lambda *a, **k: connection))
    assert cli().main(['migrate', '--env-file', str(env_file)]) == 0
    assert any(sql.startswith('CREATE TABLE') for sql, _ in connection.cur.sql)
    assert connection.closed
    assert 'postgresql' not in capsys.readouterr().out


@pytest.mark.parametrize('contents', ['UNRELATED=1\n', 'DATABASE_URL=""\n', 'DATABASE_URL=\n'])
def test_cli_explicit_incomplete_env_never_falls_back_to_process_dsn(monkeypatch, tmp_path, capsys, contents):
    env_file = tmp_path / 'isolated.env'
    env_file.write_text(contents, encoding='utf-8')
    monkeypatch.setenv('DATABASE_URL', 'postgresql://private-production/db')
    monkeypatch.setitem(sys.modules, 'psycopg2', types.SimpleNamespace(
        connect=lambda *a, **k: pytest.fail('must not fall back to ambient DB')))
    assert cli().main(['--env-file', str(env_file), 'export', 'missing']) == 1
    assert 'private-production' not in capsys.readouterr().err
