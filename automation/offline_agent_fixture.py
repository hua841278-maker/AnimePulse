"""Deterministic, no-network Agentic SEO acceptance fixture.

The command exercises the real research loop, writer JSON decoding, independent
judge/fingerprint and objective media gate.  It never opens the production DB,
calls a provider, sends an index request, or claims Google publication.
"""
import argparse
import asyncio
import copy
import json
import sys
import tempfile
import types
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from agent_contracts import DIMENSION_WEIGHTS
from agent_runtime_context import trusted_server_context
from ai_quality_judge import article_review_fingerprint, judge_article_quality
from generation_policy import build_generation_prompts, decode_generated_payload, parse_generated_payload
# The offline fixture injects inert constructors when the optional production
# DuckDuckGo dependency is not installed.  The real loop still receives the
# explicitly injected fake tools below and performs no network call.
if "outbound_web" not in sys.modules:
    try:
        import outbound_web  # noqa: F401
    except ModuleNotFoundError:
        outbound_stub = types.ModuleType("outbound_web")
        outbound_stub.PublicWebClient = type("PublicWebClient", (), {})
        outbound_stub.WebSearchTool = type("WebSearchTool", (), {})
        sys.modules["outbound_web"] = outbound_stub
from research_agent import run_research_agent
from technical_publish_gate import check_publish_eligibility


FROZEN_NOW = datetime(2026, 10, 1, 8, 17, tzinfo=timezone.utc)


class FixtureTools:
    def __init__(self):
        self.actions = []

    def search_web(self, query):
        self.actions.append({"action": "search_web", "query": query})
        return [{"title": "Official premiere notice", "url": "https://example.com/official",
                 "snippet": "The official site confirms the premiere date."}]

    def fetch_url(self, url):
        self.actions.append({"action": "fetch_url", "url": url})
        return {"final_url": url, "title": "Official notice", "text": "Premiere is October 7."}

    def find_similar_articles(self, query):
        self.actions.append({"action": "find_similar_articles", "query": query})
        return []

    def get_site_article(self, slug):
        self.actions.append({"action": "get_site_article", "slug": slug})
        return {"slug": slug, "title": "Existing fixture article", "content": "Public fixture body."}


def _dossier():
    return {
        "decision": "WRITE_NEW", "topic": "Aster anime premiere",
        "primary_search_intent": "release date", "audience": "anime viewers",
        "confirmed_facts": [{"claim": "The official site confirms October 7.",
                             "source_urls": ["https://example.com/official"]}],
        "uncertainties": ["Regional streaming times are not announced."],
        "sources": [{"url": "https://example.com/official", "role": "official notice",
                     "why_used": "Confirms the October 7 premiere.", "visited": True}],
        "unique_angle": "Separate the confirmed date from regional unknowns.",
        "existing_article_slug": None,
        "reasoning_summary": "Primary evidence supports a concise release-date guide.",
    }


def _judgment():
    return {
        "verdict": "SHIP", "recommended_action": "PUBLISH",
        "indexing_value_summary": "The page answers a distinct release-date question.",
        "required_changes": [],
        "dimensions": {
            name: {"score": 80, "reason": "Fixture evidence supports this dimension.",
                   "evidence": ["Offline fixture observation."]}
            for name in DIMENSION_WEIGHTS
        },
    }


def _writer_payload():
    return {
        "slug": "aster-anime-premiere-date", "category": "新番速报",
        "keywords": ["Aster anime", "premiere date"],
        "translations": {
            "en": {"title": "Aster anime premiere date", "meta_description": "Official date details.",
                    "html_content": "<h1>Aster anime premiere date</h1><p>The official site confirms October 7.</p>"},
            "zh": {"title": "Aster 动画首播日期", "meta_description": "官方首播日期信息。",
                    "html_content": "<h1>Aster 动画首播日期</h1><p>官方网站确认于 10 月 7 日首播。</p>"},
        },
        "schema_data": {"@type": "Article", "headline": "Aster anime premiere date"},
        "claim_evidence": [{"claim": "October 7 premiere", "evidence": "https://example.com/official",
                            "status": "confirmed"}],
        "unique_value": "Separates confirmed date from regional unknowns.",
        "inline_images": [], "visual_prompt": "", "trailer_keyword": "",
    }


