"""Offline execution tests for the bounded autonomous reviewer."""
import asyncio
import copy
import json
import threading

import pytest

from agent_fixtures import (
    ScriptedModel, finish_review, review_action, short_complete_article, valid_dossier,
)
from ai_quality_judge import article_review_fingerprint, judge_article_quality
from agent_contracts import AgentContractError
from review_protocol import ReviewUnavailable, make_observation


class Tools:
    def search_web(self, query):
        return [{"url": "https://example.com/official", "title": query, "snippet": "October 7"}]

    def fetch_url(self, url):
        return {"final_url": url, "title": "Official", "text": "Premiere is October 7."}

    def find_similar_articles(self, topic):
        return [{"slug": "existing", "title": topic, "excerpt": "Existing guide"}]

    def get_site_article(self, slug):
        return {"slug": slug, "title": "Existing", "content": "Existing public body"}


def test_shared_history_review_keeps_full_new_draft_but_only_relevant_peer_summaries():
    from article_history import HistorySession
    from history_fixtures import RecordingConnection, summary_row
    from review_tools import ReviewTools
    session = HistorySession(lambda: RecordingConnection([summary_row()]))
    session.search({"title": "Frieren season 2"})
    article = short_complete_article()
    article["content"] = "COMPLETE NEW ARTICLE " * 4000
    dossier = valid_dossier()
    dossier["research_actions"] = [{"action": "get_site_article", "result": {
        "slug": "frieren-season-2", "content": "OLD BODY MUST NOT LEAK"}}]
    model = ScriptedModel([finish_review()])
    result = asyncio.run(judge_article_quality(article, dossier,
        [{"slug": "unrelated", "content": "UNRELATED SECRET"}], model.call,
        tools=ReviewTools(history_session=session), history_session=session))
    data = json.loads(model.prompts[0]["user"])
    assert data["article"]["content"] == article["content"]
    assert [row["slug"] for row in data["peer_articles"]] == ["frieren-season-2"]
    assert "OLD BODY MUST NOT LEAK" not in model.prompts[0]["user"]
    assert "UNRELATED SECRET" not in model.prompts[0]["user"]
    assert result["review_actions"] == [] and result["verification_refs"] == []


def test_review_history_metadata_does_not_replay_unbounded_duplicate_summaries():
    from agent_prompts import build_quality_judge_prompt
    state = {'status': 'ok', 'search_count': 1, 'terms': ['Frieren'],
             'articles': [{'slug': 'z' * 13000, 'content': 'NEVER REPLAY'}]}
    data = json.loads(build_quality_judge_prompt(short_complete_article(), valid_dossier(),
        state['articles'], history_context=state))
    assert data['peer_articles'] == []
    assert data['site_history'] == {'status': 'ok', 'search_count': 1, 'terms': ['Frieren']}
    assert 'NEVER REPLAY' not in json.dumps(data)


def test_partial_history_body_cannot_be_cited_as_full_review_verification():
    class Partial(Tools):
        def get_site_article(self, slug):
            return {"slug": slug, "content": "Clipped peer body", "truncated": True}
    model = ScriptedModel([review_action("get_site_article", {"slug": "existing"}),
        finish_review(refs=[{"observation_id": "review-1", "claim": "Body read", "scope": "full"}]),
        finish_review(refs=[{"observation_id": "review-1", "claim": "Partial body read", "scope": "partial"}])])
    result = run(model, Partial())
    assert result["review_actions"][0]["scope"] == "partial"
    assert result["verification_refs"][0]["scope"] == "partial"


def test_real_tool_round_trip_is_observed_before_finish():
    model = ScriptedModel([
        review_action("fetch_url", {"url": "https://example.com/official"}),
        finish_review(refs=[{"observation_id": "review-1", "claim": "Premiere is October 7.", "scope": "full"}]),
    ])
    result = asyncio.run(judge_article_quality(
        short_complete_article(), valid_dossier(), [], model.call, tools=Tools()))
    assert result["verdict"] == "SHIP"
    assert result["review_actions"][0]["id"] == "review-1"
    assert json.loads(model.prompts[1]["user"])["review_observations"][0]["result"]["text"] == "Premiere is October 7."
    assert result["budget_usage"]["tool_calls"] == 1


