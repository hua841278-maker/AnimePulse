"""Real bounded history sessions across publishing entry points; no external IO."""
import asyncio
import copy
from datetime import datetime, timezone

import pytest

import article_history
import publisher
import research_agent
from article_history import HistorySession
from test_agentic_publisher import setup, dossier, review


VERSION = datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=timezone.utc)


class HistoryCursor:
    def __init__(self, owner):
        self.owner, self.rows = owner, []

    def execute(self, sql, params):
        self.owner.queries.append((sql, params))
        rows = self.owner.rows
        if sql.startswith("WITH query_terms"):
            self.rows = [dict(row) for row in rows.values() if row.get("status") == "published"][:params[-1]]
        elif sql.startswith("SELECT status, updated_at"):
            row = rows.get(params[0])
            self.rows = [dict(row)] if row else []
        elif "LEFT(" in sql and "content_length" in sql:
            row = rows.get(params[-2])
            if row and row.get("status") == "published" and row.get("updated_at") == params[-1]:
                body = row.get("translations", {}).get(params[0], {}).get("html_content") or row.get("content") or ""
                self.rows = [dict(row, content=body[:12000], content_length=len(body))]
            else:
                self.rows = []
        elif "updated_at = %s" in sql:
            row = rows.get(params[-2])
            self.rows = [dict(row)] if row and row.get("status") == "published" and row.get("updated_at") == params[-1] else []
        else:
            raise AssertionError("Unexpected history SQL: " + sql)

    def fetchall(self): return self.rows
    def fetchone(self): return self.rows[0] if self.rows else None
    def close(self): pass


class HistoryConnection:
    def __init__(self, rows, queries): self.rows, self.queries = rows, queries
    def cursor(self, **kwargs): return HistoryCursor(self)
    def rollback(self): pass
    def close(self): pass


def inject_history(monkeypatch, rows):
    sessions, queries = [], []
    class TrackedSession(HistorySession):
        def __init__(self):
            super().__init__(lambda: HistoryConnection(rows, queries))
            sessions.append(self)
    monkeypatch.setattr(article_history, "_default_connection", lambda: HistoryConnection(rows, queries))
    monkeypatch.setattr(publisher, "HistorySession", TrackedSession, raising=False)
    return sessions, queries


def forbidden_legacy(monkeypatch):
    def forbidden(*a, **k): raise AssertionError("Legacy full-history read forbidden")
    monkeypatch.setattr(publisher, "_load_recent_quality_articles", forbidden)
    monkeypatch.setattr(publisher, "search_articles", forbidden)


def canonical_row(article, body="Canonical body"):
    value = dict(copy.deepcopy(article), slug="canonical", status="published", date="2025-01-02", content=body,
                 updated_at=VERSION, published_at=VERSION)
    value["translations"]["en"]["html_content"] = body
    return value


@pytest.mark.parametrize("entry", ["scheduled", "manual_message", "cli", "forced_draft", "format_retry"])
def test_entrypoints_share_bounded_session_without_legacy_reads(monkeypatch, setup, entry):
    article, conn, pushes = setup
    sessions, queries = inject_history(monkeypatch, conn.rows)
    forbidden_legacy(monkeypatch)
    candidate = dict(id=11, title="Series announcement", text_content="New source only", link="https://example.com/news")
    original = copy.deepcopy(candidate)
    seen = []
    class Generator:
        async def _research_candidate(self, item, recent_articles=None, *, history_session):
            await research_agent.initial_history_observation(item, research_agent.ResearchTools(history_session=history_session))
            seen.append(history_session)
            return dossier()
        async def generate_article(self, item, *, history_session, **kwargs):
            seen.append(history_session)
            assert item["text_content"] == "New source only"
            assert kwargs.get("recent_articles") is None
            if entry == "format_retry" and len(seen) == 2:
                error = publisher.GenerationAuditError("format")
                error.article = copy.deepcopy(article)
                raise error
            result = copy.deepcopy(article)
            review(result)
            return result
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", lambda *_: None)
    monkeypatch.setattr(publisher, "_warm_published_article", lambda *_: None)
    if entry == "scheduled":
        monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
        monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: candidate)
        saved = asyncio.run(publisher.run_pipeline(authorized=True, generator_factory=Generator))[0]
    elif entry == "cli":
        import generate_specific
        monkeypatch.setattr(publisher, "AIGenerator", Generator)
        saved = asyncio.run(generate_specific.generate_and_publish(candidate, "News"))
    elif entry == "forced_draft":
        import force_generate
        saved = asyncio.run(force_generate.generate_items([candidate], generator_factory=Generator))[0]
    else:
        saved = asyncio.run(publisher.process_candidate(candidate, generator_factory=Generator,
                    mark_processed=False))
    assert saved["status"] == ("draft" if entry == "forced_draft" else "published")
    assert len(sessions) == 1 and all(session is sessions[0] for session in seen)
    assert sessions[0].public_context()["search_count"] == 1
    assert len(queries) == 1 and candidate == original
    assert saved["quality_audit"]["history_search_count"] == 1
    assert saved["quality_audit"]["history_included_count"] == 0


