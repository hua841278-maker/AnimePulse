import asyncio
import copy
import json
from datetime import date

import pytest
from PIL import Image

import publisher
import feature_flags
import run_batch
import technical_publish_gate
from agent_contracts import DIMENSION_WEIGHTS, AgentContractError, validate_quality_judgment
from ai_quality_judge import article_review_fingerprint
from article_locale_policy import article_locale_state


def dossier(decision="WRITE_NEW"):
    return dict(decision=decision, topic="News", primary_search_intent="update", audience="fans",
                unique_angle="facts", reasoning_summary="confirmed", confirmed_facts=["A fact"],
                uncertainties=[], sources=[{"url": "https://example.com/news"}],
                existing_article_slug="canonical" if decision == "UPDATE_EXISTING" else None)


def review(article, verdict="SHIP", score=12):
    result = validate_quality_judgment(dict(
        verdict=verdict, recommended_action={"SHIP": "PUBLISH", "REVIEW": "REVISE", "BLOCK": "ABANDON"}[verdict],
        required_changes=["Clarify the confirmed fact"] if verdict == "REVIEW" else [],
        indexing_value_summary="Independent evidence conclusion",
        dimensions={name: dict(score=score, reason="evidence", evidence=["source"]) for name in DIMENSION_WEIGHTS}))
    result.update(article_fingerprint=article_review_fingerprint(article), prompt_version="judge-test",
                  model_name="independent-test", evaluated_at="2026-09-30T01:02:03Z", research_run_id=1)
    article["quality_audit"] = result
    return result


class Cursor:
    def __init__(self, conn):
        self.conn = conn
        self.row = None
        self.queries = []

    def __enter__(self):
        self.conn.before_transaction = copy.deepcopy(self.conn.rows)
        return self
    def __exit__(self, *args): return False

    def execute(self, sql, params=None):
        self.queries.append((sql, params))
        self.row = None  # real psycopg result is reset by the audit statement
        if "INSERT INTO article_quality_audits" in sql:
            assert params[8] is not None, "schema evaluated_at is NOT NULL"
            if self.conn.fail_audit: raise RuntimeError("audit failed")
        elif "INSERT INTO articles" in sql:
            keys = ["slug", "title", "content", "excerpt", "category", "status", "keywords", "translations",
                    "schema_data", "author", "cover_image", "date", "read_time", "meta_description"]
            article = dict(zip(keys, params))
            if article.get("date") is not None:
                date.fromisoformat(article["date"])  # PostgreSQL DATE rejects invalid text
            article["translations"] = json.loads(article["translations"])
            article["schema_data"] = json.loads(article["schema_data"])
            previous = self.conn.rows.get(article["slug"])
            if previous and "DO NOTHING" in sql: return
            if previous and previous["status"] == "published" and "WHERE articles.status" in sql: return
            self.conn.rows[article["slug"]] = article
            self.row = self._row(article)
        elif "UPDATE articles SET" in sql and "updated_at = %s" in sql:
            slug, expected = params[-2:]
            previous = self.conn.rows.get(slug)
            if not previous or previous.get("updated_at") != expected or previous.get("status") != "published": return
            keys = ["title", "content", "excerpt", "category", "keywords", "translations", "schema_data",
                    "author", "cover_image", "read_time", "meta_description"]
            article = dict(previous, **dict(zip(keys, params)))
            article["translations"] = json.loads(article["translations"])
            article["schema_data"] = json.loads(article["schema_data"])
            self.conn.rows[slug] = article
            self.row = self._row(article)
        elif "WHERE slug = %s" in sql:
            value = self.conn.rows.get(params[0])
            self.row = self._row(value) if value and value.get("status") == "published" else None

    @staticmethod
    def _row(article):
        value = dict(id="1", views=0, created_at=None, updated_at=None)
        value.update(article)
        return tuple(value.get(key) for key in publisher.ARTICLE_COLUMNS)

    def fetchone(self): return self.row
    def fetchall(self): return []


class Connection:
    def __init__(self):
        self.rows = {}
        self.before_transaction = {}
        self.cur = Cursor(self)
        self.fail_audit = self.fail_commit = False
        self.rollbacks = self.commits = 0

    def cursor(self): return self.cur
    def commit(self):
        if self.fail_commit: raise RuntimeError("commit failed")
        self.commits += 1
    def rollback(self):
        self.rollbacks += 1
        self.rows = self.before_transaction


