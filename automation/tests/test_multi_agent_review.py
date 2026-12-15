"""Offline contract and orchestration tests for parallel multi-agent review."""
import asyncio
import json
from datetime import datetime, timezone

import pytest

from agent_contracts import AgentContractError
from agent_fixtures import FakeResearchTools, ScriptedModel, review_action, short_complete_article, valid_dossier
from ai_quality_judge import (
    SPECIALIST_SPECS,
    apply_localized_revision,
    article_review_fingerprint,
    judge_article_quality_multi_agent,
    orchestrate_multi_agent_review,
    parse_specialist_action,
)
from harness_trace import trace_run
from review_protocol import ReviewUnavailable


CLOCK = lambda: datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
URL = "https://example.com/official"


def _specialist_report(specialist, verdict="SHIP", *, findings=None, refs=None, claim_checks=None, score=88):
    owned = SPECIALIST_SPECS[specialist]["dimensions"]
    rec = {"SHIP": "PUBLISH", "REVIEW": "REVISE", "BLOCK": "ABANDON"}[verdict]
    dims = {
        dim: {"score": score, "reason": f"{dim} checked by {specialist}.", "evidence": [f"{dim} verified"]}
        for dim in owned
    }
    report = {
        "verdict": verdict,
        "recommended_action": rec,
        "summary": f"{specialist} completed with {verdict}.",
        "findings": findings if findings is not None else [],
        "dimensions": dims,
        "verification_refs": refs if refs is not None else [],
    }
    if claim_checks is not None:
        report["claim_checks"] = claim_checks
    return {
        "action": "finish_specialist_review",
        "arguments": {"report": report},
        "reason": f"Completed {specialist} review.",
    }


def test_specialist_tool_isolation_rejects_cross_domain_tools():
    # fact_date cannot call site-archive tools
    with pytest.raises(AgentContractError, match="not permitted"):
        parse_specialist_action(review_action("get_site_article", {"slug": "old-post"}), "fact_date")
    # archive_diff cannot call external web tools
    with pytest.raises(AgentContractError, match="not permitted"):
        parse_specialist_action(review_action("fetch_url", {"url": URL}), "archive_diff")
    # multilingual_qa can only call load_skill, never web or archive tools
    with pytest.raises(AgentContractError, match="not permitted"):
        parse_specialist_action(review_action("search_web", {"query": "anime"}), "multilingual_qa")
    assert parse_specialist_action(review_action("load_skill", {"skill": "locale-consistency"}), "multilingual_qa")[
        "action"
    ] == "load_skill"


def test_parallel_specialists_merge_deterministically_and_enforce_independent_refs():
    article = short_complete_article()
    dossier = valid_dossier()
    dossier["sources"][0]["visited"] = True

    class Tools(FakeResearchTools):
        def fetch_url(self, url):
            return {"final_url": url, "title": "Official notice", "text": "Confirmed facts body."}

        def find_similar_articles(self, topic):
            return [{"slug": "prior-news", "title": "Prior news", "excerpt": "Earlier summary"}]

    models = {
        "fact_date": ScriptedModel([
            review_action("fetch_url", {"url": URL}),
            _specialist_report("fact_date", "SHIP", refs=[{
                "observation_id": "review-fact_date-1",
                "claim": "Primary body confirmed.",
                "scope": "full",
            }]),
        ]),
        "archive_diff": ScriptedModel([
            review_action("find_similar_articles", {"topic": "anime"}),
            # First tries to forge fact_date's observation ID -> rejected, then cites its own snippet!
            _specialist_report("archive_diff", "SHIP", refs=[{
                "observation_id": "review-fact_date-1",
                "claim": "Cross-agent forgery attempt.",
                "scope": "snippet",
            }]),
            _specialist_report("archive_diff", "SHIP", refs=[{
                "observation_id": "review-archive_diff-1",
                "claim": "Distinct from prior-news summary.",
                "scope": "snippet",
            }]),
        ]),
        "multilingual_qa": ScriptedModel([
            _specialist_report("multilingual_qa", "SHIP", findings=[{
                "dimension": "localization_media",
                "severity": "minor",
                "locator": {"locale": "ja", "field": "meta_description"},
                "issue": "Minor phrasing tightness.",
                "suggested_fix": "Optional polish.",
            }]),
        ]),
    }

    events = []
    with trace_run("multi-agent-test", sink=events.append):
        audit = asyncio.run(judge_article_quality_multi_agent(
            article, dossier, [], models, tools=Tools(), now=CLOCK,
        ))

    assert audit["verdict"] == "SHIP"
    assert audit["recommended_action"] == "PUBLISH"
    assert audit["review_mode"] == "multi_agent"
    assert audit["failed_dimensions"] == []
    assert len(audit["advisory_notes"]) == 1
    assert set(audit["dimensions"]) == {
        "evidence", "depth", "intent", "originality", "structure", "on_page", "localization_media",
    }
    assert [r["observation_id"] for r in audit["verification_refs"]] == [
        "review-fact_date-1", "review-archive_diff-1",
    ]
    assert models["archive_diff"].calls == 3  # 1 tool + 1 rejected forged ref + 1 valid finish
    stages = {e["stage"] for e in events if e["event_type"] == "stage_end"}
    assert {"review.coordinator", "review.fact_date", "review.archive_diff", "review.multilingual_qa"} <= stages


