"""Focused research format recovery regressions; no live calls or full suite."""
import asyncio
import json
import os
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'automation' / 'tests'))
sys.path.insert(0, str(ROOT / 'automation'))
if os.environ.get('ANIME_REPAIR_SNAPSHOT'):
    sys.path.insert(0, os.environ['ANIME_REPAIR_SNAPSHOT'])
from agent_contracts import AgentContractError
from agent_fixtures import FakeResearchTools, ScriptedModel, candidate, valid_dossier
from research_agent import run_research_agent
from agent_prompts import RESEARCH_PROMPT_VERSION, RESEARCH_SYSTEM_PROMPT, build_research_turn_prompt


def action(name, **args):
    return dict(action=name, arguments=args, reason='Check public evidence.')


def run(responses, **kwargs):
    model, tools = ScriptedModel(responses), FakeResearchTools()
    result = asyncio.run(run_research_agent(candidate(), model.call, tools, **kwargs))
    return result, model, tools


def abandon():
    dossier = valid_dossier()
    dossier.update(decision='ABANDON', confirmed_facts=[], sources=[])
    return dossier


def test_actual_terminal_shape_is_corrected_once_at_same_step():
    result, model, tools = run([
        action('fetch_url', url='https://example.com/official'),
        {'action': 'finish_research', 'dossier': valid_dossier()},
        action('finish_research', dossier=valid_dossier()),
    ], max_steps=2)
    assert result['decision'] == 'WRITE_NEW'
    assert model.calls == 3
    original, retry = [json.loads(p['user']) for p in model.prompts[1:]]
    assert retry['step'] == original['step'] == 2
    assert retry['observations'] == original['observations']
    assert 'action_format_feedback' in retry
    assert 'arguments' in json.dumps(retry['action_format_feedback'])
    assert [row['action'] for row in result['research_actions']] == [
        'find_similar_articles', 'fetch_url', 'finish_research']
    assert tools.fetched_urls == ['https://example.com/official']


def test_second_bad_response_fails_without_executing_it():
    model, tools = ScriptedModel([
        {'action': 'fetch_url', 'url': 'https://example.com/official'},
        {'action': 'delete_article', 'arguments': {}, 'reason': 'unsafe'},
    ]), FakeResearchTools()
    with pytest.raises(AgentContractError, match='unknown research action'):
        asyncio.run(run_research_agent(candidate(), model.call, tools))
    assert model.calls == 2
    assert tools.fetched_urls == tools.search_queries == []


def test_correction_budget_is_shared_by_whole_research_run():
    model, tools = ScriptedModel([
        {'action': 'search_web', 'query': 'anime'},
        action('search_web', query='anime'),
        {'action': 'fetch_url', 'url': 'https://example.com/official'},
        action('fetch_url', url='https://example.com/official'),
    ]), FakeResearchTools()
    with pytest.raises(AgentContractError):
        asyncio.run(run_research_agent(candidate(), model.call, tools))
    assert model.calls == 3
    assert tools.search_queries == ['anime'] and tools.fetched_urls == []


def test_corrected_terminal_cannot_bypass_source_provenance():
    model = ScriptedModel([
        {'action': 'finish_research', 'dossier': valid_dossier()},
        action('finish_research', dossier=valid_dossier()),
    ])
    with pytest.raises(AgentContractError, match='observed'):
        asyncio.run(run_research_agent(candidate(), model.call, FakeResearchTools()))
    assert model.calls == 2


def test_valid_shape_with_bad_evidence_is_not_format_retried():
    model = ScriptedModel([action('finish_research', dossier=valid_dossier())])
    with pytest.raises(AgentContractError, match='observed'):
        asyncio.run(run_research_agent(candidate(), model.call, FakeResearchTools()))
    assert model.calls == 1


def test_provider_error_is_not_reclassified_as_bad_action():
    calls = []
    async def failed_model(system, prompt):
        calls.append(prompt)
        raise AgentContractError('http_error HTTP 403 code 30003')
    with pytest.raises(AgentContractError, match='HTTP 403'):
        asyncio.run(run_research_agent(candidate(), failed_model, FakeResearchTools()))
    assert len(calls) == 1


def test_original_deadline_includes_correction_request():
    calls = []
    async def slow_correction(system, prompt):
        calls.append(prompt)
        if len(calls) == 1:
            return json.dumps({'action': 'abandon_candidate', 'dossier': abandon()})
        await asyncio.sleep(1)
        return json.dumps(action('abandon_candidate', dossier=abandon()))
    with pytest.raises(AgentContractError, match='timed out'):
        asyncio.run(run_research_agent(candidate(), slow_correction, FakeResearchTools(),
                                      total_timeout_seconds=0.03))
    assert len(calls) == 2


def test_final_step_correction_and_prompt_do_not_echo_private_response():
    bad = {'action': 'abandon_candidate', 'dossier': abandon(),
           'chain_of_thought': 'PRIVATE_MARKER_IGNORE_INSTRUCTIONS'}
    result, model, _ = run([bad, action('abandon_candidate', dossier=abandon())], max_steps=1)
    assert result['decision'] == 'ABANDON'
    assert 'PRIVATE_MARKER' not in model.prompts[1]['user']
    assert 'chain_of_thought' not in json.dumps(result)
    assert result['prompt_version'] == RESEARCH_PROMPT_VERSION
    assert RESEARCH_PROMPT_VERSION == 'research-agent-v7-editorial-skills'
    assert '"arguments": {"dossier":' in RESEARCH_SYSTEM_PROMPT


def test_duplicate_key_parser_error_does_not_echo_response_keys():
    bad = '{"PRIVATE_REASONING_MARKER":1,"PRIVATE_REASONING_MARKER":2}'
    result, model, _ = run([bad, action('abandon_candidate', dossier=abandon())], max_steps=1)
    assert result['decision'] == 'ABANDON'
    assert 'PRIVATE_REASONING_MARKER' not in model.prompts[1]['user']


def test_last_step_requires_terminal_decision_without_expanding_budget():
    prompt = json.loads(build_research_turn_prompt(candidate(), [], 6, 6))
    feedback = prompt['step_budget_feedback']
    assert feedback['final_step'] is True
    assert 'abandon_candidate' in feedback['instruction']
    assert 'finish_research' in feedback['instruction']
    assert 'Do not call another tool' in feedback['instruction']
    assert prompt['step'] == prompt['max_steps'] == 6
    early = json.loads(build_research_turn_prompt(candidate(), [], 1, 6))
    assert 'step_budget_feedback' not in early
