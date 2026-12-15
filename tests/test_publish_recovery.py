"""Small offline regression set for the exact production publication failures."""
import asyncio
import copy
import json
import os
from pathlib import Path
import re
import sys

import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "automation"))
if os.environ.get("ANIME_REPAIR_SNAPSHOT"):
    sys.path.insert(0, os.environ["ANIME_REPAIR_SNAPSHOT"])
import database
import generator
from agent_contracts import AgentContractError


class Schema:
    def __init__(self):
        self.tables = {
            "articles": dict.fromkeys(("translations", "schema_data", "likes_count", "comments_count"), "old"),
            "analytics": {"ip_address": "old"},
            "scraped_news": {"extra_images": "old"},
        }
        self.pending = copy.deepcopy(self.tables)
        self.commits = self.rollbacks = 0
        self.fail = False

    def cursor(self): return self
    def close(self): pass
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def execute(self, sql, params=None):
        if self.fail and "CREATE TABLE IF NOT EXISTS agent_research_runs" in sql:
            raise RuntimeError("migration denied")
        create = re.search(r"CREATE TABLE IF NOT EXISTS (\w+)\s*\((.*)\);", sql, re.S)
        if create:
            name, body = create.groups()
            self.pending.setdefault(name, {line.strip().split()[0]: line.strip()
                                           for line in body.splitlines() if line.strip()})
        alter = re.search(r"ALTER TABLE (\w+)\s+ADD COLUMN (IF NOT EXISTS )?(\w+) (.*?);", sql, re.S)
        if alter:
            name, safe, col, definition = alter.groups()
            if not safe and col in self.pending[name]:
                raise RuntimeError("duplicate column")
            self.pending[name].setdefault(col, definition)
    def commit(self):
        self.tables = copy.deepcopy(self.pending)
        self.commits += 1
    def rollback(self):
        self.pending = copy.deepcopy(self.tables)
        self.rollbacks += 1


def test_migration_creates_agent_schema_twice_without_losing_changes(monkeypatch):
    c = Schema()
    monkeypatch.setattr(database, "get_connection", lambda: c)
    monkeypatch.setattr(database, "release_connection", lambda c: None)
    database.init_db()
    database.init_db()
    assert c.rollbacks == 0
    assert c.commits == 2
    assert "TIMESTAMPTZ" in c.tables["articles"]["published_at"]
    assert "agent_research_runs" in c.tables
    assert "article_indexing_observations" in c.tables
    assert {"judge_evidence", "research_run_id", "audit_payload", "article_fingerprint"} <= set(c.tables["article_quality_audits"])


def test_migration_failure_raises_and_preserves_previous_schema(monkeypatch):
    c = Schema(); c.fail = True
    original = copy.deepcopy(c.tables)
    monkeypatch.setattr(database, "get_connection", lambda: c)
    monkeypatch.setattr(database, "release_connection", lambda c: None)
    with pytest.raises(RuntimeError, match="migration denied"):
        database.init_db()
    assert c.tables == original and c.commits == 0


@pytest.fixture
def ai(monkeypatch):
    obj = object.__new__(generator.AIGenerator)
    obj.settings = {"text_model": "Qwen/Qwen3.5-35B-A3B", "text_pro_model": "Qwen/Qwen3.5-122B-A10B",
                    "text_api_key": "not-a-real-key", "text_max_retries": "2"}
    obj._log_token_usage = lambda *args: None
    monkeypatch.setattr(generator.L, "db_log", lambda *args, **kwargs: None)
    async def sleep(_seconds): pass
    monkeypatch.setattr(asyncio, "sleep", sleep)
    for name in ("warn", "error", "debug"):
        monkeypatch.setattr(generator.L, name, lambda *args: None)
    return obj


def response(status=200, content='{"ok":true}', finish="stop"):
    r = requests.Response()
    r.status_code = status
    r.url = "https://api.siliconflow.cn/v1/chat/completions"
    payload = {"choices": [{"message": {"content": content}, "finish_reason": finish}], "usage": {}}
    if status != 200:
        payload = {"code": 30003, "message": "Model disabled.", "data": None}
    r._content = json.dumps(payload).encode()
    return r


def test_agent_http_403_is_not_json_error_or_retried(ai, monkeypatch):
    calls = []
    def post(*args, **kwargs): calls.append(kwargs); return response(403)
    monkeypatch.setattr(generator.requests, "post", post)
    with pytest.raises(AgentContractError, match="403.*30003"):
        asyncio.run(ai._agent_model_call("Return JSON", "{}"))
    assert len(calls) == 1


def test_agent_requests_json_and_non_thinking_for_available_qwen(ai, monkeypatch):
    calls = []
    def post(*args, **kwargs): calls.append(kwargs["json"]); return response()
    monkeypatch.setattr(generator.requests, "post", post)
    assert json.loads(asyncio.run(ai._agent_model_call("Return JSON", "{}"))) == {"ok": True}
    assert calls[0]["response_format"] == {"type": "json_object"}
    assert calls[0]["enable_thinking"] is False


@pytest.mark.parametrize("content,finish,reason", [('garbage', 'stop', 'invalid_json'),
                                                      ('{"ok":', 'length', 'truncated'),
                                                      ('', 'stop', 'empty_response')])
def test_strict_call_identifies_response_failure(ai, monkeypatch, content, finish, reason):
    monkeypatch.setattr(generator.requests, "post", lambda *args, **kwargs: response(content=content, finish=finish))
    with pytest.raises(AgentContractError, match=reason):
        asyncio.run(ai._agent_model_call("Return JSON", "{}"))


def test_temporary_failure_can_retry_and_return_valid_json(ai, monkeypatch):
    replies = iter([response(503), response()])
    monkeypatch.setattr(generator.requests, "post", lambda *args, **kwargs: next(replies))
    assert json.loads(asyncio.run(ai._agent_model_call("Return JSON", "{}"))) == {"ok": True}


def test_default_models_do_not_reintroduce_disabled_397b(monkeypatch):
    class EmptySettings:
        def cursor(self): return self
        def execute(self, sql): pass
        def fetchall(self): return []
        def close(self): pass
    monkeypatch.setattr(generator, "get_db_connection", EmptySettings)
    monkeypatch.setattr(generator, "release_connection", lambda c: None)
    s = generator.get_ai_settings()
    assert s["text_model"] == s["text_flash_model"] == "Qwen/Qwen3.5-35B-A3B"
    assert s["text_pro_model"] == "Qwen/Qwen3.5-122B-A10B"
