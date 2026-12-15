"""Targeted review closure using the real controller and fixed public evidence."""
import asyncio
import json
from datetime import datetime, timezone

import pytest

from agent_fixtures import ScriptedModel, finish_review, review_action, short_complete_article, valid_dossier, valid_judgment
from ai_quality_judge import judge_article_quality
from review_protocol import ReviewUnavailable, review_action_schema


OLD = "https://example.com/old-notice"
NEW = "https://example.com/follow-up"
POLL = "https://example.com/poll-report"
POLL_TEXT = "The final poll accounts for 55% of the seasonal ranking."
OLD_TEXT = "The game was announced on September 9, 2026 with an early 2027 release window."
NEW_TEXT = "The publisher confirmed March 18, 2027 as the game's release date."
CLOCK = lambda: datetime(2026, 11, 13, 12, tzinfo=timezone.utc)


class Tools:
    def __init__(self, search_status="ok"):
        self.calls = []
        self.search_status = search_status

    def search_web(self, query):
        self.calls.append("search")
        rows = [{"url": NEW, "title": "Official follow-up", "snippet": "A new release announcement"}]
        return {"status": self.search_status, "result": rows if self.search_status == "ok" else []}

    def fetch_url(self, url):
        self.calls.append("read")
        return {"final_url": url, "text": NEW_TEXT, "truncated": True}

    def find_similar_articles(self, topic):
        return []

    def get_site_article(self, slug):
        raise AssertionError("No site peer in this fixture")


def _draft(claim):
    article = short_complete_article()
    article.update(title=claim, content="<p>The publisher explained the announcement.</p>", translations={})
    return article


def _dossier(url, text):
    return dict(valid_dossier(), research_actions=[{
        "action": "fetch_url", "arguments": {"url": url},
        "result": {"final_url": url, "text": text},
    }])


def _terminal(check_id, assessment, source_id="", excerpt="", *, ship=False, refs=None):
    judgment = valid_judgment()
    if not ship:
        judgment.update(verdict="REVIEW", recommended_action="REVISE",
                        required_changes=["Correct or qualify the claim identified in this review."])
    judgment["claim_checks"] = [{
        "check_id": check_id, "assessment": assessment, "source_id": source_id, "source_excerpt": excerpt,
    }]
    return finish_review(judgment, refs=refs)


def _run(model, article, dossier, tools, **kwargs):
    return asyncio.run(judge_article_quality(
        article, dossier, [], model.call, tools=tools, now=CLOCK, **kwargs,
    ))


def _policy(model, turn=0):
    return json.loads(model.prompts[turn]["user"])["trusted_control_feedback"]["claim_check_policy"]


def test_unexplained_terminal_uses_one_correction_before_accepting_actual_evidence():
    model = ScriptedModel([finish_review(), _terminal("statistic", "contradicted", "research-1", POLL_TEXT)])
    tools = Tools()
    article = _draft("Final poll supplies 55% of the annual ranking")
    result = _run(model, article, _dossier(POLL, POLL_TEXT), tools)
    assert result["verdict"] == "REVIEW"
    assert result["claim_checks"][0]["excerpt"] == article["title"]
    assert result["claim_checks"][0]["source_excerpt"] == POLL_TEXT
    assert result["verification_refs"] == [] and tools.calls == []
    assert model.calls == 2
    control = json.loads(model.prompts[1]["user"])["trusted_control_feedback"]
    assert control["action_format_feedback"]["failure_category"] == "incomplete_claim_check"


def test_adequate_provided_body_supports_zero_tool_ship():
    model = ScriptedModel([_terminal("statistic", "supported", "research-1", POLL_TEXT, ship=True)])
    tools = Tools()
    result = _run(model, _draft(POLL_TEXT), _dossier(POLL, POLL_TEXT), tools)
    assert result["verdict"] == "SHIP" and model.calls == 1 and not tools.calls
    assert result["claim_checks"][0]["source_id"] == "research-1"
    assert result["verification_refs"] == []


@pytest.mark.parametrize("claim", [
    "The summer poll makes up 55% of the annual anime ranking",
    "夏季投票占全年动画榜单权重的55%",
])
def test_real_excerpt_cannot_support_the_wrong_ranking_period(claim):
    body = "The Summer 2026 Anime of the Season weighted ranking combines the final seasonal poll (55%) with weekly results (45%)."
    quote = "final seasonal poll (55%)"
    model = ScriptedModel([
        _terminal("statistic", "supported", "research-1", quote, ship=True),
        _terminal("statistic", "contradicted", "research-1", body),
    ])
    result = _run(model, _draft(claim), _dossier(POLL, body), Tools())
    assert result["verdict"] == "REVIEW" and model.calls == 2
    assert "ranking period" in json.loads(model.prompts[1]["user"])[
        "trusted_control_feedback"]["action_format_feedback"]["instruction"]


def test_multi_period_ranking_excerpt_is_left_to_editorial_judgment():
    body = "The final poll accounts for 55% of both the seasonal and annual rankings."
    model = ScriptedModel([_terminal("statistic", "supported", "research-1", body, ship=True)])
    result = _run(model, _draft(POLL_TEXT), _dossier(POLL, body), Tools())
    assert result["verdict"] == "SHIP" and model.calls == 1


