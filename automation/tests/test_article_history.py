"""Offline history contract tests. SQL is inspected, not simulated as PostgreSQL."""

import copy
import importlib
import importlib.util
import re
from datetime import datetime, timezone

import pytest

from history_fixtures import RecordingConnection, summary_row


def history_module():
    assert importlib.util.find_spec("article_history"), "article_history is not implemented"
    return importlib.import_module("article_history")


def session_for(connection, **kwargs):
    return history_module().HistorySession(connection_factory=lambda: connection, **kwargs)


def assert_closed(connection, cursor=True):
    assert connection.calls.count("rollback") == 1
    assert connection.calls.count("close") == 1
    assert connection.calls.count("cursor_close") == int(cursor)


def test_missing_implementation_is_an_assertion_not_import_error():
    assert history_module().HistoryUnavailable


def test_prompt_statistics_are_bounded_detached_and_explain_omission_and_truncation(monkeypatch):
    import json
    monkeypatch.setattr(history_module()._usage_log, 'info', lambda *_: None)
    session = session_for(RecordingConnection([]))
    prompt = json.dumps(dict(related_articles=[dict(slug='old')],
        related_articles_context=dict(total_count=3, included_count=1, omitted_count=2),
        update_target=dict(slug='old', content='SECRET_OLD_BODY', truncated=True),
        article=dict(content='NEW_DRAFT_DO_NOT_COUNT' * 10000), api_key='sk-NOT-PERSISTED'))
    for _ in range(100): session.record_prompt_usage('write', prompt)
    usage = session.prompt_usage()
    assert 1 <= len(usage['write']) <= 64
    first = usage['write'][0]
    assert first['body_chars'] == len('SECRET_OLD_BODY')
    assert first['history_json_chars'] < 1000
    assert first['omitted_count'] == 2
    assert 'summary_budget' in first['omission_reasons']
    assert 'target_truncated' in first['truncation_reasons']
    assert usage['omitted_records']['write'] == 100 - len(usage['write'])
    assert 'SECRET' not in json.dumps(usage) and 'sk-NOT-PERSISTED' not in json.dumps(usage)
    usage['write'].clear()
    assert session.prompt_usage()['write']


def test_review_observation_clipping_is_not_mislabeled_as_target_json_clipping(monkeypatch):
    import json
    monkeypatch.setattr(history_module()._usage_log, 'info', lambda *_: None)
    row = summary_row()
    connection = RecordingConnection([row], dict(status='published', updated_at=row['updated_at']),
        dict(row, content='x' * 100, content_length=100))
    session = session_for(connection)
    session.search('Frieren')
    session.get_site_article(row['slug'])
    prompt = json.dumps(dict(peer_articles=[], review_observations=[dict(action='get_site_article',
        truncated=True, result=dict(slug=row['slug'], content='xxx'))]))
    session.record_prompt_usage('review', prompt)
    reasons = session.prompt_usage()['review'][0]['truncation_reasons']
    assert 'observation_budget' in reasons and 'target_json_budget' not in reasons


@pytest.mark.parametrize("version", ["bad", "2026-01-02", None, 123])
def test_stored_target_rejects_unparseable_or_date_only_version_without_io(version):
    connection = RecordingConnection([])
    session = session_for(connection)
    with pytest.raises(ValueError):
        session.observe_stored_target("canonical", version)
    assert connection.calls == [] and session.target_state("canonical") is None


def test_stored_target_exact_version_uses_datetime_parameter_and_metadata_only():
    version = datetime(2026, 1, 2, 3, 4, 5, 123456)
    row = summary_row("canonical", updated_at=version)
    connection = RecordingConnection(row)
    session = session_for(connection)
    assert session.observe_stored_target("canonical", version.isoformat()) is True
    sql, params = connection.queries[0]
    assert params[-2:] == ("canonical", version)
    assert "updated_at = %s" in sql and "status = 'published'" in sql
    assert not any(text in sql.lower() for text in ("content", "select *", "updated_at::text"))
    assert session.target_state("canonical")["updated_at"] == version
    assert session.target_state("canonical")["body_read"] is False
    assert_closed(connection)


