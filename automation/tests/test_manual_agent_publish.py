import asyncio
import copy
import json
import re
from datetime import datetime, timezone

import pytest
import publisher
import api_server
from generator import AIGenerator
from agent_contracts import DIMENSION_WEIGHTS
from ai_quality_judge import article_review_fingerprint
from test_agentic_publisher import setup, dossier, review
from test_agent_audit_persistence import state_setup, StateCursor, tool_diagnostic
from review_protocol import ReviewUnavailable


TARGET_VERSION = datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=timezone.utc)


def store_target_receipt(conn):
    """Known server revision basis, not a model vote or a latest-row rebind."""
    payload = json.loads(conn.audits[-1]["audit_payload"])
    payload.update(canonical_target_slug="canonical", canonical_target_version=TARGET_VERSION.isoformat(),
                   canonical_target_complete=True)
    conn.audits[-1]["audit_payload"] = json.dumps(payload)


class ManualCursor(StateCursor):
    def execute(self, sql, params=None):
        if "FROM articles" in sql and "FOR UPDATE" in sql:
            self.queries.append((sql, params))
            source = self.conn.rows.get(params[0])
            self.row = self._row(source) if source else None
            return
        if "UPDATE articles SET" in sql and "status = 'draft'" in sql and "RETURNING" in sql:
            self.queries.append((sql, params))
            self.row = None
            slug, expected = params[-2:]
            source = self.conn.rows.get(slug)
            if not source or source["status"] != "draft" or source["updated_at"] != expected: return
            fields = re.search(r"SET\s+(.*?)WHERE", sql, re.S).group(1)
            keys = re.findall(r"(\w+)\s*=\s*%s", fields)
            source.update(dict(zip(keys, params)))
            for key in ("translations", "schema_data"):
                if isinstance(source.get(key), str): source[key] = json.loads(source[key])
            source.update(status="published", updated_at="saved", published_at=source.get("published_at") or datetime.now(timezone.utc))
            self.row = self._row(source)
            return
        if "UPDATE articles SET" in sql and "RETURNING" not in sql:
            self.queries.append((sql, params))
            self.row = None
            source = self.conn.rows.get(params[-1])
            if not source: return
            fields = re.search(r"SET\s+(.*?)WHERE", sql, re.S).group(1)
            keys = re.findall(r"(\w+)\s*=\s*%s", fields)
            source.update(dict(zip(keys, params)))
            if isinstance(source.get("translations"), str): source["translations"] = json.loads(source["translations"])
            source["updated_at"] = "edited"
            return
        if "SELECT cover_image" in sql:
            self.queries.append((sql, params))
            source = self.conn.rows.get(params[0])
            self.row = (source["cover_image"], source.get("updated_at")) if source else None
            return
        super().execute(sql, params)


@pytest.fixture
def manual_setup(monkeypatch, state_setup):
    article, conn, pushes = state_setup
    conn.cur = ManualCursor(conn)
    from test_history_pipeline import inject_history
    inject_history(monkeypatch, conn.rows)
    source = copy.deepcopy(article)
    source.update(slug="revision", status="draft", updated_at="source-v1", published_at=None)
    for locale in source["translations"].values(): locale["seo_reviewed"] = False
    conn.rows["revision"] = source
    info = dossier()
    info.update(prompt_version="research-v1", research_model="research-model")
    run_id = publisher.save_research_run(dict(id=1), info)
    old = review(copy.deepcopy(source), "SHIP", 99)
    old["research_run_id"] = run_id
    with conn.cursor() as cur:
        publisher.save_quality_audit(cur, "revision", old)
        conn.commit()
    monkeypatch.setattr(publisher, "_load_recent_quality_articles", lambda *a, **k: [])
    generator = AIGenerator.__new__(AIGenerator)
    generator.settings = {"text_pro_model": "fresh-independent-model"}
    # Existing editorial/concurrency scenarios supply a one-turn judgment fake.
    # Adapt it at the provider boundary to the current controller action contract.
    async def review_call(system, user, *, timeout_seconds):
        result = await generator._agent_model_call(system, user)
        return dict(action="finish_review", arguments={"judgment": dict(result, verification_refs=[])},
                    reason="Complete independent review")
    generator._review_model_call = review_call
    return source, conn, pushes, generator


