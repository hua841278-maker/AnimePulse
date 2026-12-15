"""Private scheduled-run receipts, shared budgets and atomic publication accounting."""
import copy
import json
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

RECOVERY_KEY = 'auto_publish_recovery_state'
_budget = ContextVar('editorial_budget', default=None)
_run = ContextVar('editorial_run', default=None)
_active = False


def activate():
    """Explicit process readiness check after migration; no schema writes."""
    global _active
    with transaction() as cursor:
        _recovery(cursor)
        cursor.execute('SELECT run_id FROM editorial_runs LIMIT 0')
        cursor.execute('SELECT operational_metadata FROM scraped_news LIMIT 0')
    _active = True


def active():
    return _active


class BudgetExceeded(RuntimeError):
    pass


class DuplicateRunPublication(RuntimeError):
    pass


@contextmanager
def budget_scope(model_calls=24, tool_calls=20, seconds=900):
    existing = _budget.get()
    if existing is not None:
        yield existing
        return
    value = dict(model=0, tool=0, max_model=model_calls, max_tool=tool_calls,
                 deadline=time.monotonic()+seconds, lock=threading.Lock())
    token = _budget.set(value)
    try:
        yield value
    finally:
        _budget.reset(token)


def consume(kind):
    value = _budget.get()
    if value is None:
        return
    if kind not in ('model', 'tool'):
        raise ValueError('unknown budget kind')
    with value['lock']:
        if time.monotonic() >= value['deadline'] or value[kind] >= value['max_'+kind]:
            raise BudgetExceeded('editorial '+kind+' budget exhausted')
        value[kind] += 1


def remaining_seconds(default=900):
    value = _budget.get()
    return max(0, value['deadline']-time.monotonic()) if value else default


def budget_available():
    value = _budget.get()
    return value is None or (remaining_seconds() > 5 and value['model'] < value['max_model']
                             and value['tool'] < value['max_tool'])


@contextmanager
def run_scope(run_id, kind='publish'):
    token = _run.set({'run_id':run_id, 'kind':kind})
    try:
        yield
    finally:
        _run.reset(token)


def current_run():
    return _run.get()


def settle_round(state, receipt):
    """Pure transition used under SQL row locks; one failed scheduled round, not attempts."""
    state, receipt = copy.deepcopy(state), copy.deepcopy(receipt)
    if not receipt.get('started') or receipt.get('kind', 'publish') != 'publish':
        return state, receipt
    if receipt.get('new_articles'):
        state['consecutive_no_new'] = 0
    elif not receipt.get('counted'):
        state['consecutive_no_new'] = int(state.get('consecutive_no_new',0)) + 1
    if not receipt.get('counted'):
        receipt.update(counted=True, streak_after=state.get('consecutive_no_new',0))
        state['last_counted_run_id'] = receipt.get('run_id')
    return state, receipt


def fallback_due(state, receipt):
    return (receipt.get('started') is True and receipt.get('counted') is True
            and int(state.get('consecutive_no_new',0)) >= 4
            and not receipt.get('new_articles') and not receipt.get('fallback_attempted'))


@contextmanager
def transaction():
    # Short independent transactions, no model/network awaits or pool advisory locks.
    from database import DATABASE_URL
    import psycopg2
    connection = psycopg2.connect(DATABASE_URL, connect_timeout=5,
        options='-c statement_timeout=5000 -c lock_timeout=5000')
    try:
        with connection:
            with connection.cursor() as cursor:
                yield cursor
    finally:
        connection.close()


def migrate(cursor, schema='public'):
    """Explicit additive migration; never called as an import/startup side effect."""
    if schema not in ('public','pg_temp'):
        raise ValueError('unsupported migration namespace')
    cursor.execute('''CREATE TABLE IF NOT EXISTS '''+schema+'''.editorial_runs (
        run_id TEXT PRIMARY KEY, kind TEXT NOT NULL, scheduled_for TIMESTAMPTZ NOT NULL,
        state TEXT NOT NULL, started_at TIMESTAMPTZ, finished_at TIMESTAMPTZ,
        outcome JSONB NOT NULL DEFAULT '{}', UNIQUE(kind, scheduled_for))''')
    cursor.execute("ALTER TABLE "+schema+".scraped_news ADD COLUMN IF NOT EXISTS operational_metadata JSONB NOT NULL DEFAULT '{}'")
    cursor.execute("INSERT INTO "+schema+".ai_settings(key,value) VALUES (%s,%s) ON CONFLICT(key) DO NOTHING",
                   (RECOVERY_KEY, json.dumps({'consecutive_no_new':0})))


def _recovery(cursor):
    cursor.execute('SELECT value FROM ai_settings WHERE key=%s FOR UPDATE', (RECOVERY_KEY,))
    row = cursor.fetchone()
    if row is None:
        raise RuntimeError('editorial recovery migration is required')
    value = json.loads(row[0])
    if not isinstance(value,dict) or type(value.get('consecutive_no_new')) is not int:
        raise RuntimeError('invalid recovery state; refusing to reset it')
    return value


def _save_recovery(cursor, state):
    cursor.execute('UPDATE ai_settings SET value=%s,updated_at=CURRENT_TIMESTAMP WHERE key=%s',
                   (json.dumps(state),RECOVERY_KEY))


