"""Offline behavior tests for the shared runner, before domain adaptation."""
import asyncio
import importlib
import importlib.util

import pytest


def harness():
    assert importlib.util.find_spec('agent_harness'), 'shared Harness is not implemented'
    return importlib.import_module('agent_harness')


def test_runner_controls_multiple_steps_and_terminal_result():
    api = harness()
    async def exercise():
        runner = api.AgentHarness(stage='research', seconds=1)
        seen = []
        async def step():
            seen.append(len(seen))
            return api.Done('complete') if len(seen) == 3 else api.Continue
        result = await runner.run(step, has_next=lambda: len(seen) < 4,
                                  exhausted=lambda: ValueError('out of steps'))
        assert seen == [0, 1, 2] and result == 'complete'
    asyncio.run(exercise())


def test_exhaustion_never_fabricates_a_terminal_answer():
    api = harness()
    async def exercise():
        runner = api.AgentHarness(stage='review', seconds=1)
        async def step():
            return api.Continue
        with pytest.raises(ValueError, match='out of steps'):
            await runner.run(step, has_next=lambda: False,
                             exhausted=lambda: ValueError('out of steps'))
    asyncio.run(exercise())


@pytest.mark.parametrize('action', [
    {'action': 'shell', 'arguments': {'query': 'secret'}},
    {'action': 'search_web', 'arguments': {'query': 'x', 'url': 'extra'}},
    {'action': 'search_web', 'arguments': {'query': ''}},
])
def test_tool_whitelist_and_argument_validation_precede_execution(action):
    api = harness()
    calls = []
    async def exercise():
        runner = api.AgentHarness(stage='research', seconds=1, tools={
            'search_web': api.ToolSpec(calls.append, 'query', timeout_seconds=1)})
        with pytest.raises(ValueError):
            await runner.call_tool(action)
        assert calls == []
    asyncio.run(exercise())


def test_tool_count_is_deducted_once_and_nested_budget_does_not_reset():
    api = harness()
    from editorial_runtime import budget_scope, BudgetExceeded
    calls = []
    async def exercise():
        runner = api.AgentHarness(stage='research', seconds=1, tools={
            'search_web': api.ToolSpec(lambda q: calls.append(q) or [], 'query', 1)})
        with budget_scope(model_calls=1, tool_calls=1, seconds=1) as budget:
            assert await runner.call_tool({'action':'search_web','arguments':{'query':'test'}}) == []
            assert budget['tool'] == 1
            with budget_scope(model_calls=99, tool_calls=99, seconds=99):
                with pytest.raises(BudgetExceeded):
                    await runner.call_tool({'action':'search_web','arguments':{'query':'again'}})
        assert calls == ['test']
    asyncio.run(exercise())


def test_model_wrapper_does_not_double_charge_provider_request():
    api = harness()
    from editorial_runtime import budget_scope, consume
    async def exercise():
        runner = api.AgentHarness(stage='review', seconds=1)
        async def provider():
            consume('model')
            return 'model answer'
        with budget_scope(model_calls=1, tool_calls=0, seconds=1) as budget:
            assert await runner.call_model(provider) == 'model answer'
            assert budget['model'] == 1
    asyncio.run(exercise())


def test_deadline_and_cancellation_propagate_without_new_turns():
    api = harness()
    async def exercise():
        runner = api.AgentHarness(stage='review', seconds=0.01)
        async def never_returns():
            await asyncio.Event().wait()
        with pytest.raises(asyncio.TimeoutError):
            await runner.call_model(never_returns)
        runner = api.AgentHarness(stage='review', seconds=1)
        task = asyncio.create_task(runner.call_model(never_returns))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(exercise())


def test_both_domain_agents_use_the_same_actual_loop(monkeypatch):
    api = harness()
    from research_agent import run_research_agent
    from ai_quality_judge import judge_article_quality
    from agent_fixtures import candidate, valid_dossier, FakeResearchTools, ScriptedModel
    from agent_fixtures import short_complete_article, finish_review
    used = []
    original = api.AgentHarness.run
    async def observed(self, *args, **kwargs):
        used.append(self.stage)
        return await original(self, *args, **kwargs)
    monkeypatch.setattr(api.AgentHarness, 'run', observed)
    async def exercise():
        model = ScriptedModel([
            {'action':'fetch_url','arguments':{'url':'https://example.com/official'},'reason':'Read body'},
            {'action':'finish_research','arguments':{'dossier':valid_dossier()},'reason':'Enough evidence'}])
        await run_research_agent(candidate(), model.call, FakeResearchTools())
        await judge_article_quality(short_complete_article(), valid_dossier(), [],
                                    ScriptedModel([finish_review()]).call)
    asyncio.run(exercise())
    assert used == ['research', 'review']
