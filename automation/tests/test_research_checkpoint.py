"""Exercise candidate recovery with the real research/review controllers and fake I/O."""
import asyncio
import copy
import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from psycopg2.errors import LockNotAvailable

import agent_persistence
import editorial_discovery
import editorial_runtime as runtime
import publisher
from agent_fixtures import FakeResearchTools, finish_review, valid_dossier, valid_judgment
from ai_quality_judge import judge_article_quality
from article_history import HistorySession
from harness_trace import trace_run
from history_fixtures import RecordingConnection, summary_row
from research_agent import run_research_agent
from review_protocol import attach_review_trace
from source_catalog import StoredCandidate, prepare_seed
from test_agentic_publisher import setup


class Interruption(BaseException):
    """Crash at the handoff, outside the normal retry/error handler."""


class CandidateStore:
    """Transaction fake at the SQL boundary, with persisted state surviving a new run."""

    def __init__(self):
        class Page:
            def fetch(self, url):
                return dict(final_url=url, title="Anime title premiere",
                            text="The anime premieres October 7.", html_excerpt="<p>Premiere</p>")

        self.candidate = prepare_seed(StoredCandidate(
            id=42, slug="candidate", link="https://example.com/official", title="Anime title premiere",
            category="News", date="2026-09-28", keywords=["Anime title"], operational_metadata={},
        ), Page())
        self.candidate.pop("_verified_source")
        self.candidate["is_processed"] = False
        self.runs = {}
        self.interrupt_on_claim = False
        self.invalidate_on_claim = None
        self.on_row_lock = None
        self.fail_on_archive_read = False
        self.fail_on_update = False
        self.fail_on_commit = False
        self.update_attempts = 0
        self.commit_count = 0

    def connection(self):
        return CandidateConnection(self)


class CandidateConnection:
    def __init__(self, store):
        self.store = store
        self.pending_runs = copy.deepcopy(store.runs)
        self.pending_candidate = copy.deepcopy(store.candidate)
        self.row = None
        self.rowcount = 0

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params):
        query = " ".join(sql.split())
        self.row = None
        self.rowcount = 0
        if query.startswith("INSERT INTO agent_research_runs"):
            columns = re.search(r"agent_research_runs\s*\((.*?)\) VALUES", query).group(1)
            record = dict(zip(columns.split(", "), params))
            record["id"] = len(self.pending_runs) + 1
            record["created_at"] = datetime.now(timezone.utc)
            record["dossier"] = json.loads(record["dossier"])
            record["public_candidate"] = json.loads(record["public_candidate"])
            self.pending_runs[record["id"]] = record
            self.row = (record["id"],)
        elif query.startswith("SELECT ") and "FROM agent_research_runs" in query:
            if self.store.fail_on_archive_read:
                raise RuntimeError("simulated archive query failure")
            fields = query.split(" FROM agent_research_runs")[0].removeprefix("SELECT ").split(", ")
            record = self.pending_runs.get(params[0])
            if record and record["candidate_id"] == params[1]:
                self.row = tuple(record[key] for key in fields)
        elif query.startswith("SELECT ") and "FROM scraped_news" in query:
            if "FOR UPDATE" in query and self.store.on_row_lock is not None:
                self.store.on_row_lock()
            if "FOR UPDATE" in query and self.store.invalidate_on_claim:
                if "research_checkpoint" in self.pending_candidate["operational_metadata"]:
                    change = self.store.invalidate_on_claim
                    self.store.invalidate_on_claim = None
                    if change == "claimed":
                        self.store.candidate["operational_metadata"].pop("research_checkpoint")
                    else:
                        self.store.candidate["operational_metadata"]["refresh_pending"] = True
                    self.pending_candidate = copy.deepcopy(self.store.candidate)
            fields = query.split(" FROM scraped_news")[0].removeprefix("SELECT ").split(", ")
            if params[0] == self.pending_candidate["id"]:
                self.row = tuple(self.pending_candidate.get(key) for key in fields)
        elif query.startswith("UPDATE scraped_news SET operational_metadata="):
            self.store.update_attempts += 1
            if self.store.fail_on_update:
                raise RuntimeError("simulated checkpoint update failure")
            metadata, identity = params
            assert "WHERE id = %s" in query
            assert identity == self.pending_candidate["id"]
            value = json.loads(metadata)
            if self.store.interrupt_on_claim and "research_checkpoint" not in value:
                raise Interruption
            self.pending_candidate["operational_metadata"] = value
            self.rowcount = 1
        else:
            raise AssertionError(f"Unexpected query: {query}")

    def fetchone(self):
        return self.row

    def commit(self):
        if self.store.fail_on_commit:
            raise RuntimeError("simulated checkpoint commit failure")
        self.store.runs = copy.deepcopy(self.pending_runs)
        self.store.candidate = copy.deepcopy(self.pending_candidate)
        self.store.commit_count += 1

    def rollback(self):
        self.pending_runs = copy.deepcopy(self.store.runs)
        self.pending_candidate = copy.deepcopy(self.store.candidate)


