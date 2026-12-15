"""Transactional database boundary: no real database, model or search calls."""
import asyncio
import copy
import json
import math
import re
from datetime import datetime, timezone

import pytest
import database
import publisher
from test_agentic_publisher import setup, dossier, review, Connection, Cursor
from ai_quality_judge import article_review_fingerprint
from review_protocol import ReviewUnavailable, make_observation


def tool_diagnostic(article):
    observation = make_observation(
        dict(action="fetch_url", arguments={"url": "https://example.com/news"}, reason="Verify fact"),
        dict(url="https://example.com/news", text="Confirmed public fact"), "review-1", 48000)
    return dict(review_actions=[observation], verification_refs=[],
                budget_usage=dict(model_calls=2, tool_calls=1), prompt_version="judge-tools-v2",
                article_fingerprint=article_review_fingerprint(article), model_name="independent-model",
                failure_category="model_request_failed")


class StateCursor(Cursor):
    def __enter__(self):
        super().__enter__()
        self.conn.before_private = copy.deepcopy((self.conn.runs, self.conn.audits, self.conn.observations))
        return self

    def execute(self, sql, params=None):
        previous = copy.deepcopy(self.conn.rows.get(params[0])) if params and "INSERT INTO articles" in sql else None
        super().execute(sql, params)
        if "INSERT INTO articles" in sql and self.row is not None and "published_at" in sql:
            stored = self.conn.rows[params[0]]
            stored["published_at"] = (previous or {}).get("published_at") or (
                datetime.now(timezone.utc) if stored["status"] == "published" else None)
            self.row = self._row(stored)
        elif "INSERT INTO agent_research_runs" in sql:
            if self.conn.fail_archive: raise RuntimeError("archive failed")
            columns = re.search(r"agent_research_runs\s*\((.*?)\)\s*VALUES", sql, re.S).group(1)
            run = dict(zip([x.strip() for x in columns.split(",")], params))
            for field in ("dossier", "public_candidate"):
                run[field] = json.loads(run[field])
            self.conn.runs[len(self.conn.runs) + 1] = run
            self.row = (len(self.conn.runs),)
        elif "INSERT INTO article_quality_audits" in sql:
            columns = re.search(r"article_quality_audits\s*\((.*?)\)\s*VALUES", sql, re.S).group(1)
            self.conn.audits.append(dict(zip([x.strip() for x in columns.split(",")], params)))
        elif "FROM article_quality_audits" in sql:
            audit = next((a for a in reversed(self.conn.audits) if a["article_slug"] == params[0]), None)
            selected = re.search(r"SELECT (.*?) FROM article_quality_audits", sql, re.S).group(1)
            keys = [key.strip() for key in selected.split(",")]
            def value(key):
                raw = audit.get(key)
                if key in ("audit_payload", "dimensions", "vetoes", "reasons", "top_fixes", "judge_evidence", "required_changes") and isinstance(raw, str):
                    return json.loads(raw)
                return raw
            self.row = tuple(value(key) for key in keys) if audit else None
        elif "FROM agent_research_runs" in sql:
            run = self.conn.runs.get(params[0])
            self.row = (run["dossier"],) if run else None
        elif "FROM articles" in sql and "status = 'draft'" in sql and "slug = %s" in sql:
            article = self.conn.rows.get(params[0])
            self.row = self._row(article) if article and article["status"] == "draft" else None
        elif "INSERT INTO article_indexing_observations" in sql:
            columns = re.search(r"article_indexing_observations\s*\((.*?)\)\s*VALUES", sql, re.S).group(1)
            item = dict(zip([x.strip() for x in columns.split(",")], params))
            key = (item["article_slug"], item["inspected_url"], item["age_bucket_days"])
            if key not in self.conn.observations:
                self.conn.observations[key] = item
                self.row = (len(self.conn.observations),)
        elif "FROM article_indexing_observations" in sql:
            self.all_rows = [key for key in self.conn.observations if key[0] in params[0]]
        elif "FROM articles" in sql and "status = 'published'" in sql and not params:
            self.all_rows = [self._row(a) for a in self.conn.rows.values() if a["status"] == "published"]

    def fetchall(self):
        result = getattr(self, "all_rows", [])
        self.all_rows = []
        return result


