"""Verify on actual PostgreSQL that the sitemap fast path never drops markers."""
import os
from urllib.parse import urlsplit

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("ANIMEPULSE_RUN_QUEUE_INTEGRATION") != "1"
    or os.getenv("PYTHON_DOTENV_DISABLED") != "1",
    reason="requires the disposable PostgreSQL integration database",
)


def test_indexing_marker_prefilter_matches_legacy_postgres_expression():
    import psycopg2
    from publisher import ENTITY_PATTERN_SOURCE, _failure_marker_field_sql

    url = os.environ["DATABASE_URL"]
    target = urlsplit(url)
    assert (target.hostname, target.path) == ("127.0.0.1", "/animepulse_test")
    cases = [
        ("Clean anime article <p>Animation, new generation of releases.</p>", False),
        ("AI <b>generated</b> FAILED", True),
        ("<p>生成失败</p>", False),
        ("AI&nbsp;生成失败", True),
        ("&#65;I&#32;generated&#32;failed", True),
        ("A&#1;I generated failed", True),
        ("A<b>I</b> generated failed", False),
        ("name\t'wait_sec' is\nnot defined", True),
        ("<p>正文</p>" * 2500 + "已重试", True),
        ("image &amp; generation notes", False),
        (None, False),
    ]
    expressions = (
        _failure_marker_field_sql("source"),
        _failure_marker_field_sql("source", raw_prefilter=True),
    )
    sql = (
        f"SELECT {expressions[0]}, {expressions[1]} "
        "FROM (VALUES (%s::text)) AS fixture(source)"
        + ENTITY_PATTERN_SOURCE
    )
    with psycopg2.connect(url, connect_timeout=5) as connection:
        with connection.cursor() as cursor:
            for source, expected in cases:
                cursor.execute(sql, (source,))
                assert cursor.fetchone() == (expected, expected), (source or "")[:100]
