"""Focused provider schema tests; no live API or bulk generation."""
import asyncio
import copy
import json
import os
from pathlib import Path
import sys

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'automation' / 'tests'))
sys.path.insert(0, str(ROOT / 'automation'))
if os.environ.get('ANIME_REPAIR_SNAPSHOT'):
    sys.path.insert(0, os.environ['ANIME_REPAIR_SNAPSHOT'])
import generator
import research_agent
from agent_contracts import AgentContractError
from agent_fixtures import valid_dossier
from test_publish_recovery import ai, response


def schema():
    assert callable(getattr(research_agent, 'research_action_schema', None)), 'research schema missing'
    value = research_agent.research_action_schema()
    Draft202012Validator.check_schema(value)
    return Draft202012Validator(value)


@pytest.mark.parametrize('action,key,value', [
    ('search_web', 'query', 'official anime release news'),
    ('fetch_url', 'url', 'https://example.com/official'),
    ('find_similar_articles', 'topic', 'Anime announcement'),
    ('get_site_article', 'slug', 'observed-anime-guide'),
    ('finish_research', 'dossier', valid_dossier()),
    ('abandon_candidate', 'dossier', dict(valid_dossier(), decision='ABANDON', sources=[], confirmed_facts=[])),
])
def test_schema_accepts_every_public_action(action, key, value):
    payload = {'action': action, 'arguments': {key: value}, 'reason': 'Check evidence.'}
    schema().validate(payload)
    assert research_agent.parse_research_action(payload)['action'] == action


def test_schema_rejects_bad_envelope_private_fields_and_fact_shape():
    good = {'action': 'finish_research', 'arguments': {'dossier': valid_dossier()}, 'reason': 'Enough evidence.'}
    bad = [dict(action='finish_research', dossier=valid_dossier()), dict(good, private_thought='hidden')]
    nested = copy.deepcopy(good)
    nested['arguments']['dossier']['private_thought'] = 'hidden'
    bad.append(nested)
    nested = copy.deepcopy(good)
    nested['arguments']['dossier']['confirmed_facts'][0]['source_urls'] = 'not an array'
    bad.append(nested)
    validator = schema()
    assert all(not validator.is_valid(item) for item in bad)


def test_research_requests_full_strict_schema_while_judge_stays_json_object(ai, monkeypatch):
    assert hasattr(ai, '_research_model_call'), 'dedicated research callback missing'
    calls = []
    def post(*args, **kwargs):
        calls.append(kwargs['json'])
        return response()
    monkeypatch.setattr(generator.requests, 'post', post)
    asyncio.run(ai._research_model_call('Return action JSON', '{}'))
    asyncio.run(ai._agent_model_call('Return judgment JSON', '{}'))
    fmt = calls[0]['response_format']
    assert fmt['type'] == 'json_schema'
    assert fmt['json_schema']['strict'] is True
    assert fmt['json_schema']['schema'] == research_agent.research_action_schema()
    assert calls[0]['enable_thinking'] is False
    assert calls[1]['response_format'] == {'type': 'json_object'}


def test_provider_schema_rejection_fails_once_without_json_object_fallback(ai, monkeypatch):
    assert hasattr(ai, '_research_model_call'), 'dedicated research callback missing'
    calls = []
    def post(*args, **kwargs):
        calls.append(kwargs['json'])
        return response(status=400)
    monkeypatch.setattr(generator.requests, 'post', post)
    with pytest.raises(AgentContractError, match='HTTP 400'):
        asyncio.run(ai._research_model_call('Return action JSON', '{}'))
    assert len(calls) == 1 and calls[0]['response_format']['type'] == 'json_schema'


def test_api_shaped_dossier_still_requires_observed_source():
    payload = {'action': 'finish_research', 'arguments': {'dossier': valid_dossier()}, 'reason': 'Evidence.'}
    schema().validate(payload)
    with pytest.raises(AgentContractError, match='observed'):
        research_agent._finish(research_agent.parse_research_action(payload), set(), set(), set())
