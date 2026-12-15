"""Trusted server time is separate from candidate/web content in every role."""
import asyncio
import json
from datetime import date, datetime, timezone

from agent_fixtures import FakeResearchTools, ScriptedModel, candidate, valid_dossier, valid_judgment, finish_review
from research_agent import run_research_agent
from ai_quality_judge import article_review_fingerprint, judge_article_quality
from agent_prompts import RESEARCH_PROMPT_VERSION
from test_generator_routing import agent_generator

FROZEN = datetime(2026, 10, 1, 2, 3, 4, tzinfo=timezone.utc)


def test_research_retains_real_old_candidate_date_and_category_without_trusting_as_of():
    model = ScriptedModel([
        {"action": "fetch_url", "arguments": {"url": "https://example.com/official"}, "reason": "Verify"},
        {"action": "finish_research", "arguments": {"dossier": valid_dossier()}, "reason": "Enough evidence"},
    ])
    item = dict(candidate(), date=date(2023, 4, 5), category="新番速报", as_of="2099-01-01")
    result = asyncio.run(run_research_agent(item, model.call, FakeResearchTools(), now=lambda: FROZEN))
    data = json.loads(model.prompts[0]["user"])
    assert data["candidate"]["date"] == "2023-04-05"
    assert data["candidate"]["category"] == "新番速报"
    assert "as_of" not in data["candidate"]
    assert data["trusted_server_context"]["as_of"] == FROZEN.isoformat()
    assert result["decision"] == "WRITE_NEW"  # no local expiration filter
    assert result["prompt_version"] == RESEARCH_PROMPT_VERSION
    assert data['observations'][0]['action'] == 'find_similar_articles'


def test_writer_and_judge_receive_server_context_without_changing_public_fingerprint(agent_generator):
    ai = agent_generator
    ai._clock = lambda: FROZEN
    item = dict(candidate(), date="2023-04-05T14:00:00+08:00", category="新番速报",
                as_of="2099-01-01", cover_image="/uploads/raw.png")
    article = asyncio.run(ai.generate_article(item, research_dossier=valid_dossier()))
    writer, judge = [json.loads(row["user"]) for row in ai.scripted.prompts]
    for prompt in (writer, judge):
        assert prompt["trusted_server_context"]["as_of"] == FROZEN.isoformat()
    assert writer["seed_clue"]["date"] == item["date"]
    assert writer["seed_clue"]["category"] == "新番速报"
    assert "as_of" not in judge["article"]
    assert article["date"] == "2026-10-01"
    fingerprint = article_review_fingerprint(article)
    article["as_of"] = "2099-01-01"
    assert article_review_fingerprint(article) == fingerprint
    later = ScriptedModel([finish_review()])
    review = asyncio.run(judge_article_quality(article, valid_dossier(), [], later.call,
                        now=lambda: datetime(2027, 1, 1, tzinfo=timezone.utc)))
    assert review["article_fingerprint"] == fingerprint