def model_result(verdict):
    return dict(verdict=verdict, recommended_action={"SHIP": "PUBLISH", "REVIEW": "REVISE", "BLOCK": "ABANDON"}[verdict],
                required_changes=["Clarify"] if verdict == "REVIEW" else [], indexing_value_summary="Fresh finding",
                dimensions={name: dict(score=12, reason="Fresh evidence", evidence=["source"]) for name in DIMENSION_WEIGHTS})


def test_manual_tool_failure_preserves_private_trace_not_old_ship(monkeypatch, manual_setup):
    source, conn, pushes, generator = manual_setup
    diagnostic = tool_diagnostic(source)
    async def judge(candidate, *args, **kwargs):
        error = ReviewUnavailable("safe controller failure")
        error.review_diagnostic = dict(diagnostic, score=100, verdict="SHIP", evaluated_at="forged")
        raise error
    monkeypatch.setattr(generator, "_judge_article", judge)
    saved = asyncio.run(publisher.publish_draft_fresh("revision", generator_factory=lambda: generator))
    audit = publisher.get_draft_review_context("revision")["quality_audit"]
    for key, value in diagnostic.items(): assert audit[key] == value
    assert conn.rows["revision"] == source and not pushes and saved["status"] == "draft"
    assert audit["score"] is None and audit["verdict"] == "UNAVAILABLE"
    assert audit["research_run_id"] == 1 and not audit["review_available"]
    assert audit["evaluated_at"] != "forged"


@pytest.mark.parametrize("verdict", ["SHIP", "REVIEW", "BLOCK", "error"])
def test_manual_fresh_review_ignores_old_ship_and_preserves_draft(monkeypatch, manual_setup, verdict):
    source, conn, pushes, generator = manual_setup
    assert hasattr(publisher, "publish_draft_fresh"), "fresh manual orchestration missing"
    calls = []
    async def call(system, user):
        calls.append((system, json.loads(user)))
        if verdict == "error": raise RuntimeError("model offline")
        return model_result(verdict)
    generator._agent_model_call = call
    saved = asyncio.run(publisher.publish_draft_fresh("revision", generator_factory=lambda: generator))
    assert len(calls) == 1 and isinstance(calls[0][0], str)
    prompt = calls[0][1]
    assert prompt["article"]["content"] == source["content"]
    assert "quality_audit" not in prompt["article"] and "judge_model" not in prompt["article"]
    assert "seo_reviewed" not in prompt["article"]["translations"]["en"]
    assert prompt["technical_eligibility"]["eligible"] is True
    assert saved["_manual_published"] == (verdict == "SHIP")
    assert saved["status"] == ("published" if verdict == "SHIP" else "draft")
    assert len(pushes) == (verdict == "SHIP")
    assert saved["quality_audit"]["verdict"] == ("UNAVAILABLE" if verdict == "error" else verdict)
    if verdict == "SHIP":
        assert conn.rows["revision"]["published_at"].tzinfo is not None
        assert saved["indexableLangs"] == ["en", "zh"]
    else:
        assert conn.rows["revision"] == source


def test_manual_missing_archive_and_disabled_flag_never_reuse_old_vote(monkeypatch, manual_setup):
    _, conn, pushes, generator = manual_setup
    assert hasattr(publisher, "publish_draft_fresh")
    async def forbidden(*a): raise AssertionError("no model without archive")
    generator._agent_model_call = forbidden
    conn.runs.clear()
    saved = asyncio.run(publisher.publish_draft_fresh("revision", generator_factory=lambda: generator))
    assert saved["quality_audit"]["verdict"] == "UNAVAILABLE"
    assert not saved["_manual_published"] and not pushes
    monkeypatch.setenv("AGENTIC_SEO_ENABLED", "false")
    before = copy.deepcopy(conn.rows)
    with pytest.raises(ValueError, match="disabled"):
        asyncio.run(publisher.publish_draft_fresh("revision", generator_factory=lambda: generator))
    assert conn.rows == before


