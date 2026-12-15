import backlinks
from backlinks import build_campaign_draft, publish_campaign


def _campaign(status="draft"):
    campaign = build_campaign_draft(
        {
            "slug": "sample-slug",
            "title": "Sample anime article",
            "excerpt": "A useful anime article summary for outreach.",
        },
        ["blogger"],
    )
    campaign["status"] = status
    return campaign


def test_backlink_publish_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("BACKLINK_PUBLISH_ENABLED", raising=False)
    monkeypatch.setattr(
        backlinks.requests,
        "post",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("external request must not run")
        ),
    )

    result = publish_campaign(_campaign(status="approved"))

    assert result["success"] is False
    assert result["status"] == "skipped"
    assert result["reason"] == "feature_disabled"


def test_backlink_publish_requires_approved_campaign(monkeypatch):
    monkeypatch.setenv("BACKLINK_PUBLISH_ENABLED", "1")
    monkeypatch.setattr(
        backlinks.requests,
        "post",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("external request must not run")
        ),
    )

    result = publish_campaign(_campaign(status="draft"))

    assert result["success"] is False
    assert result["status"] == "skipped"
    assert result["reason"] == "campaign_not_approved"