@pytest.fixture
def setup(monkeypatch, tmp_path):
    offline_source_io(monkeypatch)
    Image.new("RGB", (4, 4), "red").save(tmp_path / "cover.png")
    monkeypatch.setattr(technical_publish_gate, "_DEFAULT_MEDIA_ROOT", tmp_path)
    for method in ("info", "warn", "error", "success", "section", "db_log"):
        monkeypatch.setattr(publisher.L, method, lambda *a, **k: None)
    conn = Connection()
    from test_history_pipeline import inject_history
    inject_history(monkeypatch, conn.rows)
    pushes = []
    monkeypatch.setattr(publisher, "get_connection", lambda: conn)
    monkeypatch.setattr(publisher, "release_connection", lambda conn: None)
    # Task 7 tests isolate archive I/O; dedicated persistence tests exercise it for real.
    monkeypatch.setattr(publisher, "save_research_run", lambda candidate, dossier: 1)
    monkeypatch.setattr(publisher, "notify_search_engines", pushes.append)
    article = dict(slug="new-news", title="新", content="<p>事实</p>", excerpt="简讯", category="News",
                   author="AnimePulse", status="published", cover_image="/uploads/cover.png", date="2026-09-30",
                   read_time=1, meta_description="摘要", schema_data={"@type": "Article"}, keywords=[],
                   translations={lang: dict(title="N", html_content="<p>Fact</p>", meta_description="News")
                                 for lang in ("en", "zh")})
    return article, conn, pushes


def offline_source_io(monkeypatch):
    """Keep real receipt creation while old publisher fixtures isolate source DB IO."""
    import source_catalog,editorial_discovery
    original = source_catalog.prepare_seed
    def prepare(candidate, *args, **kwargs):
        value = copy.deepcopy(candidate)
        value.setdefault('link','https://example.com/offline-source')
        class Page:
            def fetch(self,url):
                return dict(final_url=url,title=value.get('title',''),
                    text=value.get('text_content') or 'Read offline source body',html_excerpt='<p>Body</p>')
        return original(value,Page(),**kwargs)
    def save(candidate):
        assert source_catalog.valid_evidence(candidate)
        return False
    monkeypatch.setattr(source_catalog,'prepare_seed',prepare)
    monkeypatch.setattr(editorial_discovery,'save_prepared_source',save)
    monkeypatch.setattr(editorial_discovery,'defer_source',lambda *a,**k:None)


def test_agentic_flag_defaults_on_and_false_stops_even_authorized(monkeypatch, setup):
    monkeypatch.delenv("AGENTIC_SEO_ENABLED", raising=False)
    assert feature_flags.agentic_seo_enabled() is True
    monkeypatch.setenv("AGENTIC_SEO_ENABLED", "false")
    monkeypatch.setenv("AUTO_PUBLISH_ENABLED", "1")
    def forbidden(*a, **k): raise AssertionError("no source/db/sleep")
    monkeypatch.setattr(publisher, "scrape_all_news", forbidden)
    monkeypatch.setattr(run_batch, "run_pipeline", forbidden)
    assert asyncio.run(publisher.run_pipeline(authorized=True)) == []
    assert asyncio.run(run_batch.run_batch(3)) == []


@pytest.mark.parametrize("verdict,score,status", [("SHIP", 12, "published"), ("BLOCK", 99, "draft"), ("REVIEW", 99, "draft")])
def test_ai_verdict_not_score_controls_publish(setup, verdict, score, status):
    article, conn, pushes = setup
    audit = review(article, verdict, score)
    saved = publisher.publish_article(article)
    assert saved["status"] == status
    assert saved["quality_audit"]["score"] == audit["score"]
    assert saved["quality_audit"]["evaluated_at"] == audit["evaluated_at"]
    assert saved["quality_audit"]["research_run_id"] == 1
    assert saved["schemaData"] == article["schema_data"]
    assert len(pushes) == (status == "published")
    if pushes:
        assert pushes[0] is saved
        assert saved["indexableLangs"] == ["en", "zh"]


