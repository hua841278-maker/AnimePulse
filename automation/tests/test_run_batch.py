import asyncio

import run_batch


def test_run_batch_does_not_count_failed_drafts_as_published(monkeypatch):
    monkeypatch.setenv("AUTO_PUBLISH_ENABLED", "1")
    sections = []

    async def fake_pipeline(tier_mode="default"):
        return [{"slug": "failed-item", "status": "draft"}]

    monkeypatch.setattr(run_batch, "run_pipeline", fake_pipeline)
    monkeypatch.setattr(run_batch.L, "section", sections.append)
    monkeypatch.setattr(run_batch.L, "info", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(run_batch.L, "warn", lambda *_args, **_kwargs: None)

    asyncio.run(run_batch.run_batch(1, tier_mode="tier1"))

    assert any("0/1" in message for message in sections)


def test_run_batch_counts_only_published_articles(monkeypatch):
    monkeypatch.setenv("AUTO_PUBLISH_ENABLED", "1")
    sections = []

    async def fake_pipeline(tier_mode="default"):
        return [{"slug": "published-item", "status": "published"}]

    monkeypatch.setattr(run_batch, "run_pipeline", fake_pipeline)
    monkeypatch.setattr(run_batch.L, "section", sections.append)
    monkeypatch.setattr(run_batch.L, "info", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(run_batch.L, "warn", lambda *_args, **_kwargs: None)

    asyncio.run(run_batch.run_batch(1, tier_mode="tier1"))

    assert any("1/1" in message for message in sections)
