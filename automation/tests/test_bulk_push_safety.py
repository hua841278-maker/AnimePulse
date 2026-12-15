import bulk_push


def _article():
    return {
        "slug": "sample-slug",
        "status": "published",
        "title": "中文标题",
        "content": "<p>" + ("中文正文内容。" * 220) + "</p>",
        "meta_description": "中文摘要。" * 20,
        "cover_image": "/uploads/cover.jpg",
        "translations": {
            "en": {
                "title": "English title",
                "html_content": "<p>" + ("English article body. " * 80) + "</p>",
                "meta_description": "English summary. " * 12,
            }
        },
    }


def test_bulk_push_defaults_to_dry_run(monkeypatch):
    calls = []
    monkeypatch.setattr(bulk_push, "get_indexable_articles", lambda limit, since: [_article()])
    monkeypatch.setattr(
        bulk_push.requests,
        "post",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )

    result = bulk_push.bulk_push(limit=10, delay=0)

    assert result["dry_run"] is True
    assert result["url_count"] == 2
    assert calls == []


def test_bulk_push_requires_execute_since_and_flag(monkeypatch):
    monkeypatch.setattr(bulk_push, "get_indexable_articles", lambda limit, since: [_article()])
    monkeypatch.delenv("INDEXNOW_ENABLED", raising=False)

    result = bulk_push.bulk_push(limit=10, delay=0, execute=True, since="2026-07-01")

    assert result["skipped"] == "INDEXNOW_ENABLED"