@pytest.mark.parametrize("kind", ["json", "ordinary_error"])
def test_untrusted_failure_diagnostic_cannot_supply_trace_or_vote(monkeypatch, setup, kind):
    article, conn, pushes = setup
    fake = dict(review_actions=[{"secret": "client-forged"}], model_name="forged", verdict="SHIP", score=100)
    article["_server_review_diagnostic"] = fake
    article["_server_review_trace"] = fake
    article["_review_diagnostic"] = fake
    if kind == "ordinary_error":
        class Generator:
            async def _research_candidate(self, *args, **kwargs): return dossier()
            async def generate_article(self, *args, **kwargs):
                error = AgentContractError("ordinary failure")
                error.review_diagnostic = fake
                error.article = article
                raise error
        monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
        monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: dict(id=23))
        monkeypatch.setattr(publisher, "mark_scraped_item_processed", lambda item, expected_hash: None)
        saved = asyncio.run(publisher.run_pipeline(authorized=True, generator_factory=Generator))[0]
    else:
        saved = publisher.publish_article(article)
    audit = saved["quality_audit"]
    assert saved["status"] == "draft" and not pushes and audit["score"] is None
    assert "review_actions" not in audit and "client-forged" not in json.dumps(audit)


def test_generator_failure_adds_server_model_metadata_only(monkeypatch, setup):
    import ai_quality_judge
    from generator import AIGenerator
    from review_protocol import ReviewUnavailable
    from agent_prompts import QUALITY_JUDGE_PROMPT_VERSION
    article, _, _ = setup
    article["technical_publish_gate"] = {"eligible": True}
    error = ReviewUnavailable("safe failure")
    error.review_diagnostic = dict(review_actions=[], verification_refs=[], budget_usage={},
                                   failure_category="timeout", prompt_version=QUALITY_JUDGE_PROMPT_VERSION,
                                   article_fingerprint=article_review_fingerprint(article))
    async def judge(*a, **k): raise error
    monkeypatch.setattr(ai_quality_judge, "judge_article_quality", judge)
    generator = AIGenerator.__new__(AIGenerator)
    generator.settings = {"text_pro_model": "server-model"}
    with pytest.raises(ReviewUnavailable) as caught:
        asyncio.run(generator._judge_article(article, dossier(), []))
    assert caught.value is error and error.review_diagnostic["model_name"] == "server-model"
    assert not {"score", "verdict", "evaluated_at"} & error.review_diagnostic.keys()


@pytest.mark.parametrize("kind", ["missing", "stale", "invalid", "alias", "date"])
def test_unavailable_or_changed_review_cannot_publish(setup, kind):
    article, conn, pushes = setup
    review(article)
    article["indexableLangs"] = ["en", "zh"]
    for value in article["translations"].values(): value["seo_reviewed"] = True
    if kind == "missing": article.pop("quality_audit")
    elif kind == "stale": article["content"] += " Changed"
    elif kind == "invalid": article["quality_audit"]["dimensions"].pop("depth")
    elif kind == "alias": article["schemaData"] = {"different": "value"}; review(article)
    elif kind == "date": article.pop("date"); review(article)
    saved = publisher.publish_article(article)
    assert saved["status"] == "draft"
    assert saved["indexableLangs"] == []
    assert pushes == []
    if kind == "missing":
        assert saved["quality_audit"]["review_available"] is False
        assert saved["quality_audit"]["dimensions"] == {}
        assert saved["quality_audit"].get("score") is None
        assert saved["quality_audit"]["diagnostic_type"] == "quality_unavailable"
        assert saved["quality_audit"]["verdict"] == "UNAVAILABLE"


def test_technical_blockers_do_not_rewrite_ai_conclusion(setup):
    article, conn, pushes = setup
    article["cover_image"] = "/uploads/missing.png"
    original = copy.deepcopy(review(article, "SHIP", 81))
    saved = publisher.publish_article(article)
    assert saved["status"] == "draft"
    assert saved["quality_audit"]["verdict"] == "SHIP"
    assert saved["quality_audit"]["dimensions"] == original["dimensions"]
    assert saved["quality_audit"]["score"] == original["score"]
    assert "invalid_media" in saved["quality_audit"]["technical_blockers"]
    assert pushes == []


def test_past_preview_stays_draft_even_if_reviewer_says_ship(setup):
    article, conn, pushes = setup
    article["translations"]["zh"]["title"] = "最终话将于2024年9月15日发布"
    review(article)

    saved = publisher.publish_article(article)

    assert saved["status"] == "draft"
    assert saved["quality_audit"]["verdict"] == "SHIP"
    assert "past_event_as_upcoming" in saved["quality_audit"]["technical_blockers"]
    assert pushes == []