def test_single_specialist_timeout_isolates_siblings_and_fails_closed():
    article = short_complete_article()

    async def slow_model(system, user, *, timeout_seconds):
        await asyncio.sleep(5)

    models = {
        "fact_date": ScriptedModel([_specialist_report("fact_date", "SHIP")]).call,
        "archive_diff": slow_model,
        "multilingual_qa": ScriptedModel([_specialist_report("multilingual_qa", "SHIP")]).call,
    }
    with pytest.raises(ReviewUnavailable) as caught:
        asyncio.run(judge_article_quality_multi_agent(
            article, valid_dossier(), [], models, tools=FakeResearchTools(),
            total_timeout_seconds=0.08, now=CLOCK,
        ))
    diag = caught.value.review_diagnostic
    assert diag["failure_category"] == "specialist_incomplete:archive_diff"
    assert diag["specialist_reports"]["fact_date"]["status"] == "ok"
    assert diag["specialist_reports"]["multilingual_qa"]["status"] == "ok"
    assert diag["specialist_reports"]["archive_diff"]["status"] == "incomplete"


def test_localized_revision_reruns_only_failed_specialist_with_zero_calls_to_passed():
    article = short_complete_article()
    article["translations"]["ja"] = {
        "title": "2027年3月18日公開",
        "meta_description": "公式発表",
        "html_content": "<p>2027年3月18日に公開されます。</p>",
    }
    article["translations"]["ko"] = {
        "title": "2027년 3월 25일 공개",
        "meta_description": "공식 발표",
        "html_content": "<p>2027년 3월 25일에 공개됩니다.</p>",
    }

    fact_model = ScriptedModel([_specialist_report("fact_date", "SHIP")])
    archive_model = ScriptedModel([_specialist_report("archive_diff", "SHIP")])
    qa_model = ScriptedModel([
        # Round 0: flags Korean date mismatch blocker
        _specialist_report("multilingual_qa", "REVIEW", findings=[{
            "dimension": "localization_media",
            "severity": "blocker",
            "locator": {"locale": "ko", "field": "title", "excerpt": "2027년 3월 25일 공개"},
            "issue": "Korean locale date 3/25 disagrees with canonical 3/18.",
            "suggested_fix": "Align ko title and body date to 2027년 3월 18일.",
        }]),
        # Round 1 (targeted re-review): approves localized fix
        _specialist_report("multilingual_qa", "SHIP"),
    ])

    revision_prompts = []

    async def localized_reviser(brief_json):
        brief = json.loads(brief_json)
        revision_prompts.append(brief)
        return {
            "updates": {
                "translations": {
                    "ko": {
                        "title": "2027년 3월 18일 공개",
                        "html_content": "<p>2027년 3월 18일에 공개됩니다.</p>",
                    }
                }
            }
        }

    revised_article, audit = asyncio.run(orchestrate_multi_agent_review(
        article,
        valid_dossier(),
        [],
        {
            "fact_date": fact_model.call,
            "archive_diff": archive_model.call,
            "multilingual_qa": qa_model.call,
        },
        revision_call=localized_reviser,
        tools=FakeResearchTools(),
        now=CLOCK,
    ))

    # Critical assertion: unfailed specialists had ZERO calls in Round 1!
    assert fact_model.calls == 1
    assert archive_model.calls == 1
    assert qa_model.calls == 2
    assert len(revision_prompts) == 1
    assert revision_prompts[0]["failed_dimensions"] == ["multilingual_qa"]
    assert revised_article["translations"]["ko"]["title"] == "2027년 3월 18일 공개"
    assert revised_article["translations"]["ja"] == article["translations"]["ja"]
    assert audit["verdict"] == "SHIP"
    assert audit["revision_rounds"] == 1
    assert audit["re_review_dimensions"] == ["multilingual_qa"]
    assert audit["article_fingerprint"] == article_review_fingerprint(revised_article)


def test_localized_revision_rejects_out_of_scope_field_mutations():
    article = short_complete_article()
    with pytest.raises(AgentContractError, match="outside failed specialist scope"):
        apply_localized_revision(
            article,
            {"updates": {"title": "Unauthorized canonical title rewrite"}},
            failed_specialists=("multilingual_qa",),
        )
