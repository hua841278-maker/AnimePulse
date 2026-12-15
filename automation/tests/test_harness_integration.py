"""Real controllers and fake I/O: no production DB, model or publication call."""
import asyncio
import copy
import json
from types import SimpleNamespace

import pytest

from test_agentic_publisher import setup


def provider(monkeypatch, usage=None, failure=None, log_failure=False):
    import generator
    ai = generator.AIGenerator.__new__(generator.AIGenerator)
    ai.settings = {'text_model':'offline', 'text_api_key':'sk-PRIVATE-CREDENTIAL', 'text_max_retries':1}
    def post(*args, **kwargs):
        if failure:
            raise failure
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {
            'choices':[{'message':{'content':'{"ok":true}'}, 'finish_reason':'stop'}],
            'usage':{} if usage is None else usage})
    def log(*args):
        if log_failure:
            raise RuntimeError('private log unavailable')
        return 77
    monkeypatch.setattr(generator.requests, 'post', post)
    monkeypatch.setattr(ai, '_log_token_usage', log)
    for name in ('debug','warn','error','db_log'):
        monkeypatch.setattr(generator.L, name, lambda *a, **k: None)
    return ai


def test_candidate_trace_links_real_research_review_and_publish(monkeypatch, setup):
    import publisher
    import editorial_runtime
    from harness_trace import trace_run
    from research_agent import run_research_agent
    from ai_quality_judge import judge_article_quality
    from review_protocol import attach_review_trace
    from agent_fixtures import FakeResearchTools, ScriptedModel, valid_dossier, finish_review
    base, connection, pushes = setup
    monkeypatch.setattr(editorial_runtime, 'active', lambda: False)
    class Generator:
        async def _research_candidate(self, item, recent=None, *, history_session):
            model = ScriptedModel([
                {'action':'fetch_url','arguments':{'url':'https://example.com/official'},'reason':'Read'},
                {'action':'finish_research','arguments':{'dossier':valid_dossier()},'reason':'Enough'}])
            tools = FakeResearchTools()
            tools.history_session = history_session
            return await run_research_agent(item, model.call, tools)
        async def generate_article(self, item, **kwargs):
            article = copy.deepcopy(base)
            audit = await judge_article_quality(article, kwargs['research_dossier'], [],
                                                ScriptedModel([finish_review()]).call)
            audit['model_name'] = 'offline'
            article['quality_audit'] = audit
            attach_review_trace(article, audit)
            return article
    events = []
    monkeypatch.setattr(publisher, '_warm_published_article', lambda *_: None)
    with trace_run('test', sink=events.append):
        result = asyncio.run(publisher.process_candidate({'id':17, 'title':'News'},
            generator_factory=Generator, recent_articles=[], mark_processed=False))
    assert result['status'] == 'published' and connection.commits == 1
    stages = {e['stage'] for e in events if e['event_type'] == 'stage_start'}
    assert {'candidate','research','generation','review','publish'} <= stages
    assert len({e['run_id'] for e in events}) == 1
    payloads = [e['payload'] for e in events]
    assert any(p.get('candidate_id') == 17 for p in payloads)
    assert any(p.get('research_run_id') == 1 for p in payloads)
    assert any(p.get('slug') == 'new-news' and p.get('result_status') == 'published' for p in payloads)
    assert all('content' not in p and 'prompt' not in p for p in payloads)


@pytest.mark.parametrize('usage,expected', [({}, None),
    ({'prompt_tokens':15,'completion_tokens':5,'total_tokens':20}, 20)])
def test_actual_provider_attempt_links_usage_without_double_accounting(monkeypatch, usage, expected):
    from harness_trace import trace_run, trace_span
    from editorial_runtime import budget_scope
    ai = provider(monkeypatch, usage)
    events = []
    with trace_run('test', sink=events.append):
        with trace_span('writing'):
            with budget_scope(model_calls=1, tool_calls=0, seconds=5) as budget:
                assert asyncio.run(ai._call_text_model('private prompt', strict=True, attempt_limit=1))
                assert budget['model'] == 1
    attempts = [e for e in events if e['event_type'] == 'provider_end']
    assert len(attempts) == 1
    assert attempts[0]['payload']['total_tokens'] == expected
    assert attempts[0]['payload']['token_log_id'] == 77
    assert attempts[0]['payload']['model_name'] == 'offline'
    assert 'private prompt' not in json.dumps(events) and 'PRIVATE-CREDENTIAL' not in json.dumps(events)