def test_missing_original_review_time_is_unavailable_not_regenerated(setup):
    article, conn, pushes = setup
    review(article)
    article["quality_audit"].pop("evaluated_at")
    saved = publisher.publish_article(article)
    assert saved["status"] == "draft"
    assert saved["quality_audit"]["review_available"] is False
    assert saved["quality_audit"]["verdict"] == "UNAVAILABLE"
    assert saved["quality_audit"]["score"] is None
    assert saved["quality_audit"]["dimensions"] == {}
    assert pushes == []


@pytest.mark.parametrize("field", ["read_time", "readTime"])
def test_read_time_changed_after_review_invalidates_publication(setup, field):
    article, conn, pushes = setup
    article.pop("read_time")
    article[field] = 1
    original = review(article)
    article[field] = 99999
    saved = publisher.publish_article(article)
    assert saved["status"] == "draft"
    assert original["article_fingerprint"] != article_review_fingerprint(article)
    assert saved["quality_audit"]["review_available"] is False
    assert saved["indexableLangs"] == []
    assert pushes == []


@pytest.mark.parametrize("saving", ["publish", "draft"])
def test_collision_preserves_published_canonical_and_saves_revision(setup, saving):
    article, conn, pushes = setup
    canonical = dict(article, content="Canonical must survive")
    conn.rows[article["slug"]] = copy.deepcopy(canonical)
    review(article)
    saved = (publisher.publish_article if saving == "publish" else publisher.save_draft)(article)
    assert conn.rows[article["slug"]] == canonical
    assert saved["slug"] != article["slug"]
    assert saved["status"] == "draft"
    assert saved["indexableLangs"] == []
    assert saved["quality_audit"]["canonical_target_slug"] == article["slug"]
    assert pushes == []


@pytest.mark.parametrize("failure", ["audit", "commit"])
def test_transaction_failure_rolls_back_and_never_pushes(setup, failure):
    article, conn, pushes = setup
    review(article)
    setattr(conn, "fail_" + failure, True)
    with pytest.raises(RuntimeError): publisher.publish_article(article)
    assert conn.rollbacks == 1
    assert conn.rows == {}
    assert pushes == []


@pytest.mark.parametrize("marker,indexable", [(True, ["en", "zh"]), (False, [])])
def test_short_reviewed_or_invalidated_locales_remain_available(setup, marker, indexable):
    article, conn, pushes = setup
    for value in article["translations"].values(): value["seo_reviewed"] = marker
    state = article_locale_state(article)
    assert state["availableLangs"] == ["en", "zh"]
    assert state["indexableLangs"] == indexable
    normalized = publisher._normalized_policy_translations(article["translations"])
    assert normalized["en"]["seo_reviewed"] is marker
    assert "{en,seo_reviewed}" in publisher.SUMMARY_POLICY_FIELDS
    assert "{zh,seo_reviewed}" in publisher.SUMMARY_POLICY_FIELDS


@pytest.mark.parametrize("verdicts", [("REVIEW", "SHIP"), ("REVIEW", "REVIEW"), ("REVIEW", "BLOCK"), ("BLOCK",)])
def test_pipeline_research_once_and_final_save_only(monkeypatch, setup, verdicts):
    article, conn, pushes = setup
    calls, processed, warms, saved_calls = [], [], [], []
    item = dict(id=9, title="Source", text_content="Original source", slug="seed", category="News")
    class Generator:
        async def _research_candidate(self, candidate, recent=None, *, history_session): calls.append(("research", candidate)); return dossier()
        async def generate_article(self, candidate, recent_articles=None, research_dossier=None, *, history_session):
            assert research_dossier == dossier()
            n = sum(kind == "write" for kind, _ in calls)
            calls.append(("write", copy.deepcopy(candidate)))
            result = copy.deepcopy(article)
            result["status"] = "draft"
            review(result, verdicts[n])
            return result
    monkeypatch.setenv("AUTO_PUBLISH_ENABLED", "0")
    monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
    monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: item)
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", lambda item, expected_hash: processed.append(item))
    monkeypatch.setattr(publisher, "_warm_published_article", warms.append)
    real_publish = publisher.publish_article
    def save(value): saved_calls.append(value); return real_publish(value)
    monkeypatch.setattr(publisher, "publish_article", save)
    output = asyncio.run(publisher.run_pipeline(authorized=True, generator_factory=Generator))
    assert len([x for x in calls if x[0] == "research"]) == 1
    assert len([x for x in calls if x[0] == "write"]) == len(verdicts)
    assert len(saved_calls) == 1
    assert output[0]["status"] == ("published" if verdicts[-1] == "SHIP" else "draft")
    assert processed == [9]
    assert len(warms) == (verdicts[-1] == "SHIP")
    if len(verdicts) == 2:
        second = calls[-1][1]
        assert second["text_content"] == "Original source"
        assert "Clarify the confirmed fact" in second["generation_feedback"]
        assert "140-165" not in second["generation_feedback"]