def test_elapsed_finale_cannot_be_supported_as_upcoming_by_the_old_schedule():
    draft = "The Dangers in My Heart finale will arrive on Sept. 15, 2026"
    body = "Akita Shoten scheduled the finale for September 15, 2026 on Champion Cross."
    model = ScriptedModel([
        _terminal("schedule", "supported", "research-1", body, ship=True),
        _terminal("schedule", "contradicted", "research-1", body),
    ])
    result = _run(model, _draft(draft), _dossier(OLD, body), Tools())
    assert result["verdict"] == "REVIEW" and model.calls == 2
    assert result["claim_checks"][0]["excerpt"] == draft
    assert _policy(model)["targets"][0]["elapsed_preview_date"] == "2026-09-15"
    assert _policy(model)["follow_up_required_if_unresolved"] is False
    control = json.loads(model.prompts[0]["user"])["trusted_control_feedback"]
    assert control["claim_check_policy"]["terminal_claim_checks_shape"] == [{
        "check_id": "schedule", "assessment": "unresolved", "source_id": "", "source_excerpt": "",
    }]
    assert "contradicted" in control["claim_check_policy"]["instruction"]


def test_past_announcement_date_is_not_a_future_release_date():
    model = ScriptedModel([finish_review()])
    result = _run(model, _draft("Announced on September 9, 2026, the game will release next year"),
                  _dossier(OLD, OLD_TEXT), Tools())
    assert result["verdict"] == "SHIP"
    assert "claim_check_policy" not in json.loads(model.prompts[0]["user"])["trusted_control_feedback"]


def test_original_window_cannot_be_used_as_a_contradiction_to_skip_follow_up():
    model = ScriptedModel([
        _terminal("schedule", "contradicted", "research-1", OLD_TEXT),
        review_action("search_web", {"query": "publisher official release schedule"}),
        review_action("fetch_url", {"url": NEW}),
        _terminal("schedule", "contradicted", "review-2", NEW_TEXT),
    ])
    tools = Tools()
    result = _run(model, _draft("The game release date has not yet been announced"),
                  _dossier(OLD, OLD_TEXT), tools, max_model_calls=4, max_tool_calls=2)
    assert tools.calls == ["search", "read"] and result["claim_checks"][0]["source_url"] == NEW


def test_exact_release_date_in_supplied_body_needs_no_search():
    model = ScriptedModel([_terminal("schedule", "contradicted", "research-1", NEW_TEXT)])
    tools = Tools()
    result = _run(model, _draft("The game release date has not yet been announced"),
                  _dossier(NEW, NEW_TEXT), tools)
    assert result["verdict"] == "REVIEW" and tools.calls == []


def test_current_unknown_schedule_requires_follow_up_before_unresolved_finish():
    unresolved = _terminal("schedule", "unresolved")
    revised = _terminal("schedule", "contradicted", "review-2", NEW_TEXT, refs=[
        {"observation_id": "review-2", "claim": "Official release date is March 18.", "scope": "partial"},
    ])
    model = ScriptedModel([
        unresolved, review_action("search_web", {"query": "publisher official release schedule"}),
        review_action("fetch_url", {"url": NEW}), revised,
    ])
    tools = Tools()
    result = _run(model, _draft("The game release date has not yet been announced"),
                  _dossier(OLD, OLD_TEXT), tools, max_model_calls=4, max_tool_calls=2)
    assert result["verdict"] == "REVIEW"
    assert result["claim_checks"][0]["source_excerpt"] == NEW_TEXT
    assert tools.calls == ["search", "read"]
    assert result["verification_refs"][0]["observation_id"] == "review-2"
    assert _policy(model)["follow_up_required_if_unresolved"] is True
    assert "Use search_web" in json.loads(model.prompts[0]["user"])[
        "trusted_control_feedback"]["step_budget_feedback"]
    assert _policy(model, 2)["follow_up_required_if_unresolved"] is True
    assert _policy(model, 3)["follow_up_required_if_unresolved"] is False


@pytest.mark.parametrize("status", ["empty", "timeout"])
def test_follow_up_failure_can_close_with_an_honest_revision(status):
    model = ScriptedModel([review_action("search_web", {"query": "official release date"}),
                           _terminal("schedule", "unresolved")])
    tools = Tools(status)
    result = _run(model, _draft("The game release date has not yet been announced"),
                  _dossier(OLD, OLD_TEXT), tools)
    assert result["verdict"] == "REVIEW" and tools.calls == ["search"]
    assert result["claim_checks"][0]["assessment"] == "unresolved"
    assert result["verification_refs"] == []


def test_unresolved_schedule_without_tool_budget_can_finish_as_review():
    model = ScriptedModel([_terminal("schedule", "unresolved")])
    tools = Tools()
    result = _run(model, _draft("Release date has not yet been announced"),
                  _dossier(OLD, OLD_TEXT), tools, max_tool_calls=0)
    assert result["verdict"] == "REVIEW" and tools.calls == []
    assert _policy(model)["follow_up_required_if_unresolved"] is False