@pytest.mark.parametrize("changed", [None, "source", "target", "source_deleted", "target_deleted", "source_published"])
def test_manual_update_binds_canonical_and_guards_both_versions(monkeypatch, manual_setup, changed):
    source, conn, pushes, generator = manual_setup
    assert hasattr(publisher, "publish_draft_fresh")
    actual = datetime(2025, 1, 2, tzinfo=timezone.utc)
    canonical = dict(copy.deepcopy(source), slug="canonical", status="published", date="2025-01-02",
                     content="Current canonical body", updated_at=TARGET_VERSION, published_at=actual)
    canonical["translations"]["en"]["html_content"] = "Current canonical body"
    conn.rows["canonical"] = canonical
    conn.runs[1]["dossier"] = dict(conn.runs[1]["dossier"], decision="UPDATE_EXISTING", existing_article_slug="canonical")
    store_target_receipt(conn)
    calls = []
    async def call(system, user):
        prompt = json.loads(user)
        calls.append(prompt)
        assert prompt["article"]["slug"] == "canonical" and prompt["article"]["date"] == "2025-01-02"
        assert prompt["peer_articles"][0]["slug"] == "canonical"
        assert "content" not in prompt["peer_articles"][0]
        assert all("FOR UPDATE" not in q[0] for q in conn.cur.queries)
        if changed == "source": conn.rows["revision"].update(content="Concurrent source edit", updated_at="source-v2")
        elif changed == "target": conn.rows["canonical"].update(content="Concurrent target edit", updated_at="target-v2")
        elif changed == "source_deleted": del conn.rows["revision"]
        elif changed == "target_deleted": del conn.rows["canonical"]
        elif changed == "source_published": conn.rows["revision"].update(status="published", updated_at="published-v2")
        return model_result("SHIP")
    generator._agent_model_call = call
    if changed == "source_deleted":
        with pytest.raises(ValueError, match="source"):
            asyncio.run(publisher.publish_draft_fresh("revision", generator_factory=lambda: generator))
        assert "revision" not in conn.rows and not pushes
        return
    saved = asyncio.run(publisher.publish_draft_fresh("revision", generator_factory=lambda: generator))
    assert saved["_manual_published"] == (changed is None)
    if changed is None:
        assert saved["slug"] == "canonical" and saved["status"] == "published"
        assert conn.rows["canonical"]["content"] == source["content"]
        assert conn.rows["canonical"]["date"] == "2025-01-02"
        assert conn.rows["canonical"]["published_at"] == actual
        assert conn.rows["revision"]["status"] == "draft"
        assert len(pushes) == 1 and pushes[0]["slug"] == "canonical"
    else:
        assert not pushes
        if changed == "source": assert conn.rows["revision"]["content"] == "Concurrent source edit"
        if changed == "target": assert conn.rows["canonical"]["content"] == "Concurrent target edit"
        if changed == "target_deleted": assert "canonical" not in conn.rows
        if changed == "source_published": assert conn.rows["revision"]["status"] == "published"
        assert saved["quality_audit"]["binding_valid"] is False
        assert saved["quality_audit"]["canonical_target_slug"] == "canonical"
        assert saved["quality_audit"]["source_draft_slug"] == "revision"
    assert any("FOR UPDATE" in q[0] for q in conn.cur.queries)
    assert not any("INSERT INTO articles" in q[0] for q in conn.cur.queries)


def test_manual_write_source_edit_during_review_does_not_overwrite(monkeypatch, manual_setup):
    _, conn, pushes, generator = manual_setup
    assert hasattr(publisher, "publish_draft_fresh")
    async def call(system, user):
        conn.rows["revision"].update(content="Concurrent writer", updated_at="source-v2")
        return model_result("SHIP")
    generator._agent_model_call = call
    saved = asyncio.run(publisher.publish_draft_fresh("revision", generator_factory=lambda: generator))
    assert not saved["_manual_published"] and not pushes
    assert conn.rows["revision"]["content"] == "Concurrent writer"
    assert conn.rows["revision"]["status"] == "draft"


class Request:
    def __init__(self, body): self.body = body
    async def json(self): return self.body


@pytest.mark.parametrize("body,touched", [({"title": "Edited"}, {"zh"}),
                                        ({"translations": {"en": {"html_content": "New EN"}}}, {"en"}),
                                        ({"coverImage": "/uploads/new.png"}, {"en", "zh", "ja"})])
