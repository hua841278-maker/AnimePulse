import asyncio
import copy

import agent_fixtures
import generate_specific
import publisher


def test_generate_specific_delegates_category_before_review(monkeypatch):
    seen = {}

    async def fake_process(item, **kwargs):
        seen["item"] = copy.deepcopy(item)
        seen["kwargs"] = kwargs
        return {"status": "draft", "title": item["title"]}

    monkeypatch.setattr(generate_specific, "agentic_seo_enabled", lambda: True)
    monkeypatch.setattr(generate_specific, "process_candidate", fake_process)
    result = asyncio.run(generate_specific.generate_and_publish(
        {"id": 4, "title": "Seed", "category": "old"}, "排行榜"))
    assert result["status"] == "draft"
    assert seen["item"]["category"] == "old"
    assert seen["kwargs"]["forced_category"] == "排行榜"


def test_force_draft_uses_shared_processor_without_processed_or_warm_side_effects(monkeypatch):
    from test_agentic_publisher import offline_source_io
    offline_source_io(monkeypatch)
    candidate = agent_fixtures.candidate()
    candidate["id"] = 77

    class FakeGenerator:
        async def _research_candidate(self, item, recent=None, *, history_session):
            return agent_fixtures.valid_dossier()

        async def generate_article(self, item, **kwargs):
            assert kwargs["forced_category"] == "新番速报"
            article = agent_fixtures.short_complete_article()
            article["category"] = item["category"]
            article["quality_audit"] = agent_fixtures.valid_judgment()
            return article

    monkeypatch.setattr(publisher, "agentic_seo_enabled", lambda: True)
    monkeypatch.setattr(publisher, "save_research_run", lambda *_args: 9)
    monkeypatch.setattr(publisher, "publish_article", lambda article: {
        "slug": article["slug"], "status": article["status"], "title": article["title"]
    })
    monkeypatch.setattr(publisher, "mark_scraped_item_processed",
                        lambda *_args: (_ for _ in ()).throw(AssertionError("processed")))
    monkeypatch.setattr(publisher, "_warm_published_article",
                        lambda *_args: (_ for _ in ()).throw(AssertionError("warm")))
    saved = asyncio.run(publisher.process_candidate(
        candidate, generator_factory=FakeGenerator, recent_articles=[],
        force_draft=True, forced_category="新番速报", mark_processed=False))
    assert saved["status"] == "draft"
