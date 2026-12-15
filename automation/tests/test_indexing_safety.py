import asyncio

import run_batch
import seo_indexer


def _article():
    return {
        "slug": "sample-slug",
        "availableLangs": ["en", "zh"],
        "indexableLangs": ["en", "zh"],
        "canonicalLang": "en",
    }


def test_google_indexing_api_is_removed_from_ordinary_article_path():
    assert not hasattr(seo_indexer, "notify_google_indexing_api")


def test_search_engine_notifier_uses_only_article_indexable_languages(monkeypatch):
    monkeypatch.setenv("INDEXNOW_ENABLED", "1")
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs["json"]))
        return type("Response", (), {"status_code": 202, "text": ""})()

    monkeypatch.setattr(seo_indexer.requests, "post", fake_post)
    monkeypatch.setattr(seo_indexer, "_get_or_create_indexnow_key", lambda: "test-key")

    seo_indexer._notify_search_engines_sync(_article())

    assert len(calls) == 1
    assert calls[0][0].endswith("/indexnow")
    assert calls[0][1]["urlList"] == [
        "https://example.com/en/post/sample-slug",
        "https://example.com/zh/post/sample-slug",
    ]


def test_run_batch_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("AUTO_PUBLISH_ENABLED", raising=False)
    monkeypatch.setattr(
        run_batch,
        "run_pipeline",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("pipeline must not run")),
    )

    asyncio.run(run_batch.run_batch(1))