class StateConnection(Connection):
    def __init__(self):
        super().__init__()
        self.cur = StateCursor(self)
        self.runs, self.audits, self.observations = {}, [], {}
        self.before_private = ({}, [], {})
        self.fail_archive = False
    def rollback(self):
        super().rollback()
        self.runs, self.audits, self.observations = copy.deepcopy(self.before_private)


@pytest.fixture
def state_setup(monkeypatch, setup):
    article, _, pushes = setup
    conn = StateConnection()
    monkeypatch.setattr(publisher, "get_connection", lambda: conn)
    import importlib.util
    if importlib.util.find_spec("agent_persistence"):
        import agent_persistence
        monkeypatch.setattr(publisher, "save_research_run", agent_persistence.save_research_run)
        monkeypatch.setattr(agent_persistence, "get_connection", lambda: conn)
        monkeypatch.setattr(agent_persistence, "release_connection", lambda c: None)
    return article, conn, pushes


class SchemaCursor:
    def __init__(self, conn): self.conn = conn
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def execute(self, sql, params=None):
        if self.conn.fail and self.conn.fail in sql:
            raise RuntimeError("migration failed")
        create = re.search(r"CREATE TABLE IF NOT EXISTS (\w+)\s*\((.*)\);", sql, re.S)
        if create:
            table, body = create.groups()
            if table not in self.conn.pending:
                self.conn.pending[table] = {line.strip().split()[0]: line.strip()
                                            for line in body.splitlines() if line.strip()}
        alter = re.search(r"ALTER TABLE (\w+)\s+ADD COLUMN (IF NOT EXISTS )?(\w+) (.*?);", sql, re.S)
        if alter:
            table, safe, column, definition = alter.groups()
            if column in self.conn.pending[table] and not safe:
                raise RuntimeError("duplicate column")
            self.conn.pending[table].setdefault(column, definition.strip())
        drop = re.search(r"ALTER TABLE (\w+) ALTER COLUMN (\w+) DROP NOT NULL", sql)
        if drop:
            table, column = drop.groups()
            self.conn.pending[table][column] = self.conn.pending[table][column].replace("NOT NULL", "")


class SchemaConnection:
    def __init__(self, existing=False):
        self.committed = ({"articles": {key: "old" for key in ("translations", "schema_data", "likes_count", "comments_count")},
                           "analytics": {"ip_address": "old"}, "scraped_news": {"extra_images": "old"}}
                          if existing else {})
        self.pending = copy.deepcopy(self.committed)
        self.fail = None
        self.commits = self.rollbacks = 0
    def cursor(self): return SchemaCursor(self)
    def commit(self): self.committed = copy.deepcopy(self.pending); self.commits += 1
    def rollback(self): self.pending = copy.deepcopy(self.committed); self.rollbacks += 1
    def close(self): raise AssertionError("pool connection must be released")


@pytest.mark.parametrize("existing", [False, True])
def test_init_schema_is_transactional_idempotent(monkeypatch, existing):
    conn = SchemaConnection(existing)
    released = []
    monkeypatch.setattr(database, "get_connection", lambda: conn)
    monkeypatch.setattr(database, "release_connection", released.append)
    database.init_db()
    first = copy.deepcopy(conn.committed)
    database.init_db()
    assert conn.committed == first
    assert conn.commits == 2 and conn.rollbacks == 0
    assert released == [conn, conn]
    assert "agent_research_runs" in first
    assert "article_indexing_observations" in first
    assert "TIMESTAMPTZ" in first["agent_research_runs"]["created_at"]
    assert "TIMESTAMPTZ" in first["articles"]["published_at"]
    assert "NOT NULL" not in first["article_quality_audits"]["score"]
    assert {"judge_evidence", "research_run_id", "audit_payload", "article_fingerprint", "model_name"} <= set(first["article_quality_audits"])