@pytest.mark.parametrize("fail_at", [set(), {"close"}])
def test_stored_target_missing_or_cleanup_failure_cannot_register_identity(fail_at):
    connection = RecordingConnection(None, fail_at=fail_at)
    session = session_for(connection)
    if fail_at:
        with pytest.raises(history_module().HistoryUnavailable):
            session.observe_stored_target("canonical", "2026-01-02T03:04:05")
    else:
        assert session.observe_stored_target("canonical", "2026-01-02T03:04:05") is False
    assert session.target_state("canonical") is None


def test_summary_projection_and_iso_date_leave_backend_metadata_private():
    row = summary_row(**{"content": "private body", "translations": {"en": {"content": "private"}}})
    connection = RecordingConnection([row])
    session = session_for(connection)
    assert session.search("Frieren trailer") == [{"slug": row["slug"], "title": row["title"],
        "date": "2024-01-02", "category": "anime", "excerpt": "Public summary"}]
    assert session._observed[row["slug"]]["updated_at"] == row["updated_at"]
    assert_closed(connection)


@pytest.mark.parametrize("value, expected", [(None, None), ("2025-01-01", "2025-01-01"),
    (datetime(2025, 1, 1, 4, 5, tzinfo=timezone.utc), "2025-01-01T04:05:00+00:00")])
def test_optional_nulls_and_date_types(value, expected):
    session = session_for(RecordingConnection([summary_row(date=value, title=None, excerpt=None, category=None)]))
    result = session.search("Frieren")[0]
    assert result == ({"slug": "frieren-season-2", "date": expected} if expected is not None
                      else {"slug": "frieren-season-2"})


def test_real_slug_never_clipped_and_summary_is_detached():
    row = summary_row(slug="long-" + "x" * 400)
    session = session_for(RecordingConnection([row]))
    result = session.search("Frieren")
    result[0]["title"] = "mutated"
    row["title"] = "also mutated"
    context = session.public_context()
    assert context["articles"][0]["slug"] == "long-" + "x" * 400
    assert context["articles"][0]["title"] == "Frieren season 2"
    context["articles"].clear()
    assert len(session.public_context()["articles"]) == 1


@pytest.mark.parametrize("limit, expected", [(None, 5), (1, 1), (999, 10), (0, 1), (-5, 1)])
def test_query_and_return_limits_are_hard_bounded(limit, expected):
    connection = RecordingConnection([summary_row(str(i)) for i in range(20)])
    session = session_for(connection)
    kwargs = {} if limit is None else {"limit": limit}
    assert len(session.search("Frieren", **kwargs)) == expected
    assert connection.queries[0][1][-1] == expected


def test_input_is_not_mutated_and_terms_are_bounded_with_quoted_work_first():
    candidate = {"title": "Latest anime news: 《葬送的芙莉莲》 season 2 trailer",
                 "keywords": ["作品" + "x" * 100] + ["keyword%d" % i for i in range(12)],
                 "topic": "other topic"}
    original = copy.deepcopy(candidate)
    session = session_for(RecordingConnection([]))
    session.search(candidate)
    assert candidate == original
    terms = session.public_context()["terms"]
    assert terms[0] == "葬送的芙莉莲"
    assert len(terms) <= 8
    assert all(0 < len(term) <= 80 for term in terms)
    assert not {"latest", "anime", "news"}.intersection(terms)


def test_keywords_and_topic_participate_without_llm_extraction():
    session = session_for(RecordingConnection([]))
    session.search({"title": "anime news", "keywords": ["Frieren"], "topic": '"Blue Lock" release'})
    assert {"Frieren", "Blue Lock", "release"}.issubset(session.public_context()["terms"])