@pytest.fixture
def scenario(monkeypatch, setup):
    article, published, pushes = setup
    store = CandidateStore()
    peers = []
    calls = dict(research_model=0, external_research=0, history=0, writing=0, review=0)
    traces = []
    deferrals = []
    verdict = ["SHIP"]
    decisions = ["WRITE_NEW"]
    extra_history = [False]
    refresh_during_research = [False]
    history_fault = [False]
    history_queries = []

    def get_history_connection():
        calls["history"] += 1
        conn = RecordingConnection(RuntimeError("lookup failed") if history_fault[0] else copy.deepcopy(peers))
        history_queries.append(conn.queries)
        return conn

    monkeypatch.setattr(publisher, "HistorySession", lambda: HistorySession(get_history_connection))
    monkeypatch.setattr(editorial_discovery, "save_prepared_source", lambda _item: False)
    monkeypatch.setattr(editorial_discovery, "defer_source", lambda *a, **kw: deferrals.append((a, kw)))
    monkeypatch.setattr(publisher, "save_research_run", agent_persistence.save_research_run)
    monkeypatch.setattr(agent_persistence, "get_connection", store.connection)
    monkeypatch.setattr(agent_persistence, "release_connection", lambda _conn: None)
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", lambda *a: True)
    monkeypatch.setattr(publisher, "_warm_published_article", lambda _slug: None)
    monkeypatch.setattr(runtime, "record_publication", lambda *_a, **_kw: None)
    monkeypatch.setattr(runtime, "guard_publication", lambda _cursor: None)

    class Generator:
        async def _research_candidate(self, item, *, history_session):
            dossier = valid_dossier()
            dossier["decision"] = decisions[0]
            turns = [
                {"action": "fetch_url", "arguments": {"url": item["link"]}, "reason": "Read original"},
                {"action": "finish_research", "arguments": {"dossier": dossier}, "reason": "Evidence found"},
            ]
            if extra_history[0]:
                action = ({"action": "get_site_article", "arguments": {"slug": "unobserved"}}
                          if extra_history[0] == "body" else
                          {"action": "find_similar_articles", "arguments": {"topic": "Anime title"}})
                turns.insert(0, dict(action, reason="Check another angle"))
            if dossier["decision"] == "UPDATE_EXISTING":
                dossier["existing_article_slug"] = "frieren-season-2"

            async def model(*_args):
                calls["research_model"] += 1
                action = turns.pop(0)
                if refresh_during_research[0] and action["action"] == "finish_research":
                    store.candidate["operational_metadata"]["refresh_pending"] = True
                return action

            class Tools(FakeResearchTools):
                def fetch_url(self, url):
                    calls["external_research"] += 1
                    return super().fetch_url(url)

                def find_similar_articles(self, topic):
                    return history_session.search(topic)

                def get_site_article(self, slug):
                    return history_session.get_site_article(slug)

            tools = Tools()
            tools.history_session = history_session
            result = await run_research_agent(item, model, tools)
            result["research_model"] = "offline"
            return result

        async def generate_article(self, item, *, research_dossier, history_session):
            calls["writing"] += 1
            draft = copy.deepcopy(article)
            judgment = valid_judgment()
            if verdict[0] == "BLOCK":
                judgment.update(verdict="BLOCK", recommended_action="ABANDON")

            async def model(*_args, **_kwargs):
                calls["review"] += 1
                return finish_review(judgment)

            audit = await judge_article_quality(draft, research_dossier, [], model,
                                                history_session=history_session)
            audit["model_name"] = "offline-review"
            draft["quality_audit"] = audit
            attach_review_trace(draft, audit)
            return draft

    def run(identity="scheduled", *, manual=False, **kwargs):
        # New process-local run and HistorySession; only committed candidate/archive data survive.
        from contextlib import nullcontext
        with (nullcontext() if manual else runtime.run_scope(identity)), trace_run("test", sink=traces.append):
            return asyncio.run(publisher.process_candidate(copy.deepcopy(store.candidate),
                                                           generator_factory=Generator, **kwargs))

    return dict(store=store, calls=calls, run=run, peers=peers, verdict=verdict,
                traces=traces, deferrals=deferrals, published=published, pushes=pushes, article=article,
                decisions=decisions, extra_history=extra_history, history_fault=history_fault,
                history_queries=history_queries, refresh_during_research=refresh_during_research)