def test_provider_failure_is_traced_without_secret(monkeypatch):
    import requests
    from harness_trace import trace_run
    from generator import TextModelError
    ai = provider(monkeypatch, failure=requests.Timeout('sk-PRIVATE-CREDENTIAL'))
    events = []
    with trace_run('test', sink=events.append):
        with pytest.raises(TextModelError):
            asyncio.run(ai._call_text_model('private', strict=True, attempt_limit=1))
    assert len([e for e in events if e['event_type'] == 'provider_error']) == 1
    assert 'PRIVATE-CREDENTIAL' not in json.dumps(events)


def test_token_log_failure_does_not_turn_success_into_provider_retry(monkeypatch):
    from harness_trace import trace_run
    ai = provider(monkeypatch, log_failure=True)
    events = []
    with trace_run('test', sink=events.append):
        result = asyncio.run(ai._call_text_model('private', strict=True, attempt_limit=1))
    assert result == '{"ok":true}'
    attempts = [e for e in events if e['event_type'] == 'provider_end']
    assert len(attempts) == 1 and attempts[0]['payload']['token_log_id'] is None


def test_manual_entry_creates_own_trace_not_a_scheduled_run(monkeypatch):
    import publisher
    import editorial_runtime
    from harness_trace import trace_run
    from manual_publishing import publish_draft_fresh
    monkeypatch.setattr(publisher, 'agentic_seo_enabled', lambda: True)
    monkeypatch.setattr(publisher, 'get_draft_review_context', lambda slug: None)
    def forbidden(*args, **kwargs):
        raise AssertionError('manual task must not create scheduled run')
    monkeypatch.setattr(editorial_runtime, 'start_run', forbidden)
    events = []
    # Capture the default sink while allowing the actual manual root to be created.
    import harness_trace
    monkeypatch.setenv('ANIME_AGENT_TRACE_ENABLED', '1')
    monkeypatch.setattr(harness_trace, 'PostgresSink', lambda: events.append)
    with pytest.raises(LookupError):
        asyncio.run(publish_draft_fresh('missing'))
    roots = [e for e in events if e['event_type'] == 'run_start']
    assert len(roots) == 1 and roots[0]['run_id'].startswith('manual:')


def test_audit_persistence_returns_real_identity_for_committed_handoff(setup):
    import publisher
    from test_agentic_publisher import review
    article, connection, _ = setup
    class AuditCursor:
        def execute(self, sql, params):
            self.row = (45,) if 'RETURNING id' in sql else None
        def fetchone(self):
            return self.row
    assert publisher.save_quality_audit(AuditCursor(), article['slug'], review(article)) == 45


def test_diagnostic_save_is_not_traced_as_a_new_publication(setup):
    import publisher
    from harness_trace import trace_run
    from test_agentic_publisher import review, Cursor
    article, connection, _ = setup
    audit = review(article, verdict='BLOCK')
    events = []
    with trace_run('test', sink=events.append):
        saved = publisher._save_manual_diagnostic(connection.cur, connection,
            Cursor._row(article), article['slug'], audit)
    assert saved['status'] == 'published' and saved['_manual_published'] is False
    handoff = [e['payload'] for e in events
               if e['stage'] == 'publication_handoff' and e['event_type'] == 'stage_end'][0]
    assert handoff['phase'] == 'diagnostic_only'


@pytest.mark.parametrize('commit_failure', [False, True])
def test_publication_handoff_uses_committed_audit_identity_only(setup, commit_failure):
    import publisher
    from harness_trace import trace_run
    from test_agentic_publisher import review
    article, connection, _ = setup
    review(article)
    connection.fail_commit = commit_failure
    original_execute = connection.cur.execute
    def execute(sql, params=None):
        original_execute(sql, params)
        if 'INSERT INTO article_quality_audits' in sql and 'RETURNING id' in sql:
            connection.cur.row = (45,)
    connection.cur.execute = execute
    events = []
    with trace_run('test', sink=events.append):
        if commit_failure:
            with pytest.raises(RuntimeError, match='commit failed'):
                publisher.publish_article(article)
        else:
            assert publisher.publish_article(article)['status'] == 'published'
    handoffs = [e['payload'] for e in events
                if e['stage'] == 'publication_handoff' and e['event_type'] == 'stage_end']
    if commit_failure:
        assert handoffs == [] and connection.rollbacks == 1
    else:
        assert connection.commits == 1
        assert handoffs[0]['audit_id'] == 45
        assert handoffs[0]['article_fingerprint'] == article['quality_audit']['article_fingerprint']
        assert handoffs[0]['research_run_id'] == 1
        assert handoffs[0]['phase'] == 'new_publication'