def test_event_terms_are_not_lost_when_keyword_list_uses_up_term_budget():
    session = session_for(RecordingConnection([]))
    session.search({"title": '"Frieren" trailer', "keywords": ["keyword%d" % i for i in range(12)]})
    terms = session.public_context()["terms"]
    assert terms[0] == "Frieren"
    assert any(term == "trailer" for term in terms), "event term was displaced by keywords"
    assert len(terms) == 8


def test_generic_keyword_phrases_do_not_turn_into_broad_queries():
    connection = RecordingConnection([])
    session = session_for(connection)
    assert session.search({"keywords": ["latest anime news", "official manga updates"]}) == []
    assert not connection.queries, "generic-only phrases must not query the database"
    assert session.public_context()["status"] == "no_terms"
    assert connection.queries == []


def test_excerpt_is_capped_even_if_driver_boundary_returns_an_oversized_value():
    session = session_for(RecordingConnection([summary_row(excerpt="x" * 500)]))
    assert session.search("Frieren")[0]["excerpt"] == "x" * 240


def test_query_is_parameterized_and_escapes_like_metacharacters():
    connection = RecordingConnection([])
    session_for(connection).search({"keywords": ["x' OR 1=1; --", r"100%_\\works"]}, exclude_slug="secret' --")
    sql, params = connection.queries[0]
    assert "x' OR" not in sql and "secret'" not in sql
    assert "secret' --" in params
    assert "%x' OR 1=1; --%" in params
    assert "%100\\%\\_\\\\\\\\works%" in params
    assert "ESCAPE" in sql


def test_sql_only_matches_public_metadata_and_explicit_multilingual_summaries():
    connection = RecordingConnection([])
    session_for(connection, language="ja").search("Frieren trailer")
    sql, params = connection.queries[0]
    lower = sql.lower()
    assert "status = 'published'" in lower
    assert "left(" in lower and "240" in lower
    assert "updated_at" in lower
    for forbidden in ("select *", "translations::text", "content", "current_date", "interval"):
        assert forbidden not in lower
    for language in ("en", "zh", "ja", "ko"):
        for field in ("title", "excerpt", "meta_description"):
            assert "translations->'%s'->>'%s'" % (language, field) in sql
    for field in ("keywords", "category", "meta_description"):
        assert field in lower
    assert "ja" in params


def test_sql_ranks_subject_and_event_then_title_then_summary_then_date_slug():
    connection = RecordingConnection([])
    session_for(connection).search('"Frieren" trailer')
    sql, _ = connection.queries[0]
    order = sql.lower().split("order by")[-1]
    assert "subject_hits > 0 and event_hits > 0" in order
    assert order.index("subject_hits") < order.index("title_hits") < order.index("summary_hits")
    assert "date desc nulls last" in order and order.endswith("slug asc limit %s")
    assert "title_hits > 0 or summary_hits > 0" in sql.lower()


def test_slug_is_a_parameterized_title_rank_signal_not_a_required_semantic_gate():
    connection = RecordingConnection([summary_row(title="Different translated title")])
    result = session_for(connection).search("frieren-season-2")
    sql, params = connection.queries[0]
    title_rank = sql.split("AS title_hits")[0].split("WHERE")[-1]
    assert re.search(r"COALESCE\(a.slug, ''\) ILIKE q.pattern ESCAPE", title_rank), "slug missing from title-rank match signals"
    assert "%frieren-season-2%" in params
    assert "title_hits > 0 OR summary_hits > 0" in sql
    assert result[0]["slug"] == "frieren-season-2"
    assert result[0]["title"] == "Different translated title"


def test_excerpt_sql_uses_ordered_nonempty_language_and_base_fallbacks():
    connection = RecordingConnection([])
    session_for(connection, language="ja").search("Frieren")
    sql, params = connection.queries[0]
    expected = ("LEFT(COALESCE(NULLIF(a.translations->%s->>'excerpt', ''), "
                "NULLIF(a.translations->%s->>'meta_description', ''), "
                "NULLIF(a.excerpt, ''), NULLIF(a.meta_description, ''), ''), 240) AS excerpt")
    has_fallback = expected in sql
    assert has_fallback, "excerpt SQL must skip empty values in the approved fallback order"
    assert params[-5:-2] == ("ja", "ja", "ja")