def test_init_schema_failure_rolls_back_and_raises(monkeypatch):
    conn = SchemaConnection()
    conn.fail = "CREATE TABLE IF NOT EXISTS system_logs"
    released = []
    monkeypatch.setattr(database, "get_connection", lambda: conn)
    monkeypatch.setattr(database, "release_connection", released.append)
    with pytest.raises(RuntimeError, match="migration failed"): database.init_db()
    assert conn.committed == conn.pending == {}
    assert conn.commits == 0 and conn.rollbacks == 1 and released == [conn]


def test_unavailable_audit_has_null_score_and_preserves_private_diagnostics(setup):
    article, conn, pushes = setup
    saved = publisher.save_draft(article)
    sql, params = next(q for q in conn.cur.queries if "INSERT INTO article_quality_audits" in q[0])
    columns = re.search(r"article_quality_audits\s*\((.*?)\)\s*VALUES", sql, re.S).group(1)
    stored = dict(zip([x.strip() for x in columns.split(",")], params))
    assert stored["score"] is None
    assert json.loads(stored["dimensions"]) == {}
    assert stored["model_name"] is None and stored["recommended_action"] is None
    assert json.loads(stored["audit_payload"])["diagnostic_type"] == "quality_unavailable"
    assert saved["status"] == "draft" and not pushes


def test_complete_ai_audit_round_trips_private_evidence(setup):
    article, conn, _ = setup
    audit = review(article)
    audit["research_run_id"] = 4
    publisher.publish_article(article)
    sql, params = next(q for q in conn.cur.queries if "INSERT INTO article_quality_audits" in q[0])
    columns = re.search(r"article_quality_audits\s*\((.*?)\)\s*VALUES", sql, re.S).group(1)
    stored = dict(zip([x.strip() for x in columns.split(",")], params))
    assert stored["research_run_id"] == 4
    assert stored["model_name"] == audit["model_name"]
    assert stored["evaluated_at"] == audit["evaluated_at"]
    assert json.loads(stored["judge_evidence"]) == audit["judge_evidence"]
    assert json.loads(stored["audit_payload"])["binding_valid"] is True
    assert stored["article_fingerprint"] == audit["article_fingerprint"]


@pytest.mark.parametrize("failure", ["writer", "save", "abandon", "archive"])
def test_research_committed_before_writer_and_survives_failure(monkeypatch, state_setup, failure):
    article, conn, _ = state_setup
    assert hasattr(publisher, "save_research_run"), "independent archive boundary missing"
    processed = []
    info = dossier("ABANDON" if failure == "abandon" else "WRITE_NEW")
    info.update(prompt_version="research-real-v1", research_model="research-model",
                research_actions=[{"action": "fetch_url", "observed": "fact"}])
    class Generator:
        async def _research_candidate(self, item, peers=None, *, history_session): return info
        async def generate_article(self, *args, **kwargs):
            assert conn.commits == 1 and conn.runs[1]["dossier"] == info
            if failure in ("archive", "abandon"): raise AssertionError("writer forbidden")
            if failure == "writer": raise RuntimeError("writer unavailable")
            result = copy.deepcopy(article)
            review(result)
            conn.fail_audit = True
            return result
    conn.fail_archive = failure == "archive"
    monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
    monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: dict(id=20, title="candidate"))
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", lambda item, expected_hash: processed.append(item))
    assert asyncio.run(publisher.run_pipeline(authorized=True, generator_factory=Generator)) == []
    assert not conn.rows
    if failure == "archive":
        assert not conn.runs and not processed
    else:
        assert conn.commits == 1 and conn.runs[1]["candidate_id"] == 20
        assert conn.runs[1]["dossier"] == info
        assert conn.runs[1]["prompt_version"] == "research-real-v1"
        assert conn.runs[1]["model_name"] == "research-model"
        assert processed == ([20] if failure == "abandon" else [])