def test_edit_only_invalidates_touched_locales_and_updates_version(monkeypatch, manual_setup, body, touched):
    source, conn, _, _ = manual_setup
    for lang in ("en", "zh", "ja"):
        source["translations"].setdefault(lang, {})["seo_reviewed"] = True
    source["status"] = "published"
    before = copy.deepcopy(source)
    monkeypatch.setattr(api_server, "get_connection", lambda: conn)
    monkeypatch.setattr(api_server, "release_connection", lambda c: None)
    monkeypatch.setattr(api_server, "_clear_articles_cache", lambda: None)
    asyncio.run(api_server.api_update_article("revision", Request(body), _admin={}))
    saved = conn.rows["revision"]
    assert saved["updated_at"] != before["updated_at"] and saved["status"] == "published"
    for lang in before["translations"]:
        assert saved["translations"][lang]["seo_reviewed"] is (lang not in touched)
    if "content" not in body: assert saved["content"] == before["content"]


def test_api_unavailable_has_no_fake_score_or_private_article(monkeypatch, manual_setup):
    _, conn, _, generator = manual_setup
    assert hasattr(publisher, "publish_draft_fresh")
    conn.runs.clear()
    monkeypatch.setattr(api_server, "AIGenerator", lambda: generator)
    monkeypatch.setattr(api_server, "_clear_articles_cache", lambda: None)
    background = api_server.BackgroundTasks()
    result = asyncio.run(api_server.api_publish("revision", background, _admin={}))
    assert result["success"] is False and result["quality_audit"]["verdict"] == "UNAVAILABLE"
    assert "None/100" not in result["message"] and "0/100" not in result["message"]
    assert "不可用" in result["message"] and not background.tasks
    assert not {"quality_audit", "research_run_id", "_manual_published", "_update_target"} & result["article"].keys()


def test_cover_edit_releases_connection_before_image_await_and_keeps_old_file(monkeypatch, manual_setup):
    source, conn, _, _ = manual_setup
    source["status"] = "published"
    for locale in source["translations"].values(): locale["seo_reviewed"] = True
    released = []
    monkeypatch.setattr(publisher, "release_connection", released.append)
    class Images:
        async def edit_image(self, old, prompt, slug):
            assert released == [conn], "connection must be returned before remote image await"
            return "/uploads/edited.png"
    import generator
    monkeypatch.setattr(generator, "AIGenerator", Images)
    def forbidden(*args): raise AssertionError("old cover may be shared; must not delete")
    monkeypatch.setattr(publisher.os, "remove", forbidden)
    result = asyncio.run(publisher.edit_article_cover("revision", "Edit"))
    assert result == "/uploads/edited.png"
    assert source["cover_image"] == result and source["updated_at"] == "edited"
    assert source["status"] == "published"
    assert all(not value["seo_reviewed"] for value in source["translations"].values())


def test_create_preserves_public_locale_meta_schema_but_not_client_review(monkeypatch, manual_setup):
    source, conn, pushes, _ = manual_setup
    request = dict(copy.deepcopy(source), slug="created", status="published", quality_audit=review(copy.deepcopy(source)),
                   research_run_id=1, research_dossier=dossier(), _draft_source={"slug": "revision", "updated_at": "source-v1"},
                   metaDescription="Custom description", schemaData={"@type": "NewsArticle"})
    request.pop("meta_description")
    request.pop("schema_data")
    for locale in request["translations"].values(): locale["seo_reviewed"] = True
    request["translations"]["ja"] = dict(title="日本語", html_content="Japanese body", seo_reviewed=True)
    monkeypatch.setattr(api_server, "_clear_articles_cache", lambda: None)
    result = asyncio.run(api_server.api_create_article(Request(request), _admin={}))
    assert result["article"]["status"] == "draft" and not pushes
    stored = conn.rows["created"]
    assert stored["meta_description"] == "Custom description" and stored["schema_data"] == {"@type": "NewsArticle"}
    assert stored["translations"]["en"]["html_content"] == source["translations"]["en"]["html_content"]
    assert all(not value["seo_reviewed"] for value in stored["translations"].values())
    assert conn.audits[-1]["research_run_id"] is None