async def _run(output):
    candidate = {"id": 1, "title": "Aster premiere", "link": "https://example.com/seed",
                 "date": "2026-09-30", "category": "新番速报", "text_content": "Seed clue"}
    tools = FixtureTools()
    research_responses = iter([
        {"action": "search_web", "arguments": {"query": "Aster premiere official"}, "reason": "Find primary notice"},
        {"action": "fetch_url", "arguments": {"url": "https://example.com/official"}, "reason": "Read primary notice"},
        {"action": "finish_research", "arguments": {"dossier": _dossier()}, "reason": "Enough evidence"},
    ])

    review_responses = iter([
        {"action": "fetch_url", "arguments": {"url": "https://example.com/official"},
         "reason": "Independently verify the article's premiere claim."},
        {"action": "finish_review", "arguments": {"judgment": {
            **_judgment(), "verification_refs": [{"observation_id": "review-1",
                "claim": "Premiere is October 7.", "scope": "full"}]}},
         "reason": "Primary evidence supports the article."},
    ])

    async def model_call(system, user, *, timeout_seconds=None):
        if "independent SEO editor-in-chief" in system:
            return json.dumps(next(review_responses), ensure_ascii=False, allow_nan=False)
        return json.dumps(next(research_responses), ensure_ascii=False, allow_nan=False)

    dossier = await run_research_agent(candidate, model_call, tools, now=lambda: FROZEN_NOW)
    writer_payload = _writer_payload()
    # Build the production writer prompt (the response itself is scripted so
    # this fixture never contacts a text provider).
    build_generation_prompts(
        title=candidate["title"], category=candidate["category"],
        text_content=candidate["text_content"], settings={}, source_url=candidate["link"],
        research_dossier=dossier, candidate_context=candidate, now=lambda: FROZEN_NOW,
    )
    # Exercise the production decoder/parser against the scripted writer output.
    parsed = parse_generated_payload(json.dumps(writer_payload, ensure_ascii=False, allow_nan=False), agentic=True)
    with tempfile.TemporaryDirectory(prefix="agentic-seo-fixture-") as media:
        media_path = Path(media) / "cover.png"
        Image.new("RGB", (32, 32), (80, 140, 220)).save(media_path, format="PNG")
        article = {
            "slug": parsed["slug"], "title": parsed["translations"]["zh"]["title"],
            "content": parsed["translations"]["zh"]["html_content"],
            "excerpt": parsed["translations"]["zh"]["meta_description"],
            "meta_description": parsed["translations"]["zh"]["meta_description"],
            "category": parsed["category"], "author": "AnimePulse", "date": "2026-10-01",
            "read_time": 1, "keywords": parsed["keywords"], "translations": parsed["translations"],
            "schema_data": parsed["schema_data"], "claim_evidence": parsed["claim_evidence"],
            "cover_image": "/uploads/cover.png", "research_dossier": dossier,
        }
        gate = check_publish_eligibility(article, media_root=media)
        audit = await judge_article_quality(article, dossier, [], model_call,
                                            tools=tools, technical_eligibility=gate, now=lambda: FROZEN_NOW)
        article["quality_audit"] = audit
        draft_probe = copy.deepcopy(article)
        draft_probe["cover_image"] = ""
        draft_gate = check_publish_eligibility(draft_probe, media_root=media)
        result = {
            "offline_fixture": True,
            "external_writes": False,
            "production_database": "NOT_USED",
            "provider_requests": "NOT_USED",
            "search_console": "NOT_CONFIGURED",
            "candidate": candidate,
            "trusted_server_context": trusted_server_context(lambda: FROZEN_NOW),
            "research_actions": dossier.get("research_actions", []),
            "research_dossier": dossier,
            "writer_payload": parsed,
            "article_fingerprint": article_review_fingerprint(article),
            "quality_audit": audit,
            "review_actions": audit["review_actions"],
            "technical_publish_gate": gate,
            "final_decision": "draft" if audit["verdict"] != "SHIP" or not gate["eligible"] else "simulated_published",
            "scenarios": {
                "minimum_useful_ship": {"technical_gate": gate, "decision": "simulated_published"},
                "fail_draft": {"technical_gate": draft_gate, "decision": "draft",
                               "reason": "The offline probe omits its cover media."},
            },
            "publication_claim": "SIMULATED_ONLY; no article was published or indexed",
            "prompt_versions": {"research": dossier.get("prompt_version"),
                                "writer": "generation-policy-v5",
                                "judge": audit.get("prompt_version")},
            "model_fixture": "scripted offline responses; no private prompts, keys, or thoughts",
        }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the no-network Agentic SEO fixture")
    parser.add_argument("--output", type=Path, default=Path("reports/agentic-seo-dry-run.json"))
    args = parser.parse_args(argv)
    result = asyncio.run(_run(args.output))
    print(json.dumps({"output": str(args.output), "final_decision": result["final_decision"],
                      "external_writes": result["external_writes"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
