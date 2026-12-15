"""Search engine routing and schema-compatible fallback."""
from contextlib import contextmanager

import pytest
from psycopg2.errors import QueryCanceled, UndefinedColumn, UndefinedFunction

import publisher


@pytest.fixture
def backend(monkeypatch):
    class Database:
        calls = []
        warnings = []
        failures = []

        @contextmanager
        def cursor(self):
            yield self

        def execute(self, sql, args):
            self.calls.append((sql, args))
            if self.failures:
                raise self.failures.pop(0)

        def fetchall(self):
            return []

        def rollback(self):
            self.calls.append('rollback')

    connection = Database()
    monkeypatch.setattr(publisher, 'get_connection', lambda: connection)
    monkeypatch.setattr(publisher, 'release_connection', lambda conn: None)
    monkeypatch.setattr(publisher.L, 'warn', connection.warnings.append)
    return connection


@pytest.mark.parametrize('lang, fragments', [
    ('en', ('websearch_to_tsquery', 'search_en @@', 'ts_rank')),
    ('zh', ('search_zh %%>', 'word_similarity', 'search_zh ILIKE')),
    ('ja', ('search_ja %%>', 'word_similarity', 'search_ja ILIKE')),
    ('ko', ('search_ko %%>', 'word_similarity', 'search_ko ILIKE')),
])
def test_search_uses_language_specific_index_path_with_bound_parameters(backend, lang, fragments):
    query = "  'anime% query; --  "
    assert publisher.search_articles(query, lang, 999) == []
    [(sql, args)] = backend.calls
    assert all(part in sql for part in fragments)
    assert query.strip() not in sql
    assert query.strip() in args
    assert args[-1] == 60
    assert "status = 'published'" in sql


@pytest.mark.parametrize('lang, reason', [('en', UndefinedColumn), ('ko', UndefinedFunction)])
def test_missing_search_schema_uses_original_like_query_after_rollback(backend, lang, reason):
    backend.failures.append(reason('missing PostgreSQL search feature'))
    assert publisher.search_articles('fixture', lang) == []
    initial, rollback, fallback = backend.calls
    assert rollback == 'rollback'
    assert "websearch_to_tsquery" in initial[0] if lang == 'en' else 'word_similarity' in initial[0]
    assert 'translations::text ILIKE' in fallback[0]
    assert fallback[1][0] == '%fixture%'
    assert len(backend.warnings) == 1


def test_an_unexpected_search_failure_does_not_repeat_a_query(backend):
    backend.failures.append(QueryCanceled('timeout'))
    assert publisher.search_articles('fixture', 'en') == []
    assert len(backend.calls) == 1
    assert backend.warnings == []