@pytest.mark.parametrize("corrected", [True, False])
def test_past_preview_gets_only_one_revision_without_bypassing_review(
    monkeypatch, setup, corrected,
):
    article, conn, pushes = setup
    writes = []
    item = dict(id=9, title="Source", text_content="Original source", slug="seed", category="News")

    class Generator:
        async def _research_candidate(self, candidate, *, history_session):
            return dossier()

        async def generate_article(self, candidate, *, research_dossier, history_session):
            writes.append(copy.deepcopy(candidate))
            result = copy.deepcopy(article)
            if not corrected or len(writes) == 1:
                result["translations"]["zh"]["title"] = "最终话将于2024年9月15日发布"
            result["technical_publish_gate"] = technical_publish_gate.check_publish_eligibility(result)
            review(result)
            return result

    monkeypatch.setenv("AUTO_PUBLISH_ENABLED", "0")
    monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
    monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: item)
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", lambda *a, **k: None)
    monkeypatch.setattr(publisher, "_warm_published_article", lambda *a: None)
    output = asyncio.run(publisher.run_pipeline(authorized=True, generator_factory=Generator))

    assert len(writes) == 2
    assert "2024-09-15" in writes[1]["generation_feedback"]
    assert writes[1]["text_content"] == "Original source"
    assert output[0]["status"] == ("published" if corrected else "draft")


@pytest.mark.parametrize("failing_step", ["processed", "warm"])
def test_post_commit_helper_failure_preserves_saved_publication(monkeypatch, setup, failing_step):
    article, conn, pushes = setup
    warnings, errors, processed, warms = [], [], [], []
    class Generator:
        async def _research_candidate(self, item, recent=None, *, history_session):
            return dossier()

        async def generate_article(self, item, **kwargs):
            result = copy.deepcopy(article)
            result["status"] = "draft"
            review(result)
            return result

    def mark(item_id, expected_hash):
        if failing_step == "processed":
            raise RuntimeError("source processed marker failed")
        processed.append(item_id)

    def warm(slug):
        warms.append(slug)
        if failing_step == "warm":
            raise RuntimeError("cache warm scheduling failed")

    monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
    monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: dict(id=55, text_content="original"))
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", mark)
    monkeypatch.setattr(publisher, "_warm_published_article", warm)
    monkeypatch.setattr(publisher.L, "warn", warnings.append)
    monkeypatch.setattr(publisher.L, "error", errors.append)
    output = asyncio.run(publisher.run_pipeline(authorized=True, generator_factory=Generator))
    assert len(output) == 1
    assert output[0]["status"] == "published"
    assert conn.rows[article["slug"]]["status"] == "published"
    assert conn.commits == 1
    assert conn.rollbacks == 0
    assert len(pushes) == 1
    assert run_batch._count_published_results(output) == 1
    assert warms == [article["slug"]]
    assert processed == ([] if failing_step == "processed" else [55])
    assert len(warnings) == 1
    assert "already saved" in warnings[0]
    assert article["slug"] in warnings[0]
    assert ("source processed marker failed" if failing_step == "processed" else "cache warm scheduling failed") in warnings[0]
    assert errors == []


def test_abandon_never_writes_or_saves(monkeypatch, setup):
    processed = []
    class Generator:
        async def _research_candidate(self, item, recent=None, *, history_session): return dossier("ABANDON")
        async def generate_article(self, *a, **k): raise AssertionError("no draft")
    monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
    monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: dict(id=4))
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", lambda item, expected_hash: processed.append(item))
    assert asyncio.run(publisher.run_pipeline(authorized=True, generator_factory=Generator)) == []
    assert processed == [4]


