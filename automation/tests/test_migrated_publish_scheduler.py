"""Offline safety contracts for the migrated twice-daily publisher."""
import asyncio
import threading
from datetime import datetime, timedelta, timezone

import pytest
import publisher


UTC = timezone.utc
SLOT = datetime(2026, 10, 15, 0, 17, tzinfo=UTC)


@pytest.mark.parametrize("now, expected", [
    (SLOT - timedelta(microseconds=1), SLOT),
    (SLOT, SLOT + timedelta(hours=12)),
    (SLOT + timedelta(hours=12), SLOT + timedelta(days=1)),
    (SLOT.astimezone(timezone(timedelta(hours=8))), SLOT + timedelta(hours=12)),
])
def test_next_publish_run_strict_utc_boundary(now, expected):
    assert publisher.next_publish_run(now) == expected


def test_next_publish_run_rejects_naive_clock():
    with pytest.raises(ValueError):
        publisher.next_publish_run(datetime(2026, 10, 15))


class Store:
    def __init__(self, enabled="true", once="false"):
        self.values = {"auto_publish_schedule_enabled": enabled, "auto_publish_run_once": once}
        self.locked = False
        self.fail_query = False
        self.fail_unlock = False
        self.before_settings = None
        self.connections = []

    def connect(self):
        conn = Connection(self)
        self.connections.append(conn)
        return conn


class Connection:
    def __init__(self, store):
        self.store = store
        self.closed = False
        self.commits = 0
        self.rollbacks = 0
        self.queries = []
        self.autocommit = False
        self.owns_lock = False

    def cursor(self):
        return Cursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True
        if self.owns_lock:
            self.store.locked = False  # only this session's lock is dropped


class Cursor:
    def __init__(self, conn):
        self.conn = conn
        self.rows = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def execute(self, sql, params=None):
        self.conn.queries.append((sql, params))
        self.rows = []
        store = self.conn.store
        if store.fail_query:
            raise RuntimeError("offline database error")
        if "pg_try_advisory_lock" in sql:
            self.rows = [(not store.locked,)]
            if not store.locked:
                store.locked = True
                self.conn.owns_lock = True
        elif "pg_advisory_unlock" in sql:
            if store.fail_unlock:
                raise RuntimeError("unlock failed")
            store.locked = False
            self.conn.owns_lock = False
            self.rows = [(True,)]
        elif sql.lstrip().startswith("SELECT key, value"):
            if store.before_settings:
                store.before_settings(store)
            assert "FOR UPDATE" in sql
            self.rows = [(key, store.values[key]) for key in params[0] if key in store.values]
        elif sql.lstrip().startswith("UPDATE ai_settings"):
            replacement, key, expected = params
            assert "RETURNING" in sql and "value = %s" in sql
            if store.values.get(key) == expected:
                store.values[key] = replacement
                self.rows = [(key,)]
        elif sql.lstrip().startswith("INSERT INTO ai_settings"):
            key, slot = params
            assert "ON CONFLICT" in sql and "RETURNING" in sql and "WHERE" in sql
            if key not in store.values or store.values[key] < slot:
                store.values[key] = slot
                self.rows = [(key,)]
        else:
            raise AssertionError("Unexpected scheduler SQL: " + sql)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


@pytest.fixture
def scheduler(monkeypatch):
    store = Store()
    calls = []
    monkeypatch.setattr(publisher, "_open_publish_scheduler_connection", store.connect, raising=False)
    monkeypatch.setattr(publisher, "_publish_scheduler_now", lambda: SLOT, raising=False)

    async def pipeline(**kwargs):
        conn = store.connections[-1]
        assert store.locked and not conn.closed
        assert conn.commits >= 1 and conn.autocommit
        calls.append(kwargs)

    monkeypatch.setattr(publisher, "run_pipeline", pipeline)
    return store, calls


@pytest.mark.parametrize("enabled", [None, "", "false", "0", "invalid", "true-ish"])
def test_disabled_or_invalid_settings_never_claim_or_run(scheduler, enabled):
    store, calls = scheduler
    store.values["auto_publish_schedule_enabled"] = enabled
    store.values["auto_publish_run_once"] = "true"
    assert publisher.run_scheduled_publish(SLOT) is False
    assert not calls and store.values["auto_publish_run_once"] == "true"
    assert all(not q.lstrip().startswith(("INSERT", "UPDATE")) for q, _ in store.connections[0].queries)
    assert store.connections[0].closed


def test_database_failure_fails_closed(scheduler):
    store, calls = scheduler
    store.fail_query = True
    assert publisher.run_scheduled_publish(SLOT) is False
    assert not calls and store.connections[0].closed