@pytest.mark.parametrize("projected_excerpt", ["selected-language excerpt", "selected-language meta",
    "base-language excerpt", "base-language meta"])
def test_preserves_driver_projected_excerpt_without_loading_or_exposing_fallback_sources(projected_excerpt):
    # The fixture supplies an already-projected SQL row; it does not implement COALESCE.
    connection = RecordingConnection([summary_row(excerpt=projected_excerpt,
        meta_description="not projected", translations={"ja": {"content": "private body"}})])
    session = session_for(connection, language="ja")
    public = session.search("Frieren")[0]
    assert public["excerpt"] == projected_excerpt
    assert set(public) == {"slug", "title", "date", "category", "excerpt"}
    assert session.public_context()["articles"][0] == public
    assert "content" not in connection.queries[0][0]


def test_unsearched_empty_and_no_terms_have_distinguishable_state():
    connection = RecordingConnection([])
    session = session_for(connection)
    assert session.public_context()["status"] == "not_searched"
    assert session.search("the anime latest news update") == []
    assert session.public_context()["status"] == "no_terms"
    assert connection.calls == []
    assert session.search("Frieren") == []
    assert session.public_context()["status"] == "ok"
    assert session.public_context()["articles"] == []


@pytest.mark.parametrize("value", [None, {}, {"title": None, "keywords": [None, 12]}, "   "])
def test_invalid_or_empty_inputs_never_fall_back_to_all_articles(value):
    connection = RecordingConnection()
    session = session_for(connection)
    assert session.search(value) == []
    assert session.public_context()["status"] == "no_terms"
    assert connection.queries == []


def test_context_caps_ten_unique_slugs_and_language_does_not_change_identity():
    rows = [summary_row(str(i)) for i in range(15)]
    connection = RecordingConnection(rows[:8], [summary_row("0", title="日本語"), *rows[8:]])
    session = session_for(connection)
    session.search("Frieren", limit=8)
    session.search("フリーレン", limit=8)
    context = session.public_context()
    assert len(context["articles"]) == len(session._observed) == 10
    assert len({row["slug"] for row in context["articles"]}) == 10
    assert context["articles"][0]["title"] == "日本語"
    assert context["search_count"] == 2


def test_duplicate_rows_are_deduplicated_before_public_context():
    session = session_for(RecordingConnection([summary_row(), summary_row()]))
    assert len(session.search("Frieren")) == 1
    assert len(session.public_context()["articles"]) == 1


@pytest.mark.parametrize("fail_at", [{"cursor"}, {"execute"}, {"fetchall"}, {"cursor_close"},
    {"rollback"}, {"close"}, {"cursor_close", "rollback", "close"}])
def test_every_db_and_cleanup_failure_is_sanitized_and_all_cleanup_is_attempted(fail_at):
    connection = RecordingConnection([summary_row()], fail_at=fail_at)
    session = session_for(connection)
    with pytest.raises(history_module().HistoryUnavailable) as caught:
        session.search("Frieren")
    assert str(caught.value) == "history read unavailable"
    assert "secret" not in str(caught.value)
    assert caught.value.__suppress_context__
    assert session.public_context()["status"] == "unavailable"
    assert_closed(connection, cursor="cursor" not in fail_at)
    assert len(connection.queries) <= 1


def test_factory_failure_is_not_empty_success():
    def failing_factory():
        raise RuntimeError("postgresql://secret/password")
    session = history_module().HistorySession(connection_factory=failing_factory)
    with pytest.raises(history_module().HistoryUnavailable, match="^history read unavailable$"):
        session.search("Frieren")
    assert session.public_context()["status"] == "unavailable"