@pytest.mark.parametrize("assessment,source_id,excerpt", [
    ("supported", "research-1", "Invented passage"),
    ("supported", "review-404", POLL_TEXT),
    ("contradicted", "research-1", POLL_TEXT),
    ("unresolved", "", ""),
])
def test_claim_closure_rejects_fabricated_evidence_or_unresolved_ship(assessment, source_id, excerpt):
    reply = _terminal("statistic", assessment, source_id, excerpt, ship=True)
    model = ScriptedModel([reply, reply])
    with pytest.raises(ReviewUnavailable, match="incomplete_claim_check") as error:
        _run(model, _draft(POLL_TEXT), _dossier(POLL, POLL_TEXT), Tools())
    assert error.value.review_diagnostic["budget_usage"]["model_calls"] == 2


def test_search_snippet_is_not_valid_claim_body_even_if_independent_reference_exists():
    model = ScriptedModel([
        review_action("search_web", {"query": "publisher"}),
        _terminal("schedule", "supported", "review-1", "A new release announcement", ship=True),
    ])
    tools = Tools()
    with pytest.raises(ReviewUnavailable, match="incomplete_claim_check"):
        _run(model, _draft("The game release date has not yet been announced"),
             _dossier(OLD, OLD_TEXT), tools, max_model_calls=2)


def test_failed_research_row_is_not_an_allowed_body_source():
    dossier = _dossier(POLL, POLL_TEXT)
    dossier["research_actions"][0]["status"] = "error"
    model = ScriptedModel([_terminal("statistic", "unresolved")])
    result = _run(model, _draft(POLL_TEXT), dossier, Tools())
    assert result["verdict"] == "REVIEW"
    assert _policy(model)["allowed_body_sources"] == []


def test_old_notice_cannot_be_reread_as_proof_that_no_new_date_exists():
    class ReadOldNotice(Tools):
        def fetch_url(self, url):
            self.calls.append("read")
            return {"final_url": url, "text": OLD_TEXT}

    reply = _terminal("schedule", "supported", "review-1", OLD_TEXT, ship=True)
    model = ScriptedModel([review_action("fetch_url", {"url": OLD}), reply, reply])
    with pytest.raises(ReviewUnavailable, match="incomplete_claim_check"):
        _run(model, _draft("The game release date has not yet been announced"),
             _dossier(OLD, OLD_TEXT), ReadOldNotice())


def test_rereading_original_notice_does_not_complete_follow_up_even_with_tracking_parameters():
    class ReadNotices(Tools):
        def fetch_url(self, url):
            self.calls.append("read")
            return {"final_url": url, "text": OLD_TEXT if url.startswith(OLD) else NEW_TEXT}

    model = ScriptedModel([
        review_action("fetch_url", {"url": OLD + "?utm_source=share"}),
        _terminal("schedule", "unresolved"),
        review_action("search_web", {"query": "publisher official release schedule"}),
        review_action("fetch_url", {"url": NEW}),
        _terminal("schedule", "contradicted", "review-3", NEW_TEXT),
    ])
    tools = ReadNotices()
    result = _run(model, _draft("The game release date has not yet been announced"),
                  _dossier(OLD, OLD_TEXT), tools, max_model_calls=5, max_tool_calls=3)
    assert _policy(model, 1)["follow_up_required_if_unresolved"] is True
    assert result["claim_checks"][0]["source_id"] == "review-3"
    assert tools.calls == ["read", "search", "read"]


def test_open_search_lead_still_needs_body_check_if_budget_allows():
    unresolved = _terminal("schedule", "unresolved")
    model = ScriptedModel([review_action("search_web", {"query": "publisher"}), unresolved,
                           review_action("fetch_url", {"url": NEW}),
                           _terminal("schedule", "contradicted", "review-2", NEW_TEXT)])
    tools = Tools()
    result = _run(model, _draft("The game release date has not yet been announced"),
                  _dossier(OLD, OLD_TEXT), tools, max_model_calls=4, max_tool_calls=2)
    assert result["claim_checks"][0]["source_id"] == "review-2"
    assert tools.calls == ["search", "read"] and model.calls == 4


def test_prior_notice_attribution_does_not_require_fresh_web_search():
    model = ScriptedModel([finish_review()])
    tools = Tools()
    result = _run(model, _draft("The September press release did not specify a release date"),
                  _dossier(OLD, OLD_TEXT), tools)
    assert result["verdict"] == "SHIP" and model.calls == 1 and tools.calls == []
    assert "claim_check_policy" not in json.loads(model.prompts[0]["user"])["trusted_control_feedback"]


def test_known_draft_anchor_ids_are_required_in_provider_schema():
    schema = review_action_schema([], claim_check_ids=("schedule", "statistic"))
    judgment = schema["properties"]["arguments"]["anyOf"][-1]["properties"]["judgment"]
    assert "claim_checks" in judgment["required"]
    checks = judgment["properties"]["claim_checks"]
    assert checks["minItems"] == checks["maxItems"] == 2
    assert checks["items"]["properties"]["check_id"]["enum"] == ["schedule", "statistic"]