@pytest.mark.parametrize("change", [None, "after_generation", "partial", "json_partial"])
def test_update_body_separate_and_original_version_bound_before_generation(monkeypatch, setup, change):
    article, conn, pushes = setup
    body = "x" * 15000 if change == "partial" else "\\" * 7000 if change == "json_partial" else "Canonical body"
    conn.rows["canonical"] = canonical_row(article, body)
    sessions, queries = inject_history(monkeypatch, conn.rows)
    forbidden_legacy(monkeypatch)
    monkeypatch.setattr(publisher, "_warm_published_article", lambda *_: None)
    seen = []
    class Generator:
        async def _research_candidate(self, item, recent_articles=None, *, history_session):
            history_session.search(item)
            return dossier("UPDATE_EXISTING")
        async def generate_article(self, item, *, history_session, **kwargs):
            state = history_session.target_state("canonical")
            assert state["body_read"] and state["updated_at"] == VERSION
            assert item["text_content"] == "New source only"
            assert "existing_article_context" not in item
            seen.append(state)
            result = dict(copy.deepcopy(article), slug="canonical", date="2025-01-02")
            review(result)
            result["quality_audit"].update(canonical_target_version="forged", canonical_target_complete=True,
                                           history_search_count=999)
            if change == "after_generation":
                conn.rows["canonical"].update(updated_at=datetime(2026, 2, 1, tzinfo=timezone.utc), content="Concurrent edit")
            return result
    saved = asyncio.run(publisher.process_candidate(dict(title="Series", text_content="New source only"),
                                                    generator_factory=Generator, mark_processed=False))
    audit = saved["quality_audit"]
    assert audit["canonical_target_version"] == VERSION.isoformat()
    assert audit["canonical_target_complete"] is (change not in ("partial", "json_partial"))
    assert audit["history_search_count"] == 1
    assert saved["status"] == ("published" if change is None else "draft")
    if change is None:
        assert saved["slug"] == "canonical" and saved["date"] == "2025-01-02"
        assert conn.rows["canonical"]["published_at"] == VERSION
        assert saved["_new_publication"] is False
    else:
        assert saved["slug"] != "canonical" and not pushes
        assert audit["binding_valid"] is False
        assert conn.rows["canonical"]["content"] == ("Concurrent edit" if change == "after_generation" else body)
        if change == "json_partial":
            assert sessions[0].target_state("canonical")["db_body_complete"] is True


@pytest.mark.parametrize("bad", ["unobserved", "unpublished", "missing_date", "missing_version", "empty"])
def test_invalid_target_never_reaches_writer(monkeypatch, setup, bad):
    article, conn, _ = setup
    target = canonical_row(article)
    if bad != "unobserved": conn.rows["canonical"] = target
    if bad == "unpublished": target["status"] = "draft"
    if bad == "missing_date": target["date"] = None
    if bad == "missing_version": target["updated_at"] = None
    if bad == "empty": target["content"] = target["translations"]["en"]["html_content"] = " "
    sessions, _ = inject_history(monkeypatch, conn.rows)
    class Generator:
        async def _research_candidate(self, item, recent_articles=None, *, history_session):
            history_session.search(item)
            return dossier("UPDATE_EXISTING")
        async def generate_article(self, *a, **k): pytest.fail("Invalid target reached writer")
    assert asyncio.run(publisher.process_candidate(dict(title="Series"), generator_factory=Generator)) == []
    assert sessions and sessions[0].public_context()["search_count"] == 1


