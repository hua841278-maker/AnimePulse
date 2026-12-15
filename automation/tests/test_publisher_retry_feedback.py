from publisher import (
    add_generation_retry_feedback,
    build_quality_retry_feedback,
    should_retry_quality_gate,
)
import asyncio
from test_agentic_publisher import dossier, review


def test_generation_retry_feedback_preserves_source_and_adds_audit_reason():
    item = {
        "title": "Overgeared Anime Trailer",
        "text_content": "Official source confirms a trailer and cast update.",
    }

    updated = add_generation_retry_feedback(
        item,
        Exception("Generated en article is too thin (544 < 650)."),
        2,
    )

    assert updated is not item
    assert updated["text_content"] == item["text_content"]
    assert "Generated en article is too thin" in updated["generation_feedback"]
    assert "Do not invent facts" in updated["generation_feedback"]


def test_quality_retry_feedback_lists_dimension_fixes_without_rewriting_source():
    feedback = build_quality_retry_feedback(
        {
            "score": 74,
            "verdict": "REVIEW",
            "reasons": ["boilerplate_language"],
            "vetoes": [],
            "top_fixes": [
                "Replace generic introduction with a source-backed direct answer.",
                "Add one distinct production-context insight.",
            ],
        }
    )

    assert "74" in feedback
    assert "boilerplate_language" in feedback
    assert "source-backed direct answer" in feedback
    assert "Do not invent facts" in feedback


def test_quality_gate_retries_only_generated_publish_attempts_before_limit():
    saved = {"status": "draft", "quality_audit": {"score": 74, "verdict": "REVIEW"}}

    assert should_retry_quality_gate(saved, requested_status="published", attempt=1, max_retries=3)
    assert not should_retry_quality_gate(saved, requested_status="published", attempt=3, max_retries=3)
    assert not should_retry_quality_gate(saved, requested_status="draft", attempt=1, max_retries=3)
    assert not should_retry_quality_gate(
        {"status": "published", "quality_audit": {"score": 98, "verdict": "SHIP"}},
        requested_status="published",
        attempt=1,
        max_retries=3,
    )


def test_pipeline_retries_a_review_draft_with_quality_feedback(monkeypatch):
    from test_agentic_publisher import offline_source_io
    from source_catalog import valid_evidence
    offline_source_io(monkeypatch)
    import publisher

    item = {
        "id": 9,
        "slug": "retry-me",
        "title": "Retry Me Anime Update",
        "link": "https://www.crunchyroll.com/news/announcements/retry-me",
        "category": "Anime News",
        "cover_image": "/uploads/retry.webp",
        "extra_images": [],
        "date": "2026-07-24",
        "author": "Feed",
        "text_content": (
            "The official announcement confirms a July 24, 2026 premiere, "
            "12 episodes, and weekly streaming availability on Crunchyroll."
        ),
        "keywords": ["anime"],
    }
    generated = {
        "slug": "retry-me",
        "title": item["title"],
        "status": "published",
        "cover_image": item["cover_image"],
    }
    generated_sources = []
    generated_feedback = []
    publish_calls = []
    archive_calls = []

    def archive(candidate, research_dossier):
        assert valid_evidence(candidate)
        archive_calls.append(({key:candidate[key] for key in item}, research_dossier))
        return 91

    class FakeGenerator:
        async def _research_candidate(self, item, recent=None, *, history_session):
            return dossier()

        async def generate_article(self, current_item, recent_articles=None, research_dossier=None, *, history_session):
            assert len(archive_calls) == 1, "research must be archived before either write phase"
            generated_sources.append(current_item["text_content"])
            generated_feedback.append(current_item.get("generation_feedback", ""))
            result = dict(generated, status="draft")
            audit = review(result, "REVIEW" if len(generated_sources) == 1 else "SHIP")
            if audit["verdict"] == "REVIEW":
                audit["indexing_value_summary"] = "boilerplate_language"
            return result

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, *_args, **_kwargs):
            return None

        def fetchall(self):
            return []

    class Connection:
        def cursor(self):
            return Cursor()

    results = [
        {"slug": "retry-me", "status": "draft", "quality_audit": {
            "score": 74,
            "verdict": "REVIEW",
            "reasons": ["boilerplate_language"],
            "vetoes": [],
            "top_fixes": ["Add a source-backed direct answer."],
        }},
        {"slug": "retry-me", "status": "published", "quality_audit": {
            "score": 91,
            "verdict": "SHIP",
            "reasons": [],
            "vetoes": [],
            "top_fixes": [],
        }},
    ]

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(publisher, "enabled", lambda _name: True)
    monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
    monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: dict(item))
    monkeypatch.setattr(publisher, "AIGenerator", FakeGenerator)
    monkeypatch.setattr(publisher, "get_connection", lambda: Connection())
    monkeypatch.setattr(publisher, "release_connection", lambda _conn: None)
    # This retry-policy test isolates archive I/O; dedicated persistence tests
    # execute the real independent archive transaction with a stateful DB fake.
    monkeypatch.setattr(publisher, "save_research_run", archive)
    monkeypatch.setattr(publisher, "publish_article", lambda article: publish_calls.append(article) or results[-1])
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", lambda _id, expected_hash: None)
    monkeypatch.setattr(publisher, "_warm_published_article", lambda _slug: None)
    monkeypatch.setattr(publisher.asyncio, "sleep", no_sleep)

    output = asyncio.run(publisher.run_pipeline())

    assert output[0]["status"] == "published"
    assert len(publish_calls) == 1
    assert publish_calls[0]["status"] == "published"
    assert publish_calls[0]["research_run_id"] == 91
    assert publish_calls[0]["quality_audit"]["research_run_id"] == 91
    assert archive_calls == [(item, dossier())]
    assert len(generated_sources) == 2
    assert generated_sources[1] == generated_sources[0]
    assert "boilerplate_language" in generated_feedback[1]
    assert "Do not invent facts" in generated_feedback[1]
