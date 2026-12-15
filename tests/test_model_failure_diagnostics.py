"""Safe failure metadata, without paid API calls or article generation."""
import asyncio
import json
import os
from pathlib import Path
import sys

import pytest
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'automation'))
if os.environ.get('ANIME_REPAIR_SNAPSHOT'):
    sys.path.insert(0, os.environ['ANIME_REPAIR_SNAPSHOT'])
import generator
from agent_contracts import AgentContractError
from test_publish_recovery import ai, response


@pytest.mark.parametrize('content,finish,category', [
    ('SECRET_RESPONSE', 'length', 'truncated'),
    ('SECRET_RESPONSE', 'stop', 'invalid_json'),
    ('', 'stop', 'empty_response'),
    ('SECRET_RESPONSE', 'content_filter', 'content_filtered'),
])
def test_rejected_response_saves_only_safe_metadata(ai, monkeypatch, content, finish, category):
    ai.settings.update(text_max_retries='1', text_max_tokens='8192')
    reply = response(content=content, finish=finish)
    data = reply.json()
    data['usage'] = {'prompt_tokens': 123, 'completion_tokens': 8192, 'total_tokens': 8315,
                     'secret_provider_field': 'SECRET_USAGE'}
    data['choices'][0]['message']['reasoning_content'] = 'SECRET_THOUGHT'
    reply._content = json.dumps(data).encode()
    saved = []
    monkeypatch.setattr(generator.requests, 'post', lambda *args, **kwargs: reply)
    monkeypatch.setattr(generator.L, 'db_log', lambda level, module, message, details: saved.append(details))
    with pytest.raises(AgentContractError, match=category):
        asyncio.run(ai._agent_model_call('SECRET_SYSTEM', 'SECRET_PROMPT'))
    assert len(saved) == 1, 'rejected response was not persisted'
    details = saved[0]
    assert details['failure_category'] == category and details['finish_reason'] == finish
    assert details['output_chars'] == len(content)
    assert details['prompt_tokens'] == 123 and details['completion_tokens'] == 8192
    assert details['total_tokens'] == 8315 and details['max_tokens'] == 8192
    assert details['attempt'] == 1
    assert 'SECRET' not in json.dumps(details)


def test_logging_failure_cannot_change_truncation_or_add_retry(ai, monkeypatch):
    attempts = []
    def post(*args, **kwargs):
        attempts.append(1)
        return response(content='secret', finish='length')
    def broken_log(*args, **kwargs):
        raise RuntimeError('SECRET_LOG_FAILURE')
    monkeypatch.setattr(generator.requests, 'post', post)
    monkeypatch.setattr(generator.L, 'db_log', broken_log)
    with pytest.raises(AgentContractError, match='truncated'):
        asyncio.run(ai._agent_model_call('system', '{}'))
    assert len(attempts) == 1


def test_success_has_no_failure_diagnostic(ai, monkeypatch):
    saved = []
    monkeypatch.setattr(generator.requests, 'post', lambda *args, **kwargs: response())
    monkeypatch.setattr(generator.L, 'db_log', lambda *args, **kwargs: saved.append(args))
    assert json.loads(asyncio.run(ai._agent_model_call('system', '{}'))) == {'ok': True}
    assert saved == []


def test_glm_rejection_also_persists_metadata(ai, monkeypatch):
    ai.settings['text_pro_model'] = 'glm-4-plus'
    saved = []
    monkeypatch.setattr(generator.requests, 'post', lambda *args, **kwargs: response(content='secret', finish='length'))
    monkeypatch.setattr(generator.L, 'db_log', lambda *args, **kwargs: saved.append(args[-1]))
    with pytest.raises(AgentContractError, match='truncated'):
        asyncio.run(ai._agent_model_call('system', '{}'))
    assert len(saved) == 1 and saved[0]['finish_reason'] == 'length'