@pytest.mark.parametrize("receipt", ["valid", "missing", "changed", "partial", "invalid_version"])
def test_persisted_revision_uses_original_receipt_not_latest_canonical(monkeypatch, manual_setup, receipt):
    from test_manual_agent_publish import model_result
    source, conn, pushes, generator = manual_setup
    for number in range(5):
        conn.rows['peer-%d' % number] = dict(canonical_row(source), slug='peer-%d' % number)
    target = canonical_row(source)
    conn.rows["canonical"] = target
    conn.runs[1]["dossier"].update(decision="UPDATE_EXISTING", existing_article_slug="canonical")
    payload = dict(canonical_target_slug="canonical", canonical_target_version=VERSION.isoformat(),
                   canonical_target_complete=receipt != "partial")
    if receipt == "missing": payload.pop("canonical_target_version")
    if receipt == "invalid_version": payload["canonical_target_version"] = "known-version"
    if receipt == "changed": target["updated_at"] = datetime(2026, 2, 1, tzinfo=timezone.utc)
    conn.audits[-1]["audit_payload"] = __import__("json").dumps(payload)
    before = copy.deepcopy(conn.rows)
    sessions, queries = inject_history(monkeypatch, conn.rows)
    forbidden_legacy(monkeypatch)
    calls = []
    async def model(system, user):
        calls.append(user)
        return model_result("SHIP")
    generator._agent_model_call = model
    saved = asyncio.run(publisher.publish_draft_fresh("revision", generator_factory=lambda: generator))
    assert saved["_manual_published"] is (receipt == "valid")
    if receipt != "valid":
        assert conn.rows == before and not pushes and not calls
        assert saved["quality_audit"]["binding_valid"] is False
    else:
        assert len(calls) == 1 and saved["slug"] == "canonical"
        assert saved["quality_audit"]["canonical_target_version"] == VERSION.isoformat()
        assert saved["quality_audit"]["canonical_target_complete"] is True
        assert sessions[0].target_state("canonical")["body_read"]
        assert any("updated_at = %s" in sql and "content_length" not in sql for sql, _ in queries)


# Import the existing persisted-draft fixture only after the helper definitions
# (its setup injects the same real HistorySession / DB boundary adapter).
from test_manual_agent_publish import manual_setup
from test_agent_audit_persistence import state_setup


@pytest.mark.parametrize("tool_limit", [0, 1])
def test_manual_history_reads_obey_shared_budget(monkeypatch, manual_setup, tool_limit):
    from editorial_runtime import budget_scope
    from test_manual_agent_publish import store_target_receipt, TARGET_VERSION
    source, conn, pushes, generator = manual_setup
    conn.rows["canonical"] = dict(canonical_row(source), updated_at=TARGET_VERSION)
    conn.runs[1]["dossier"].update(decision="UPDATE_EXISTING", existing_article_slug="canonical")
    store_target_receipt(conn)
    before = copy.deepcopy(conn.rows)
    async def forbidden(*a, **k): pytest.fail("Exhausted history budget reached model")
    generator._agent_model_call = forbidden
    with budget_scope(tool_calls=tool_limit) as budget:
        saved = asyncio.run(publisher.publish_draft_fresh("revision", generator_factory=lambda: generator))
    assert not saved["_manual_published"] and conn.rows == before and not pushes
    assert budget["tool"] == tool_limit


def test_manual_fresh_review_persists_actual_review_prompt_usage(manual_setup):
    from test_manual_agent_publish import model_result
    source, conn, pushes, generator = manual_setup
    async def model(*a, **k): return model_result('SHIP')
    generator._agent_model_call = model
    saved = asyncio.run(publisher.publish_draft_fresh('revision', generator_factory=lambda: generator))
    usage = saved['quality_audit']['history_stage_usage']
    assert saved['_manual_published']
    assert len(usage['review']) == 1
    assert usage['review'][0]['body_chars'] == 0