def test_saved_article_and_unavailable_draft_reference_real_run(monkeypatch, state_setup):
    article, conn, _ = state_setup
    assert hasattr(publisher, "save_research_run"), "archive missing"
    info = dossier()
    info["prompt_version"] = "research-v1"
    info["research_model"] = "research-model"
    class Generator:
        async def _research_candidate(self, *args, **kwargs): return info
        async def generate_article(self, *args, **kwargs):
            error = publisher.AgentContractError("judge unavailable")
            error.article = copy.deepcopy(article)
            raise error
    monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
    monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: dict(id=21))
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", lambda item, expected_hash: None)
    saved = asyncio.run(publisher.run_pipeline(authorized=True, generator_factory=Generator))[0]
    assert conn.commits == 2 and conn.runs[1]
    assert saved["quality_audit"]["research_run_id"] == 1
    assert conn.audits[0]["research_run_id"] == 1
    assert hasattr(publisher, "get_draft_review_context")
    context = publisher.get_draft_review_context(saved["slug"])
    assert context["research_dossier"] == info and context["research_run_id"] == 1
    assert context["quality_audit"]["verdict"] == "UNAVAILABLE"
    assert context["content"] == article["content"]
    assert "updated_at" in context
    public = publisher._map_row(Cursor._row(conn.rows[saved["slug"]]), publisher.ARTICLE_COLUMNS)
    assert not {"quality_audit", "research_dossier", "research_run_id", "updated_at", "published_at", "_update_target"} & public.keys()


@pytest.mark.parametrize("mutation", [None, "optional_json", "body"])
def test_pipeline_tool_failure_keeps_trusted_private_trace(monkeypatch, state_setup, mutation):
    article, conn, pushes = state_setup
    diagnostic = tool_diagnostic(article)
    calls = []
    class Generator:
        async def _research_candidate(self, *args, **kwargs):
            return dict(dossier(), prompt_version="research-v1", research_model="research-model")
        async def generate_article(self, *args, **kwargs):
            calls.append(1)
            error = ReviewUnavailable("provider failed: secret-key postgres://secret:password@host/db")
            error.review_diagnostic = dict(diagnostic, score=100, verdict="SHIP", evaluated_at="forged",
                                           raw_error="postgres://secret:password@host/db", api_key="secret-key")
            error.article = copy.deepcopy(article)
            review(error.article)  # a stale old vote must never survive this failure
            if mutation == "optional_json": error.article["schema_data"]["unsafe"] = float("nan")
            if mutation == "body": error.article["content"] += " changed during review"
            raise error
    monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
    monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: dict(id=22))
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", lambda item, expected_hash: None)
    saved = asyncio.run(publisher.run_pipeline(authorized=True, generator_factory=Generator))[0]
    assert calls == [1] and not pushes and saved["status"] == "draft"
    audit = publisher.get_draft_review_context(saved["slug"])["quality_audit"]
    for key, value in diagnostic.items(): assert audit[key] == value
    assert audit["score"] is None and audit["verdict"] == "UNAVAILABLE"
    assert audit["review_available"] is False and audit["binding_valid"] is False
    assert audit["review_binding_matches"] is (mutation is None)
    assert audit["research_run_id"] == 1 and audit["evaluated_at"] != "forged"
    assert "secret" not in json.dumps(audit)
    assert conn.rows[saved["slug"]]["content"].startswith(article["content"])
    public = publisher._map_row(Cursor._row(conn.rows[saved["slug"]]), publisher.ARTICLE_COLUMNS)
    assert not set(diagnostic) & public.keys()
    assert "_server_review_diagnostic" not in conn.rows[saved["slug"]]
    if mutation == "optional_json":
        assert "invalid_optional_json" in audit["technical_blockers"]