def test_production_has_no_legacy_semantic_gate():
    import inspect
    source = inspect.getsource(publisher)
    assert "from content_quality_score import" not in source
    assert "assess_editorial_admission(" not in source


@pytest.mark.parametrize("changed", [False, True])
def test_server_bound_update_preserves_date_and_detects_concurrent_edit(monkeypatch, setup, changed):
    article, conn, pushes = setup
    article["slug"] = "canonical"
    article["date"] = "2025-01-02"
    canonical = dict(article, content="Original canonical", updated_at="version-1")
    conn.rows["canonical"] = copy.deepcopy(canonical)
    session = publisher.HistorySession()
    session.search("canonical")
    session.get_site_article("canonical")
    target = publisher._load_update_target("canonical", history_session=session)
    review(article)
    article["_update_target"] = target
    if changed:
        conn.rows["canonical"]["content"] = "Concurrent editor"
        conn.rows["canonical"]["updated_at"] = "version-2"
    saved = publisher.publish_article(article)
    assert saved["date"] == "2025-01-02"
    if changed:
        assert saved["status"] == "draft"
        assert saved["slug"] != "canonical"
        assert conn.rows["canonical"]["content"] == "Concurrent editor"
        assert saved["quality_audit"]["binding_valid"] is False
        assert pushes == []
    else:
        assert saved["status"] == "published"
        assert saved["slug"] == "canonical"
        assert conn.rows["canonical"]["content"] == article["content"]


def test_plain_client_update_guard_cannot_authorize_canonical_overwrite(setup):
    article, conn, pushes = setup
    canonical = dict(article, content="Untouchable", updated_at="known-version")
    conn.rows[article["slug"]] = copy.deepcopy(canonical)
    review(article)
    article["_update_target"] = dict(slug=article["slug"], date=article["date"], updated_at="known-version")
    saved = publisher.publish_article(article)
    assert saved["status"] == "draft"
    assert conn.rows[article["slug"]] == canonical


def test_review_explanations_are_not_public_failure_markers(setup):
    article, conn, pushes = setup
    review(article)
    article["quality_audit"]["indexing_value_summary"] = "No AI generated failed markers found"
    saved = publisher.publish_article(article)
    assert saved["indexableLangs"] == ["en", "zh"]
    assert pushes[0]["indexableLangs"] == ["en", "zh"]


@pytest.mark.parametrize("failure_type", ["format", "contract"])
def test_failure_budget_saves_actual_draft_without_fake_body(monkeypatch, setup, failure_type):
    article, conn, pushes = setup
    attempts, processed = [], []
    class Generator:
        async def _research_candidate(self, item, recent=None, *, history_session): return dossier()
        async def generate_article(self, item, **kwargs):
            attempts.append(copy.deepcopy(item))
            error = (publisher.GenerationAuditError("Translation malformed") if failure_type == "format"
                     else AgentContractError("Unavailable judge"))
            error.article = dict(article, status="draft", content="<p>Actual partial draft</p>")
            raise error
    monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
    monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: dict(id=5, text_content="original"))
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", lambda item, expected_hash: processed.append(item))
    output = asyncio.run(publisher.run_pipeline(authorized=True, generator_factory=Generator))
    assert len(attempts) == (3 if failure_type == "format" else 1)
    assert output[0]["content"] == "<p>Actual partial draft</p>"
    assert output[0]["status"] == "draft"
    assert processed == []  # format/contract outages remain eligible for bounded recovery
    assert all(item["text_content"] == "original" for item in attempts)
    assert pushes == []


def test_two_write_phases_have_independent_format_budgets(monkeypatch, setup):
    article, conn, pushes = setup
    attempts = []
    class Generator:
        async def _research_candidate(self, item, recent=None, *, history_session): return dossier()
        async def generate_article(self, item, **kwargs):
            attempts.append(copy.deepcopy(item))
            result = copy.deepcopy(article)
            if len(attempts) in (1, 2, 4, 5):
                error = publisher.GenerationAuditError("Format malformed")
                error.article = result
                raise error
            review(result, "REVIEW" if len(attempts) == 3 else "SHIP")
            return result
    monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
    monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: dict(id=6, text_content="original"))
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", lambda id, expected_hash: None)
    monkeypatch.setattr(publisher, "_warm_published_article", lambda slug: None)
    output = asyncio.run(publisher.run_pipeline(authorized=True, generator_factory=Generator))
    assert len(attempts) == 6
    assert output[0]["status"] == "published"