def test_dedicated_connection_has_bounded_timeouts(monkeypatch):
    import psycopg2
    import database
    seen = {}
    sentinel = object()

    def connect(**kwargs):
        seen.update(kwargs)
        return sentinel

    monkeypatch.setattr(psycopg2, "connect", connect)
    monkeypatch.setattr(database, "DATABASE_URL", "postgresql://offline-test")
    assert publisher._open_publish_scheduler_connection() is sentinel
    assert seen["dsn"] == "postgresql://offline-test"
    assert 0 < seen["connect_timeout"] <= 10
    assert "statement_timeout=" in seen["options"]


def test_run_once_consumed_only_after_advisory_lock(scheduler):
    store, calls = scheduler
    store.locked = True
    store.values["auto_publish_run_once"] = "true"
    assert publisher.run_scheduled_publish() is False
    assert store.values["auto_publish_run_once"] == "true" and not calls
    assert not any("UPDATE ai_settings" in q for q, _ in store.connections[0].queries)


def test_process_lock_is_nonblocking_and_does_not_connect(scheduler):
    store, calls = scheduler
    publisher._publish_scheduler_lock.acquire()
    try:
        assert publisher.run_scheduled_publish(SLOT) is False
    finally:
        publisher._publish_scheduler_lock.release()
    assert not store.connections and not calls


def test_enabled_rechecked_after_lock(scheduler):
    store, calls = scheduler
    store.before_settings = lambda s: s.values.update(auto_publish_schedule_enabled="false")
    assert publisher.run_scheduled_publish(SLOT) is False
    assert not calls


def test_persistent_slot_deduplicates_sequential_instances(scheduler):
    store, calls = scheduler
    assert publisher.run_scheduled_publish(SLOT) is True
    assert publisher.run_scheduled_publish(SLOT) is False
    assert calls == [{"tier_mode": "default", "authorized": True}]
    assert store.values["auto_publish_last_slot"] == SLOT.isoformat()
    for conn in store.connections:
        assert conn.closed
        assert all(params is not None for _, params in conn.queries)


def test_run_once_is_atomic_and_coalesces_current_slot(scheduler):
    store, calls = scheduler
    store.values["auto_publish_run_once"] = "true"
    assert publisher.run_scheduled_publish(SLOT) is True
    assert store.values["auto_publish_run_once"] == "false"
    assert publisher.run_scheduled_publish(SLOT) is False
    assert len(calls) == 1


def test_run_once_can_run_between_slots(scheduler):
    store, calls = scheduler
    store.values["auto_publish_run_once"] = "true"
    assert publisher.run_scheduled_publish() is True
    assert publisher.run_scheduled_publish() is False
    assert len(calls) == 1


def test_unlock_failure_always_closes_session(scheduler):
    store, calls = scheduler
    store.fail_unlock = True
    assert publisher.run_scheduled_publish(SLOT) is True
    assert len(calls) == 1 and store.connections[0].closed


def test_pipeline_failure_does_not_requeue_claim(scheduler, monkeypatch):
    store, calls = scheduler
    async def broken(**kwargs):
        raise RuntimeError("offline pipeline failure")
    monkeypatch.setattr(publisher, "run_pipeline", broken)
    assert publisher.run_scheduled_publish(SLOT) is False
    assert publisher.run_scheduled_publish(SLOT) is False
    assert store.connections[0].closed
    assert store.values["auto_publish_last_slot"] == SLOT.isoformat()


@pytest.mark.parametrize("current, slot", [
    (SLOT + timedelta(seconds=60), SLOT),
    (SLOT - timedelta(seconds=1), SLOT),
    (SLOT, SLOT.replace(tzinfo=None)),
    (SLOT + timedelta(minutes=1), SLOT + timedelta(minutes=1)),
])
def test_expired_future_or_malformed_slot_cannot_claim(scheduler, monkeypatch, current, slot):
    store, calls = scheduler
    monkeypatch.setattr(publisher, "_publish_scheduler_now", lambda: current)
    assert publisher.run_scheduled_publish(slot) is False
    assert not calls and "auto_publish_last_slot" not in store.values


def test_connection_failure_is_closed_without_credentials_in_logs(scheduler, monkeypatch):
    store, calls = scheduler
    logs = []
    def fail():
        raise RuntimeError("postgresql://user:password@private-host")
    monkeypatch.setattr(publisher, "_open_publish_scheduler_connection", fail)
    monkeypatch.setattr(publisher.L, "warn", logs.append)
    assert publisher.run_scheduled_publish(SLOT) is False
    assert not calls and "password" not in " ".join(logs)
    assert publisher._publish_scheduler_lock.acquire(blocking=False)
    publisher._publish_scheduler_lock.release()