def _interrupt(scenario):
    store = scenario["store"]
    store.interrupt_on_claim = True
    with pytest.raises(Interruption):
        scenario["run"]("first-round")
    store.interrupt_on_claim = False
    assert len(store.runs) == 1
    assert "research_checkpoint" in store.candidate["operational_metadata"]
    assert scenario["calls"]["writing"] == 0
    assert scenario["calls"]["review"] == 0


@pytest.mark.parametrize("control", [False, True])
def test_interrupted_research_resumes_only_when_checkpoint_exists(scenario, control):
    scenario["store"].candidate["operational_metadata"]["discovery_hint"] = "retained"
    _interrupt(scenario)
    store, calls = scenario["store"], scenario["calls"]
    before = dict(calls)
    if control:
        store.candidate["operational_metadata"].pop("research_checkpoint")
    saved = scenario["run"]("next-round")
    assert saved["status"] == "published"
    assert saved["quality_audit"]["research_run_id"] == (2 if control else 1)
    assert calls["research_model"] - before["research_model"] == (2 if control else 0)
    assert calls["external_research"] - before["external_research"] == int(control)
    assert calls["history"] - before["history"] == 1
    assert calls["writing"] == calls["review"] == 1
    assert len(store.runs) == (2 if control else 1)
    assert "research_checkpoint" not in store.candidate["operational_metadata"]
    assert store.candidate["operational_metadata"]["discovery_hint"] == "retained"
    if not control:
        assert any(e["stage"] == "research_handoff" and e["payload"].get("result_status") == "checkpoint_hit"
                   and e["payload"].get("research_run_id") == 1 for e in scenario["traces"])


@pytest.mark.parametrize("change", ["body", "title", "redirect", "policy", "expired", "peers", "peer_version", "invalid_archive"])
def test_incompatible_checkpoint_runs_fresh_research(scenario, change):
    if change == "peer_version":
        scenario["peers"].append(summary_row())
    _interrupt(scenario)
    store, calls = scenario["store"], scenario["calls"]
    item = store.candidate
    meta = item["operational_metadata"]
    if change == "body":
        from hashlib import sha256
        item["text_content"] += " New details."
        meta["verified_fetch"]["sha256"] = sha256(item["text_content"].encode()).hexdigest()
    elif change == "title":
        item["title"] += " new details"
    elif change == "redirect":
        meta["verified_fetch"]["final_url"] += "-new"
    elif change == "policy":
        meta["research_checkpoint"]["policy"] = "obsolete"
    elif change == "expired":
        store.runs[1]["created_at"] -= timedelta(hours=25)
    elif change == "peers":
        scenario["peers"].append(summary_row())
    elif change == "peer_version":
        scenario["peers"][0]["updated_at"] += timedelta(seconds=1)
    else:
        store.runs[1]["dossier"]["sources"] = []
    before = dict(calls)
    saved = scenario["run"]("next-round")
    assert saved["quality_audit"]["research_run_id"] == 2
    assert calls["research_model"] - before["research_model"] == 2
    assert calls["history"] - before["history"] == 1


def test_lookup_failure_defers_without_faking_empty_or_discarding_checkpoint(scenario):
    _interrupt(scenario)
    scenario["history_fault"][0] = True
    assert scenario["run"]("next-round") == []
    assert scenario["calls"]["research_model"] == 2
    assert scenario["calls"]["writing"] == 0
    assert type(scenario["deferrals"][0][1]["error"]).__name__ == "ResearchUnavailable"
    assert "research_checkpoint" in scenario["store"].candidate["operational_metadata"]


def test_archive_read_failure_defers_without_starting_research(scenario):
    _interrupt(scenario)
    scenario["store"].fail_on_archive_read = True
    assert scenario["run"]("next-round") == []
    assert scenario["calls"]["research_model"] == 2
    assert scenario["calls"]["history"] == 1
    assert scenario["calls"]["writing"] == 0
    assert isinstance(scenario["deferrals"][0][1]["error"], RuntimeError)
    assert "research_checkpoint" in scenario["store"].candidate["operational_metadata"]


def test_resumed_dossier_cannot_publish_a_blocked_draft(scenario):
    _interrupt(scenario)
    scenario["verdict"][0] = "BLOCK"
    saved = scenario["run"]("next-round")
    assert saved["status"] == "draft"
    assert not scenario["pushes"]
    assert scenario["calls"]["research_model"] == 2
    assert scenario["calls"]["review"] == 1


def test_resumed_dossier_cannot_bypass_technical_gate(scenario):
    _interrupt(scenario)
    scenario["article"]["cover_image"] = "/uploads/not-found.png"
    saved = scenario["run"]("next-round")
    assert saved["status"] == "draft"
    assert saved["quality_audit"]["verdict"] == "SHIP"
    assert saved["quality_audit"]["technical_blockers"]
    assert scenario["calls"]["review"] == 1
    assert not scenario["pushes"]