def run(model, tools=None, **kwargs):
    return asyncio.run(judge_article_quality(
        short_complete_article(), valid_dossier(), [], model.call,
        tools=Tools() if tools is None else tools, **kwargs))


def test_zero_tools_direct_finish_and_effective_budget_caps():
    result = run(ScriptedModel([finish_review()]), max_tool_calls=0,
                 max_model_calls=999, total_timeout_seconds=999)
    assert result["review_actions"] == result["verification_refs"] == []
    assert result["budget_usage"]["tool_calls"] == 0
    assert result["budget_usage"]["max_tool_calls"] == 0
    assert result["budget_usage"]["max_model_calls"] == 8
    assert result["budget_usage"]["total_timeout_seconds"] == 180


def test_huge_integer_timeout_is_capped_without_float_conversion():
    result = run(ScriptedModel([finish_review()]), total_timeout_seconds=10**1000)
    assert result["verdict"] == "SHIP"
    assert result["budget_usage"]["total_timeout_seconds"] == 180
    assert result["budget_usage"]["model_calls"] == 1


@pytest.mark.parametrize("argument,value", [
    ("max_tool_calls", True), ("max_tool_calls", -1), ("max_tool_calls", 1.5),
    ("max_model_calls", 0), ("max_model_calls", False), ("max_model_calls", "8"),
    ("total_timeout_seconds", float("nan")), ("total_timeout_seconds", -1),
    ("total_timeout_seconds", float("inf")),
    ("total_timeout_seconds", True), ("total_timeout_seconds", "180"),
])
def test_invalid_budgets_are_rejected_before_model(argument, value):
    model = ScriptedModel([finish_review()])
    with pytest.raises(AgentContractError):
        run(model, **{argument: value})
    assert model.calls == 0


def test_all_four_actions_run_in_model_chosen_order():
    actions = [review_action(name, {argument: value}) for name, argument, value in [
        ("get_site_article", "slug", "existing"),
        ("search_web", "query", "official premiere"),
        ("find_similar_articles", "topic", "release guide"),
        ("fetch_url", "url", "https://example.com/official"),
    ]]
    result = run(ScriptedModel(actions + [finish_review()]))
    observations = result["review_actions"]
    assert [row["action"] for row in observations] == [row["action"] for row in actions]
    assert [row["scope"] for row in observations] == ["full", "snippet", "snippet", "full"]
    assert observations[0]["result"]["content"] == "Existing public body"
    assert observations[2]["result"][0]["slug"] == "existing"


def test_failed_tool_is_counted_and_model_can_choose_another_source():
    class FailsOnce(Tools):
        def fetch_url(self, url):
            if url.endswith("bad"):
                raise RuntimeError("SECRET_DSN")
            return super().fetch_url(url)

    result = run(ScriptedModel([
        review_action("fetch_url", {"url": "https://example.com/bad"}),
        review_action("fetch_url", {"url": "https://example.com/official"}),
        finish_review(),
    ]), FailsOnce())
    assert [row["status"] for row in result["review_actions"]] == ["error", "ok"]
    assert result["budget_usage"]["tool_calls"] == 2
    assert "SECRET_DSN" not in json.dumps(result)


def test_six_tools_and_one_correction_exhaust_eight_model_budget():
    action = review_action("fetch_url", {"url": "https://example.com/official"})
    model = ScriptedModel(["DO_NOT_REPLAY"] + [action] * 6 + [finish_review()])
    result = run(model, max_tool_calls=999)
    assert result["budget_usage"]["tool_calls"] == 6
    assert result["budget_usage"]["model_calls"] == 8
    assert result["budget_usage"]["max_tool_calls"] == 6
    assert json.loads(model.prompts[-1]["user"])["trusted_control_feedback"]["finish_required"]
    assert all("DO_NOT_REPLAY" not in row["user"] for row in model.prompts)


@pytest.mark.parametrize("options", [{"max_model_calls": 1}, {"max_tool_calls": 0}])
def test_finish_only_round_never_executes_tool(options):
    result = None
    with pytest.raises(ReviewUnavailable) as caught:
        result = run(ScriptedModel([review_action("fetch_url", {"url": "https://example.com/official"})]), **options)
    assert result is None
    assert caught.value.review_diagnostic["budget_usage"]["tool_calls"] == 0
    assert caught.value.review_diagnostic["review_actions"] == []