def test_claim_commit_failure_never_starts_pipeline(scheduler, monkeypatch):
    store, calls = scheduler
    conn = store.connect()
    real_commit = conn.commit
    def commit():
        if conn.commits:
            raise RuntimeError("claim commit failed")
        real_commit()
    conn.commit = commit
    monkeypatch.setattr(publisher, "_open_publish_scheduler_connection", lambda: conn)
    assert publisher.run_scheduled_publish(SLOT) is False
    assert not calls and conn.closed and conn.rollbacks


def test_settings_read_failure_never_starts_pipeline(scheduler):
    store, calls = scheduler
    def fail(_):
        raise RuntimeError("settings read failed")
    store.before_settings = fail
    assert publisher.run_scheduled_publish(SLOT) is False
    assert not calls and store.connections[0].closed


def test_slow_claim_commit_cannot_start_expired_slot(scheduler, monkeypatch):
    store, calls = scheduler
    conn = store.connect()
    real_commit = conn.commit
    current = [SLOT]
    def commit():
        real_commit()
        if conn.commits == 2:
            current[0] = SLOT + timedelta(seconds=60)
    conn.commit = commit
    monkeypatch.setattr(publisher, "_open_publish_scheduler_connection", lambda: conn)
    monkeypatch.setattr(publisher, "_publish_scheduler_now", lambda: current[0])
    assert publisher.run_scheduled_publish(SLOT) is False
    assert not calls and conn.closed
    # The stale claim is safely consumed, never queued for retry.
    assert store.values["auto_publish_last_slot"] == SLOT.isoformat()


def test_loop_never_backfills_startup_or_missed_slots(monkeypatch):
    async def scenario():
        current = [SLOT + timedelta(minutes=3)]
        wake_times = [SLOT + timedelta(hours=12, seconds=20),
                      SLOT + timedelta(days=2, minutes=4)]
        ticks = []
        sleeps = []
        def tick(slot=None):
            ticks.append(slot)
        async def sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) == 3:
                raise asyncio.CancelledError
            current[0] = wake_times.pop(0)
        monkeypatch.setattr(publisher, "run_scheduled_publish", tick, raising=False)
        with pytest.raises(asyncio.CancelledError):
            await publisher.publish_scheduler_loop(now=lambda: current[0], sleep=sleep)
        assert ticks == [None, SLOT + timedelta(hours=12), None]
        assert sleeps == [60, 60, 60]
    asyncio.run(scenario())


@pytest.mark.parametrize("seconds_before_slot, worker_seconds, first_sleep, expected_slot", [
    (1, 2, 0, SLOT),  # 00:16:59 + 2s must immediately check 00:17:01
    (30, 2, 28, SLOT),  # wake at the nearer schedule deadline, not 60s later
    (120, 2, 58, None),  # ordinary poll period includes worker time
    (1, 62, 0, None),  # work ending at 00:18:01 must never replay 00:17
])
def test_loop_deadline_includes_worker_time_without_missing_or_backfilling_slots(
        monkeypatch, seconds_before_slot, worker_seconds, first_sleep, expected_slot):
    async def scenario():
        current = [SLOT - timedelta(seconds=seconds_before_slot)]
        ticks, sleeps = [], []
        def tick(slot=None):
            ticks.append((current[0], slot))
            if len(ticks) == 1:
                current[0] += timedelta(seconds=worker_seconds)
        async def sleep(seconds):
            sleeps.append(seconds)
            if len(ticks) == 2:
                raise asyncio.CancelledError
            current[0] += timedelta(seconds=seconds)
        monkeypatch.setattr(publisher, "run_scheduled_publish", tick)
        with pytest.raises(asyncio.CancelledError):
            await publisher.publish_scheduler_loop(now=lambda: current[0], sleep=sleep)
        assert sleeps[0] == first_sleep
        assert [slot for _, slot in ticks] == [None, expected_slot]
        if expected_slot is not None:
            assert SLOT <= ticks[1][0] < SLOT + timedelta(seconds=60)
    asyncio.run(scenario())


def test_shutdown_waits_for_actual_thread_and_preserves_locks(scheduler, monkeypatch):
    store, calls = scheduler
    store.values["auto_publish_run_once"] = "true"
    started, finish = threading.Event(), threading.Event()
    async def pipeline(**kwargs):
        started.set()
        assert finish.wait(5)
        assert store.locked and not store.connections[0].closed
    monkeypatch.setattr(publisher, "run_pipeline", pipeline)
    async def scenario():
        task = asyncio.create_task(publisher.publish_scheduler_loop())
        try:
            assert await asyncio.to_thread(started.wait, 2)
            task.cancel()
            await asyncio.sleep(0.02)
            assert not task.done()
            assert store.locked
            assert not publisher._publish_scheduler_lock.acquire(blocking=False)
        finally:
            finish.set()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert store.connections[0].closed and not store.locked
    asyncio.run(scenario())