def test_success_tool_audit_round_trips_without_public_exposure(state_setup):
    article, conn, _ = state_setup
    diagnostic = tool_diagnostic(article)
    trace = {key: diagnostic[key] for key in ("review_actions", "verification_refs", "budget_usage")}
    trace["verification_refs"] = [dict(observation_id="review-1", claim="Confirmed public fact", scope="full")]
    review(article).update(trace)
    saved = publisher.save_draft(article)
    audit = publisher.get_draft_review_context(saved["slug"])["quality_audit"]
    for key, value in trace.items(): assert audit[key] == value
    assert audit["review_available"] is True
    public = publisher.public_article_payload(saved)
    assert not set(trace) & public.keys() and "quality_audit" not in public
    assert not set(trace) & publisher._map_row(Cursor._row(conn.rows[saved["slug"]]), publisher.ARTICLE_COLUMNS).keys()


@pytest.mark.parametrize("mutation", ["body", "optional_json"])
def test_server_success_trace_survives_later_review_invalidation(monkeypatch, state_setup, mutation):
    from generator import AIGenerator
    from agent_contracts import DIMENSION_WEIGHTS
    import review_tools
    article, conn, pushes = state_setup
    article["technical_publish_gate"] = publisher.check_publish_eligibility(article)
    generator = AIGenerator.__new__(AIGenerator)
    generator.settings = {"text_pro_model": "server-model"}
    class Tools:
        def fetch_url(self, url): return dict(url=url, text="Confirmed public fact")
    monkeypatch.setattr(review_tools, "ReviewTools", Tools)
    responses = iter([
        dict(action="fetch_url", arguments={"url": "https://example.com/news"}, reason="Verify public fact"),
        dict(action="finish_review", reason="Independent conclusion", arguments={"judgment": dict(
            verdict="SHIP", recommended_action="PUBLISH", indexing_value_summary="Verified fact",
            required_changes=[], dimensions={key: dict(score=12, reason="Verified", evidence=["source"])
                                             for key in DIMENSION_WEIGHTS},
            verification_refs=[dict(observation_id="review-1", claim="Confirmed public fact", scope="full")])}),
    ])
    async def model(*args, **kwargs): return next(responses)
    generator._review_model_call = model
    original = asyncio.run(generator._judge_article(article, dossier(), []))
    article["quality_audit"] = original
    if mutation == "body": article["content"] += " Unreviewed edit"
    else: article["schema_data"]["unsafe"] = float("nan")
    saved = publisher.publish_article(article)
    audit = publisher.get_draft_review_context(saved["slug"])["quality_audit"]
    for key in ("review_actions", "verification_refs", "budget_usage", "article_fingerprint", "prompt_version", "model_name"):
        assert audit[key] == original[key]
    assert audit["review_actions"][0]["status"] == "ok"
    assert audit["review_available"] is False and audit["binding_valid"] is False
    assert audit["review_binding_matches"] is False
    assert audit["score"] is None and audit["verdict"] == "UNAVAILABLE"
    assert saved["status"] == "draft" and not pushes
    assert "_server_review_trace" not in conn.rows[saved["slug"]]


def test_observation_duplicate_retains_first_time_and_null_raw(state_setup):
    _, conn, _ = state_setup
    assert hasattr(publisher, "save_indexing_observation"), "observation repository missing"
    first = dict(article_slug="canonical", inspected_url="https://example.com/en/post/canonical",
                 age_bucket_days=3, verdict="NEUTRAL", normalized_state="not_indexed",
                 inspected_at=datetime(2026, 9, 30, tzinfo=timezone.utc))
    assert publisher.save_indexing_observation(first) == 1
    assert publisher.save_indexing_observation(dict(first, verdict="PASS", raw_result={},
                                                   inspected_at=datetime.now(timezone.utc))) is None
    stored = next(iter(conn.observations.values()))
    assert stored["inspected_at"] == first["inspected_at"]
    assert stored["verdict"] == "NEUTRAL" and stored["raw_result"] is None
    assert stored["coverage_state"] is None and stored["last_crawl_time"] is None