def _receipt(cursor, run_id):
    cursor.execute('SELECT state,outcome FROM editorial_runs WHERE run_id=%s FOR UPDATE', (run_id,))
    row = cursor.fetchone()
    if row is None:
        raise RuntimeError('unknown editorial run')
    return row[0], dict(row[1])


def _save_receipt(cursor, run_id, receipt):
    cursor.execute('UPDATE editorial_runs SET outcome=%s WHERE run_id=%s',
                   (json.dumps(receipt),run_id))


def start_run(kind, scheduled_for):
    if scheduled_for.tzinfo is None:
        raise ValueError('aware scheduled time required')
    run_id = kind+':'+scheduled_for.astimezone(timezone.utc).isoformat()
    receipt = {'run_id':run_id,'kind':kind,'started':True}
    with transaction() as cursor:
        cursor.execute('''INSERT INTO editorial_runs
            (run_id,kind,scheduled_for,state,started_at,outcome)
            VALUES (%s,%s,%s,'started',CURRENT_TIMESTAMP,%s)
            ON CONFLICT (run_id) DO UPDATE SET state='started',started_at=CURRENT_TIMESTAMP,
                outcome=EXCLUDED.outcome WHERE editorial_runs.state='planned'
            RETURNING run_id''',
            (run_id,kind,scheduled_for,json.dumps(receipt)))
        return run_id if cursor.fetchone() else None


@contextmanager
def session_lock(key):
    from database import DATABASE_URL
    import psycopg2
    connection = psycopg2.connect(DATABASE_URL,connect_timeout=5)
    connection.autocommit = True
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(%s)',(key,))
            acquired = cursor.fetchone()[0]
        yield acquired
    finally:
        connection.close()  # releases this session's advisory lock


def settle_failure(run_id):
    with transaction() as cursor:
        state_name, receipt = _receipt(cursor,run_id)
        state = _recovery(cursor)
        if state_name not in ('started','regular_finished'):
            return state,receipt
        state,receipt = settle_round(state,receipt)
        _save_recovery(cursor,state)
        _save_receipt(cursor,run_id,receipt)
        cursor.execute("UPDATE editorial_runs SET state='regular_finished' WHERE run_id=%s",(run_id,))
        return state,receipt


def claim_fallback(run_id):
    with transaction() as cursor:
        name, receipt = _receipt(cursor,run_id)
        state = _recovery(cursor)
        if name != 'regular_finished' or not fallback_due(state,receipt) or not budget_available():
            return False
        receipt['fallback_attempted'] = True
        _save_receipt(cursor,run_id,receipt)
        return True


def guard_publication(cursor):
    context = current_run()
    if not context or context['kind'] != 'publish':
        return
    name, receipt = _receipt(cursor,context['run_id'])
    if name not in ('started','regular_finished') or receipt.get('new_articles'):
        raise DuplicateRunPublication('this scheduled run cannot publish another article')


def record_publication(cursor, slug, is_new):
    """Called inside the exact article/audit transaction, BEFORE its commit."""
    context = current_run()
    if not context and not active():
        return
    if context and context['kind'] == 'publish':
        name, receipt = _receipt(cursor,context['run_id'])
        if name not in ('started','regular_finished') or receipt.get('new_articles'):
            raise DuplicateRunPublication('scheduled publication already committed')
        key = 'new_articles' if is_new else 'updated_articles'
        receipt.setdefault(key,[]).append(slug)
        _save_receipt(cursor,context['run_id'],receipt)
    # Real manual first publication also clears the streak, but never adds a failure.
    if is_new:
        state = _recovery(cursor)
        state['consecutive_no_new'] = 0
        _save_recovery(cursor,state)


def finish_run(run_id, error=None):
    with transaction() as cursor:
        name, receipt = _receipt(cursor,run_id)
        if name in ('completed','interrupted'):
            return
        if receipt.get('kind') == 'publish':
            state = _recovery(cursor)
            state,receipt = settle_round(state,receipt)
            _save_recovery(cursor,state)
        if error:
            receipt['error_type'] = type(error).__name__  # never DSNs/provider secrets
        _save_receipt(cursor,run_id,receipt)
        cursor.execute('''UPDATE editorial_runs SET state=%s,finished_at=CURRENT_TIMESTAMP
                          WHERE run_id=%s''',('interrupted' if error else 'completed',run_id))


def reconcile_interrupted():
    """Caller must own the existing publish session advisory lock."""
    with transaction() as cursor:
        cursor.execute("SELECT run_id,outcome FROM editorial_runs WHERE kind='publish' AND state IN ('started','regular_finished') ORDER BY scheduled_for FOR UPDATE")
        rows = cursor.fetchall()
        if not rows:
            return
        state = _recovery(cursor)
        for run_id, receipt in rows:
            state,receipt = settle_round(state,receipt)
            _save_receipt(cursor,run_id,receipt)
            cursor.execute("UPDATE editorial_runs SET state='interrupted',finished_at=CURRENT_TIMESTAMP WHERE run_id=%s",(run_id,))
        _save_recovery(cursor,state)