def test_failed_search_retains_prior_partial_context_but_never_adds_failed_rows():
    connections = iter([RecordingConnection([summary_row()]),
                        RecordingConnection([summary_row("failed")], fail_at={"close"})])
    session = history_module().HistorySession(connection_factory=lambda: next(connections))
    session.search("Frieren")
    with pytest.raises(history_module().HistoryUnavailable):
        session.search("Blue Lock")
    context = session.public_context()
    assert context["status"] == "unavailable"
    assert [row["slug"] for row in context["articles"]] == ["frieren-season-2"]


def test_default_connection_has_dedicated_readonly_timeouts(monkeypatch):
    module = history_module()
    import psycopg2
    import database
    calls = []
    connection = RecordingConnection([])
    monkeypatch.setattr(database, "DATABASE_URL", "offline-dsn")
    monkeypatch.setattr(database, "get_connection", lambda: pytest.fail("shared pool used"))
    monkeypatch.setattr(psycopg2, "connect", lambda *args, **kwargs: calls.append((args, kwargs)) or connection)
    assert module.HistorySession().search("Frieren") == []
    assert calls == [(("offline-dsn",), {"connect_timeout": 5,
        "options": "-c default_transaction_read_only=on -c statement_timeout=3000 -c lock_timeout=1000"})]
    assert_closed(connection)


def body_session(*body_results, language="en", fail_at=None):
    search = RecordingConnection([summary_row()])
    body = RecordingConnection(*body_results, fail_at=fail_at)
    connections = iter([search, body])
    session = history_module().HistorySession(connection_factory=lambda: next(connections), language=language)
    session.search("Frieren")
    return session, search, body


def published_state(**overrides):
    return dict(status="published", updated_at=summary_row()["updated_at"], **overrides)


def body_row(**overrides):
    return summary_row(content="<p>Public body</p>", content_length=18, published_at=None, **overrides)


def test_unobserved_body_read_never_queries_and_summary_does_not_load_body():
    connection = RecordingConnection([summary_row()])
    session = session_for(connection)
    assert callable(getattr(session, "get_site_article", None)), "on-demand body API missing"
    assert session.get_site_article("unobserved") == {"status": "not_observed", "result": None}
    assert connection.queries == []
    session.search("Frieren")
    assert len(connection.queries) == 1 and "content" not in connection.queries[0][0].lower()
    state = session.target_state("frieren-season-2")
    assert state["body_read"] is False and state["body_complete"] is False
    assert not state.get("content")
    assert session.target_state("unknown") is None


@pytest.mark.parametrize("row,status", [(None, "not_found"), ({"status": "draft"}, "not_public"),
    ({"status": "archived"}, "not_public")])
def test_missing_or_private_state_never_loads_body(row, status):
    session, _, connection = body_session(row)
    assert callable(getattr(session, "get_site_article", None)), "on-demand body API missing"
    assert session.get_site_article("frieren-season-2") == {"status": status, "result": None}
    assert len(connection.queries) == 1
    assert "content" not in connection.queries[0][0].lower()
    assert_closed(connection)


def test_body_read_rechecks_publication_and_handles_concurrent_unpublish():
    session, _, connection = body_session(published_state(), None, {"status": "draft"})
    assert callable(getattr(session, "get_site_article", None)), "on-demand body API missing"
    assert session.get_site_article("frieren-season-2") == {"status": "not_public", "result": None}
    assert "status = 'published'" in connection.queries[1][0]
    assert not session.target_state("frieren-season-2")["body_read"]


def test_concurrent_version_change_is_stale_not_misreported_as_private():
    session, _, connection = body_session(published_state(), None,
        {"status": "published", "updated_at": datetime(2026, 2, 2)})
    assert session.get_site_article("frieren-season-2") == {"status": "stale", "result": None}
    assert len(connection.queries) == 3
    assert "content" not in connection.queries[-1][0].lower()
    assert not session.target_state("frieren-season-2")["body_read"]