def test_inspection_targets_use_real_publish_time_and_only_indexable_locales(state_setup):
    article, conn, _ = state_setup
    assert hasattr(publisher, "list_published_inspection_targets"), "inspection targets missing"
    actual = datetime(2026, 9, 1, tzinfo=timezone.utc)
    for locale in article["translations"].values(): locale["seo_reviewed"] = True
    conn.rows["canonical"] = dict(article, slug="canonical", published_at=actual)
    conn.rows["modified"] = dict(article, slug="modified", translations={"en": dict(article["translations"]["en"], seo_reviewed=False)})
    conn.rows["draft"] = dict(article, slug="draft", status="draft")
    targets = publisher.list_published_inspection_targets()
    assert len(targets) == 2
    assert all(t["article_slug"] == "canonical" and t["published_at"] == actual for t in targets)
    assert {t["inspected_url"].split("/")[-3] for t in targets} == {"en", "zh"}
    assert all(t["observed_buckets"] == [] for t in targets)


def test_inspection_targets_batch_observations_not_one_query_per_url(state_setup):
    article, conn, _ = state_setup
    for locale in article["translations"].values(): locale["seo_reviewed"] = True
    for n in range(10): conn.rows[str(n)] = dict(article, slug=str(n))
    from seo_indexer import article_url_for_slug
    conn.observations[("0", article_url_for_slug("0", "en"), 3)] = {}
    targets = publisher.list_published_inspection_targets()
    observation_queries = [q for q in conn.cur.queries if "FROM article_indexing_observations" in q[0]]
    assert len(observation_queries) == 1
    assert next(t for t in targets if t["article_slug"] == "0" and "/en/" in t["inspected_url"])["observed_buckets"] == [3]
    assert all(t["published_at"] is None for t in targets), "legacy dates must remain unknown"


@pytest.mark.parametrize("failure", ["audit", "commit"])
def test_private_audit_and_article_rollback_together_after_independent_archive(state_setup, failure):
    article, conn, pushes = state_setup
    info = dict(dossier(), prompt_version="research-v1", research_model="research-model")
    run_id = publisher.save_research_run(dict(id=40), info)
    article["research_run_id"] = run_id
    review(article)["research_run_id"] = run_id
    setattr(conn, "fail_" + failure, True)
    with pytest.raises(RuntimeError): publisher.publish_article(article)
    assert not conn.rows and not conn.audits and not pushes
    assert conn.runs[run_id]["dossier"] == info and conn.commits == 1


def test_known_first_publish_timestamp_is_actual_and_draft_timestamp_is_null(state_setup):
    article, conn, _ = state_setup
    article["date"] = "2025-01-02"
    publisher.save_draft(article)
    assert conn.rows[article["slug"]]["published_at"] is None
    before = datetime.now(timezone.utc)
    reviewed = dict(article, status="published")
    review(reviewed)
    publisher.publish_article(reviewed)
    assert before <= conn.rows[article["slug"]]["published_at"] <= datetime.now(timezone.utc)
    assert conn.rows[article["slug"]]["published_at"].date().isoformat() != article["date"]


def test_legacy_internal_audit_keeps_real_fields_without_inventing_ai_metadata(state_setup):
    article, conn, _ = state_setup
    conn.rows[article["slug"]] = dict(article, status="draft", updated_at="legacy-v1")
    original_time = "2024-03-02T00:00:00"
    conn.audits.append(dict(article_slug=article["slug"], score=74, verdict="REVIEW", dimensions={"old": 1},
                            vetoes=[], reasons=["Old diagnostic"], top_fixes=["Old fix"], model_version="content-quality-v1",
                            evaluated_at=original_time, audit_payload=None, research_run_id=None,
                            prompt_version=None, model_name=None, recommended_action=None))
    context = publisher.get_draft_review_context(article["slug"])
    audit = context["quality_audit"]
    assert audit is not None and audit["score"] == 74 and audit["verdict"] == "REVIEW"
    assert audit["evaluated_at"] == original_time and audit["model_version"] == "content-quality-v1"
    assert audit["prompt_version"] is audit["model_name"] is audit["recommended_action"] is None
    assert context["research_dossier"] is None and context["research_run_id"] is None