@pytest.mark.parametrize("failure", [RuntimeError("SECRET_PROVIDER_KEY"), asyncio.TimeoutError()])
def test_model_failure_preserves_prior_observation_without_fake_judgment(failure):
    class Model(ScriptedModel):
        async def call(self, system, user, *, timeout_seconds):
            assert 0 < timeout_seconds <= 180
            if self.calls:
                self.calls += 1
                raise failure
            return await super().call(system, user, timeout_seconds=timeout_seconds)

    with pytest.raises(ReviewUnavailable) as caught:
        run(Model([review_action("fetch_url", {"url": "https://example.com/official"})]))
    diagnostic = caught.value.review_diagnostic
    assert diagnostic["review_actions"][0]["status"] == "ok"
    assert diagnostic["budget_usage"]["model_calls"] == 2
    assert diagnostic["verification_refs"] == []
    assert not {"score", "verdict", "evaluated_at"} & diagnostic.keys()
    assert "SECRET_PROVIDER_KEY" not in str(caught.value) + json.dumps(diagnostic)


def test_model_timeout_is_enforced_by_controller():
    class NeverReturns:
        async def call(self, system, user, *, timeout_seconds):
            await asyncio.Event().wait()

    with pytest.raises(ReviewUnavailable) as caught:
        run(NeverReturns(), total_timeout_seconds=0.02)
    assert caught.value.review_diagnostic["failure_category"] == "timeout"


def test_pending_tool_becomes_timeout_and_late_result_cannot_mutate_trace():
    release = threading.Event()
    class Slow(Tools):
        def fetch_url(self, url):
            release.wait(0.1)  # bounded worker: asyncio.run cannot hang at shutdown
            return super().fetch_url(url)

    async def exercise():
        with pytest.raises(ReviewUnavailable) as caught:
            await judge_article_quality(short_complete_article(), valid_dossier(), [],
                ScriptedModel([review_action("fetch_url", {"url": "https://example.com/official"})]).call,
                tools=Slow(), total_timeout_seconds=0.02)
        diagnostic = caught.value.review_diagnostic
        before = copy.deepcopy(diagnostic)
        release.set()
        await asyncio.sleep(0.03)
        assert diagnostic == before
        return diagnostic

    diagnostic = asyncio.run(exercise())
    assert diagnostic["review_actions"][0]["status"] == "timeout"
    assert diagnostic["review_actions"][0]["result"] is None
    assert diagnostic["budget_usage"]["tool_calls"] == 1


def test_large_observations_are_bounded_and_finish_is_possible_when_full():
    class Large(Tools):
        def fetch_url(self, url):
            return {"final_url": url, "text": "A" * 100000}

    class BudgetAware(ScriptedModel):
        async def call(self, system, user, *, timeout_seconds):
            if json.loads(user)["trusted_control_feedback"]["finish_required"]:
                self.responses.insert(0, finish_review())
            return await super().call(system, user, timeout_seconds=timeout_seconds)

    action = review_action("fetch_url", {"url": "https://example.com/official"})
    model = BudgetAware([action] * 6)
    result = run(model, Large())
    observations = result["review_actions"]
    assert 1 <= len(observations) <= 4
    assert len(json.dumps(observations, ensure_ascii=False)) <= 48000
    assert all(len(json.dumps(row, ensure_ascii=False)) <= 16000 for row in observations)
    assert all(row["truncated"] for row in observations)
    assert json.loads(model.prompts[-1]["user"])["trusted_control_feedback"]["finish_required"]