def test_cover_result_cannot_overwrite_concurrent_public_edit(monkeypatch, manual_setup):
    source, conn, _, _ = manual_setup
    class Images:
        async def edit_image(self, *args):
            conn.rows["revision"].update(cover_image="/uploads/concurrent.png", updated_at="source-v2")
            return "/uploads/stale-generated.png"
    import generator
    monkeypatch.setattr(generator, "AIGenerator", Images)
    assert asyncio.run(publisher.edit_article_cover("revision", "Edit")) is False
    assert conn.rows["revision"]["cover_image"] == "/uploads/concurrent.png"
    assert conn.rows["revision"]["updated_at"] == "source-v2"


@pytest.mark.parametrize("verdict", ["REVIEW", "BLOCK", "error"])
def test_manual_update_nonship_records_actual_canonical_review_not_revision_ship(monkeypatch, manual_setup, verdict):
    source, conn, pushes, generator = manual_setup
    canonical = dict(copy.deepcopy(source), slug="canonical", date="2025-01-02", updated_at=TARGET_VERSION,
                     status="published", content="Canonical survives")
    conn.rows["canonical"] = copy.deepcopy(canonical)
    conn.runs[1]["dossier"].update(decision="UPDATE_EXISTING", existing_article_slug="canonical")
    store_target_receipt(conn)
    async def call(system, user):
        if verdict == "error": raise RuntimeError("Judge offline")
        return model_result(verdict)
    generator._agent_model_call = call
    saved = asyncio.run(publisher.publish_draft_fresh("revision", generator_factory=lambda: generator))
    assert conn.rows["revision"] == source and conn.rows["canonical"] == canonical and not pushes
    audit = saved["quality_audit"]
    assert audit["source_draft_slug"] == "revision" and audit["canonical_target_slug"] == "canonical"
    assert audit["verdict"] == ("UNAVAILABLE" if verdict == "error" else verdict)
    if verdict != "error":
        reviewed = dict(source, slug="canonical", date="2025-01-02")
        assert audit["article_fingerprint"] == article_review_fingerprint(reviewed)
        assert audit["article_fingerprint"] != article_review_fingerprint(source)


@pytest.mark.parametrize("failure", ["audit", "commit"])
def test_manual_final_transaction_failure_preserves_source_and_canonical(monkeypatch, manual_setup, failure):
    source, conn, pushes, generator = manual_setup
    conn.rows["canonical"] = dict(copy.deepcopy(source), slug="canonical", date="2025-01-02", updated_at=TARGET_VERSION,
                                  status="published", content="Unchanged canonical")
    conn.runs[1]["dossier"].update(decision="UPDATE_EXISTING", existing_article_slug="canonical")
    store_target_receipt(conn)
    before = copy.deepcopy((conn.rows, conn.audits))
    async def call(system, user):
        setattr(conn, "fail_" + failure, True)
        return model_result("SHIP")
    generator._agent_model_call = call
    with pytest.raises(RuntimeError):
        asyncio.run(publisher.publish_draft_fresh("revision", generator_factory=lambda: generator))
    assert (conn.rows, conn.audits) == before and not pushes


@pytest.mark.parametrize("concurrent_publish", [False, True])
def test_api_warms_only_actual_committed_canonical_not_source_or_concurrent_winner(monkeypatch, manual_setup, concurrent_publish):
    source, conn, pushes, generator = manual_setup
    conn.rows["canonical"] = dict(copy.deepcopy(source), slug="canonical", date="2025-01-02", updated_at=TARGET_VERSION,
                                  status="published", content="Canonical")
    conn.runs[1]["dossier"].update(decision="UPDATE_EXISTING", existing_article_slug="canonical")
    store_target_receipt(conn)
    async def call(system, user):
        if concurrent_publish: conn.rows["revision"].update(status="published", updated_at="concurrent-v2")
        return model_result("SHIP")
    generator._agent_model_call = call
    monkeypatch.setattr(api_server, "AIGenerator", lambda: generator)
    monkeypatch.setattr(api_server, "_clear_articles_cache", lambda: None)
    background = api_server.BackgroundTasks()
    result = asyncio.run(api_server.api_publish("revision", background, _admin={}))
    assert result["success"] is (not concurrent_publish)
    assert len(background.tasks) == len(pushes) == (not concurrent_publish)
    if not concurrent_publish:
        assert result["article"]["slug"] == "canonical" and background.tasks[0].args == ("canonical",)
        assert "quality_audit" not in result["article"]
        assert result["quality_audit"]["source_draft_slug"] == "revision"