def test_update_pipeline_loads_server_context_before_writing(monkeypatch, setup):
    article, conn, pushes = setup
    canonical = dict(article, slug="canonical", date="2024-02-03", content="Canonical body", updated_at="v1")
    conn.rows["canonical"] = canonical
    class Generator:
        async def _research_candidate(self, item, recent=None, *, history_session):
            history_session.search(item)
            return dossier("UPDATE_EXISTING")
        async def generate_article(self, item, research_dossier=None, **kwargs):
            assert item["existing_publish_date"] == "2024-02-03"
            assert kwargs["history_session"].target_state("canonical")["body_read"]
            assert "existing_article_context" not in item
            assert item["text_content"] == "original"
            result = dict(article, slug="canonical", date=item["existing_publish_date"], status="draft")
            review(result)
            return result
    monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
    monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: dict(id=7, title="Series", text_content="original"))
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", lambda id, expected_hash: None)
    monkeypatch.setattr(publisher, "_warm_published_article", lambda slug: None)
    output = asyncio.run(publisher.run_pipeline(authorized=True, generator_factory=Generator))
    assert output[0]["slug"] == "canonical"
    assert output[0]["date"] == "2024-02-03"
    assert output[0]["status"] == "published"


@pytest.mark.parametrize("translations", ["bad JSON", [], {"en": "not a locale", "zh": None}])
def test_malformed_locales_save_actual_body_as_unreviewed_draft(setup, translations):
    article, conn, pushes = setup
    article["translations"] = translations
    saved = publisher.save_draft(article)
    assert saved["status"] == "draft"
    assert saved["content"] == article["content"]
    assert saved["indexableLangs"] == []
    assert pushes == []


def test_collision_retry_does_not_overwrite_another_revision_draft(monkeypatch, setup):
    article, conn, pushes = setup
    conn.rows[article["slug"]] = dict(article, status="published")
    other_slug = article["slug"] + "-revision-aaaaaaaaaaaa"
    other = dict(article, slug=other_slug, content="Another author's draft", status="draft")
    conn.rows[other_slug] = copy.deepcopy(other)
    ids = iter(["aaaaaaaaaaaa", "bbbbbbbbbbbb"])
    monkeypatch.setattr(publisher.uuid, "uuid4", lambda: type("Id", (), {"hex": next(ids)})())
    review(article)
    saved = publisher.publish_article(article)
    assert conn.rows[other_slug] == other
    assert saved["slug"].endswith("bbbbbbbbbbbb")
    assert saved["status"] == "draft"


def test_invalid_iso_date_cannot_be_reviewed_into_publication(setup):
    article, conn, pushes = setup
    article["date"] = "2026-99-99"
    review(article)
    saved = publisher.publish_article(article)
    assert saved["status"] == "draft"
    assert saved["date"] is None
    assert saved["quality_audit"]["binding_valid"] is False
    assert pushes == []


def test_short_ship_is_consistent_in_full_list_indexing_and_sitemap(monkeypatch, setup):
    import api_server
    from test_public_cache_and_sitemap import install_sitemap_dependencies
    article, conn, pushes = setup
    review(article)
    saved = publisher.publish_article(article)
    persisted = conn.rows[article["slug"]]
    values = dict(persisted, id="1", views=0, updated_at=None,
                  policy_content=persisted["content"], policy_meta_description=persisted["meta_description"],
                  locale_policy_translations=persisted["translations"], locale_policy_failure_marker=False)
    summary = publisher._map_summary_row(tuple(values.get(key) for key in publisher.ARTICLE_SUMMARY_COLUMNS))
    indexing = publisher._map_indexing_summary_row(tuple(values.get(key) for key in publisher.INDEXING_ARTICLE_SUMMARY_COLUMNS))
    assert saved["indexableLangs"] == summary["indexableLangs"] == indexing["indexableLangs"] == ["en", "zh"]
    for public in (summary, indexing):
        assert "quality_audit" not in public
        assert "research_dossier" not in public
    api_server._public_endpoint_cache.clear()
    install_sitemap_dependencies(monkeypatch, [indexing])
    body = api_server.api_sitemap().body.decode()
    assert "/en/post/" + article["slug"] in body
    assert "/zh/post/" + article["slug"] in body
