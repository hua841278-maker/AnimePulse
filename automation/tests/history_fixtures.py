"""Recording DB-API boundary only; deliberately does not emulate SQL ranking."""

from datetime import date, datetime


def summary_row(slug="frieren-season-2", **overrides):
    row = {"slug": slug, "title": "Frieren season 2", "date": date(2024, 1, 2),
           "category": "anime", "excerpt": "Public summary",
           "updated_at": datetime(2026, 1, 2, 3, 4, 5)}
    row.update(overrides)
    return row


class RecordingConnection:
    def __init__(self, *results, fail_at=None):
        self.results = list(results)
        self.fail_at = set(fail_at or [])
        self.queries = []
        self.calls = []

    def check(self, operation):
        self.calls.append(operation)
        if operation in self.fail_at:
            raise RuntimeError("postgresql://secret:password@backend/ " + operation)

    def cursor(self, **kwargs):
        self.check("cursor")
        return RecordingCursor(self)

    def rollback(self):
        self.check("rollback")

    def close(self):
        self.check("close")

    def commit(self):
        raise AssertionError("History must never commit")


class RecordingCursor:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, params):
        self.connection.queries.append((" ".join(sql.split()), params))
        self.connection.check("execute")
        self.result = self.connection.results.pop(0)
        if isinstance(self.result, Exception):
            raise self.result

    def fetchall(self):
        self.connection.check("fetchall")
        return self.result

    def fetchone(self):
        self.connection.check("fetchone")
        return self.result

    def close(self):
        self.connection.check("cursor_close")