@pytest.mark.parametrize("language", ["en", "zh", "ja", "ko"])
def test_body_sql_is_parameterized_selected_language_only_and_hard_bounded(language):
    session, _, connection = body_session(published_state(), body_row(), language=language)
    assert callable(getattr(session, "get_site_article", None)), "on-demand body API missing"
    public = session.get_site_article("frieren-season-2")
    sql, params = connection.queries[1]
    assert public["slug"] == "frieren-season-2" and public["content"] == "<p>Public body</p>"
    assert not public["truncated"]
    assert "left(" in sql.lower() and "char_length(" in sql.lower()
    assert "select *" not in sql.lower() and "translations::text" not in sql.lower()
    assert "a.translations->%s->>'html_content'" in sql
    assert all("->'%s'" % code not in sql for code in ("en", "zh", "ja", "ko"))
    assert language in params and "frieren-season-2" in params
    assert "updated_at IS NOT DISTINCT FROM %s" in sql
    assert "updated_at" not in public and "published_at" not in public
    state = session.target_state("frieren-season-2")
    assert state["original_date"] == summary_row()["date"]
    assert state["updated_at"] == summary_row()["updated_at"]
    assert state["body_read"] and state["body_complete"]
    state["content"] = "mutated"
    assert session.target_state("frieren-season-2")["content"] == public["content"]


def test_summary_version_change_cannot_rebind_body_authorization():
    newer = datetime(2026, 2, 2)
    session, _, connection = body_session({"status": "published", "updated_at": newer})
    assert callable(getattr(session, "get_site_article", None)), "on-demand body API missing"
    assert session.get_site_article("frieren-season-2") == {"status": "stale", "result": None}
    assert len(connection.queries) == 1
    assert session.target_state("frieren-season-2")["updated_at"] == summary_row()["updated_at"]
    assert not session.target_state("frieren-season-2")["body_complete"]


def test_partial_raw_body_and_json_clipping_are_never_marked_complete():
    text = '\\"\n动画' * 4000
    row = summary_row(content=text, content_length=len(text) + 100)
    session, _, _ = body_session(published_state(), row)
    assert callable(getattr(session, "get_site_article", None)), "on-demand body API missing"
    public = session.get_site_article("frieren-season-2")
    assert public["truncated"] is True
    assert session.target_state("frieren-season-2")["body_read"] is True
    assert session.target_state("frieren-season-2")["body_complete"] is False
    assert len(public["content"]) < len(text)


def test_complete_sql_fragment_can_still_be_partial_json_and_review_evidence():
    from review_protocol import make_observation
    text = '\\' * 9000
    session, _, _ = body_session(published_state(), summary_row(content=text, content_length=len(text)))
    public = session.get_site_article("frieren-season-2")
    state = session.target_state("frieren-season-2")
    assert state["db_body_complete"] is True and state["body_complete"] is False
    assert public["truncated"] is True and len(public["content"]) < len(text)
    action = {"action": "get_site_article", "arguments": {"slug": "frieren-season-2"}, "reason": "Read compared page"}
    observation = make_observation(action, public, "history-1", 48000)
    assert observation["status"] == "ok" and observation["scope"] == "partial"
    assert observation["truncated"] is True


def test_empty_published_body_is_successful_complete_read_not_not_found():
    session, _, _ = body_session(published_state(), summary_row(content="", content_length=0))
    assert callable(getattr(session, "get_site_article", None)), "on-demand body API missing"
    public = session.get_site_article("frieren-season-2")
    assert public["content"] == "" and public["truncated"] is False
    assert session.target_state("frieren-season-2")["body_complete"] is True


@pytest.mark.parametrize("fail_at", [{"fetchone"}, {"cursor_close"}, {"rollback"}, {"close"}])
def test_body_failures_are_sanitized_and_do_not_authorize_target(fail_at):
    session, _, connection = body_session(published_state(), body_row(), fail_at=fail_at)
    assert callable(getattr(session, "get_site_article", None)), "on-demand body API missing"
    with pytest.raises(history_module().HistoryUnavailable, match="^history read unavailable$"):
        session.get_site_article("frieren-season-2")
    assert not session.target_state("frieren-season-2")["body_read"]
    assert_closed(connection)