def test_article_dossier_peers_and_technical_gate_freeze_before_first_await():
    article, dossier = short_complete_article(), valid_dossier()
    article["content"] = "FULL_ARTICLE" * 10000
    peers = [{"title": "Original peer"}]
    technical = {"eligible": True, "blockers": []}
    before = copy.deepcopy(article)
    class Mutates(ScriptedModel):
        async def call(self, system, user, *, timeout_seconds):
            if self.calls == 0:
                article["content"] = "MUTATED"
                dossier["topic"] = "MUTATED"
                peers[0]["title"] = "MUTATED"
                technical.update(eligible=False, blockers=["MUTATED"])
            await asyncio.sleep(0)
            return await super().call(system, user, timeout_seconds=timeout_seconds)

    model = Mutates([review_action("fetch_url", {"url": "https://example.com/official"}), finish_review()])
    result = asyncio.run(judge_article_quality(article, dossier, peers, model.call,
        tools=Tools(), technical_eligibility=technical))
    for row in model.prompts:
        prompt = json.loads(row["user"])
        assert prompt["article"]["content"] == before["content"]
        assert prompt["technical_eligibility"] == {"eligible": True, "blockers": []}
        assert "MUTATED" not in row["user"]
    assert result["article_fingerprint"] == article_review_fingerprint(before)


def test_repeated_forged_verification_ref_is_rejected_after_one_correction():
    forged=finish_review(refs=[{
        "observation_id": "fake", "claim": "Pretend visit", "scope": "full"}])
    model = ScriptedModel([forged,forged,finish_review()])
    with pytest.raises(ReviewUnavailable) as caught:
        run(model)
    assert model.calls == 2
    assert caught.value.review_diagnostic["failure_category"] == "invalid_verification_refs"


def test_format_correction_is_global_not_restarted_after_tools():
    model = ScriptedModel(["bad", review_action("fetch_url", {"url": "https://example.com/official"}), "bad again", finish_review()])
    with pytest.raises(ReviewUnavailable) as caught:
        run(model)
    assert model.calls == 3
    assert len(caught.value.review_diagnostic["review_actions"]) == 1


def test_format_correction_can_be_disabled():
    model = ScriptedModel(["bad", finish_review()])
    with pytest.raises(ReviewUnavailable):
        run(model, max_attempts=1)
    assert model.calls == 1


def test_source_timeout_does_not_exhaust_controller_deadline():
    class SourceTimeout(Tools):
        def fetch_url(self, url):
            raise TimeoutError("SECRET_SOURCE_DETAIL")

    result = run(ScriptedModel([
        review_action("fetch_url", {"url": "https://example.com/official"}), finish_review(),
    ]), SourceTimeout())
    assert result["review_actions"][0]["status"] == "timeout"
    assert result["budget_usage"]["tool_calls"] == 1


def test_tiny_remaining_observation_budget_forces_finish_before_tool_request():
    class Model(ScriptedModel):
        saw_tiny_budget = False

        async def call(self, system, user, *, timeout_seconds):
            budget = json.loads(user)["remaining_budget"]
            if 0 < budget["observation_chars_left"] < 200:
                self.saw_tiny_budget = True
                assert json.loads(user)["trusted_control_feedback"]["finish_required"]
                self.responses.insert(0, finish_review())
            return await super().call(system, user, timeout_seconds=timeout_seconds)

    class AlmostFull(Tools):
        def fetch_url(self, url):
            raw = {"final_url": url, "text": "A"}
            size = len(json.dumps(make_observation(action, raw, "review-1", 16000), ensure_ascii=False))
            return {"final_url": url, "text": "A" * (15950 - size + 1)}

    action = review_action("fetch_url", {"url": "https://example.com/official"})
    model = Model([action] * 3 + [finish_review()])
    result = run(model, AlmostFull())
    assert len(result["review_actions"]) == 3
    assert model.saw_tiny_budget


@pytest.mark.parametrize("recover", [True, False])
def test_deep_raw_json_gets_bounded_format_correction_with_prior_trace(recover):
    deep = '{"nested":' * 1100 + '0' + '}' * 1100
    model = ScriptedModel([
        review_action("fetch_url", {"url": "https://example.com/official"}),
        deep, finish_review() if recover else deep,
    ])
    if recover:
        diagnostic = run(model)
    else:
        with pytest.raises(ReviewUnavailable) as caught:
            run(model)
        diagnostic = caught.value.review_diagnostic
        assert diagnostic["failure_category"] == "invalid_action_contract"
    assert model.calls == 3
    assert diagnostic["review_actions"][0]["status"] == "ok"
    assert diagnostic["budget_usage"]["tool_calls"] == 1
    assert json.loads(model.prompts[-1]["user"])["trusted_control_feedback"]["action_format_feedback"]
    assert all(deep not in row["user"] for row in model.prompts)