def test_matching_draft_takes_priority_over_checkpoint(scenario, monkeypatch):
    import manual_publishing
    _interrupt(scenario)
    store = scenario["store"]
    meta = store.candidate["operational_metadata"]
    meta.update(draft_slug="existing-draft", draft_source_hash=meta["verified_fetch"]["sha256"])
    monkeypatch.setattr(editorial_discovery, "load_candidates", lambda: [copy.deepcopy(store.candidate)])

    class Generator:
        async def _agent_model_call(self, *_args):
            return {"selected_ids": [42]}

    async def review_draft(slug, _factory):
        assert slug == "existing-draft"
        return {"_new_publication": True, "_manual_published": True, "slug": slug}

    monkeypatch.setattr(manual_publishing, "publish_draft_fresh", review_draft)
    with runtime.run_scope("next-round"):
        assert asyncio.run(publisher._run_editorial_pipeline(Generator))[0]["slug"] == "existing-draft"
    assert scenario["calls"]["writing"] == 0
    assert len(store.runs) == 1


@pytest.mark.parametrize("path", ["manual", "force_draft", "backup", "extra_history", "extra_body", "abandon", "update"])
def test_paths_outside_scope_do_not_write_checkpoint(scenario, path):
    kwargs = {}
    if path in ("manual", "force_draft"):
        kwargs[path] = True
    elif path == "backup":
        scenario["store"].candidate["_trusted_direct"] = True
    elif path in ("extra_history", "extra_body"):
        scenario["extra_history"][0] = "body" if path == "extra_body" else True
    elif path == "abandon":
        scenario["decisions"][0] = "ABANDON"
    else:
        scenario["decisions"][0] = "UPDATE_EXISTING"
        scenario["peers"].append(summary_row())
    scenario["run"](**kwargs)
    assert len(scenario["store"].runs) == 1
    assert scenario["store"].update_attempts == 0


def test_archive_and_checkpoint_share_a_transaction(scenario):
    store = scenario["store"]
    store.fail_on_update = True
    assert scenario["run"]() == []
    assert store.update_attempts == 1
    assert not store.runs
    assert store.commit_count == 0
    assert scenario["calls"]["writing"] == 0


@pytest.mark.parametrize("race", ["claimed", "refresh_pending"])
def test_changed_row_during_claim_never_enters_writer(scenario, race):
    _interrupt(scenario)
    scenario["store"].invalidate_on_claim = race
    assert scenario["run"]("next-round") == []
    assert scenario["calls"]["writing"] == 0
    assert scenario["calls"]["research_model"] == 2
    assert len(scenario["store"].runs) == 1


@pytest.mark.parametrize("fault", ["row_locked", "commit_failed"])
def test_failed_claim_never_starts_writing_and_retains_checkpoint(scenario, fault):
    _interrupt(scenario)
    store = scenario["store"]
    if fault == "row_locked":
        def unavailable():
            raise LockNotAvailable("simulated writer owns the row lock")
        store.on_row_lock = unavailable
    else:
        store.fail_on_commit = True
    assert scenario["run"]("next-round") == []
    assert scenario["calls"]["writing"] == 0
    assert scenario["calls"]["research_model"] == 2
    assert "research_checkpoint" in store.candidate["operational_metadata"]
    assert len(scenario["deferrals"]) == int(fault == "commit_failed")


@pytest.mark.parametrize("extra_history", [False, True])
def test_source_refresh_during_first_research_does_not_reach_writer(scenario, extra_history):
    scenario["extra_history"][0] = extra_history
    scenario["refresh_during_research"][0] = True
    assert scenario["run"]() == []
    assert scenario["calls"]["writing"] == 0
    assert scenario["store"].update_attempts == 0
    assert not scenario["deferrals"]


def test_archive_expiring_during_claim_restarts_research(scenario, monkeypatch):
    _interrupt(scenario)
    store = scenario["store"]
    now = [datetime.now(timezone.utc)]

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return now[0].astimezone(tz)

    monkeypatch.setattr(agent_persistence, "datetime", Clock)
    store.runs[1]["created_at"] = Clock.fromtimestamp((now[0] - timedelta(hours=23)).timestamp(), tz=timezone.utc)

    def expire_while_locking():
        store.on_row_lock = None
        now[0] += timedelta(hours=2)

    store.on_row_lock = expire_while_locking
    saved = scenario["run"]("next-round")
    assert saved["quality_audit"]["research_run_id"] == 2
    assert scenario["calls"] == dict(research_model=4, external_research=2, history=2, writing=1, review=1)