@pytest.mark.parametrize("field,value", [("evaluated_at", "nonsense"), ("prompt_version", {}), ("model_name", [])])
def test_invalid_original_review_metadata_preserves_unavailable_actual_draft(setup, field, value):
    article, _, pushes = setup
    review(article)[field] = value
    saved = publisher.publish_article(article)
    assert saved["status"] == "draft" and saved["content"] == article["content"]
    assert saved["quality_audit"]["verdict"] == "UNAVAILABLE" and not pushes


def invalid_research_metadata(field, limit, kind):
    info = dict(dossier(), prompt_version="research-v1", research_model="actual-research-model")
    if kind == "missing":
        info.pop(field)
    else:
        info[field] = {"none": None, "empty": "", "whitespace": " \t ", "number": 7,
                       "object": {}, "array": [], "bool": True, "oversized": "x" * (limit + 1)}[kind]
    return info


@pytest.mark.parametrize("field,limit", [("prompt_version", 80), ("research_model", 120)])
@pytest.mark.parametrize("kind", ["missing", "none", "empty", "whitespace", "number", "object", "array", "bool", "oversized"])
def test_archive_invalid_provenance_rejected_before_borrowing_connection(monkeypatch, state_setup, field, limit, kind):
    _, conn, _ = state_setup
    import agent_persistence
    borrowed = []
    monkeypatch.setattr(agent_persistence, "get_connection", lambda: borrowed.append(conn) or conn)
    with pytest.raises(publisher.AgentContractError):
        publisher.save_research_run(dict(id=80), invalid_research_metadata(field, limit, kind))
    assert not borrowed and not conn.cur.queries and not conn.runs and conn.commits == 0


def test_archive_rejects_nonfinite_dossier_values_before_database_write(monkeypatch, state_setup):
    _, conn, _ = state_setup
    import agent_persistence
    borrowed = []
    monkeypatch.setattr(agent_persistence, "get_connection", lambda: borrowed.append(conn) or conn)
    info = dict(dossier(), prompt_version="research-v1", research_model="research-model")
    info["agent_private_observation"] = {"confidence": math.nan}
    with pytest.raises((ValueError, TypeError)):
        publisher.save_research_run(dict(id=82), info)
    assert not borrowed and not conn.cur.queries and not conn.runs and conn.commits == 0


@pytest.mark.parametrize("field,limit", [("prompt_version", 80), ("research_model", 120)])
@pytest.mark.parametrize("kind", ["missing", "none", "empty", "whitespace", "number", "object", "array", "bool", "oversized"])
def test_pipeline_invalid_archive_provenance_stops_before_writer_or_archive_db(monkeypatch, state_setup, field, limit, kind):
    _, conn, pushes = state_setup
    import agent_persistence
    archive_connections, writes, processed = [], [], []
    monkeypatch.setattr(agent_persistence, "get_connection", lambda: archive_connections.append(conn) or conn)
    class Generator:
        async def _research_candidate(self, *args): return invalid_research_metadata(field, limit, kind)
        async def generate_article(self, *args, **kwargs):
            writes.append("writer entered")
            raise RuntimeError("must not write without provenance")
    monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
    monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: dict(id=80))
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", lambda item, expected_hash: processed.append(item))
    assert asyncio.run(publisher.run_pipeline(authorized=True, generator_factory=Generator)) == []
    assert not archive_connections and not writes and not processed and not pushes
    assert not conn.runs and not conn.rows and not conn.audits and conn.commits == 0


def test_archive_accepts_exact_metadata_limits_without_inventing_or_replacing_values(state_setup):
    _, conn, _ = state_setup
    info = dict(dossier(), prompt_version="p" * 80, research_model="m" * 120)
    run_id = publisher.save_research_run(dict(id=81), info)
    assert conn.runs[run_id]["prompt_version"] == info["prompt_version"]
    assert conn.runs[run_id]["model_name"] == info["research_model"]
    assert conn.runs[run_id]["dossier"] == info
