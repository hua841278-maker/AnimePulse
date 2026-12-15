import base64

import backlinks
from backlinks import (
    BACKLINK_PLATFORMS,
    build_backlink_config,
    build_campaign_draft,
    pick_backlink_candidates,
    publish_campaign,
    save_platform_config,
)


def test_backlink_config_marks_missing_api_keys(monkeypatch):
    monkeypatch.delenv("BLOGGER_CLIENT_ID", raising=False)
    monkeypatch.delenv("X_API_KEY", raising=False)

    config = build_backlink_config()

    blogger = next(item for item in config["platforms"] if item["id"] == "blogger")
    reddit = next(item for item in config["platforms"] if item["id"] == "reddit")

    assert blogger["configured"] is False
    assert "BLOGGER_CLIENT_ID" in blogger["missing"]
    assert reddit["mode"] == "draft_only"
    assert reddit["configured"] is False


def test_pick_backlink_candidates_scores_recent_visual_articles():
    articles = [
        {
            "slug": "thin",
            "title": "Thin Article",
            "excerpt": "short",
            "date": "2026-06-01",
            "coverImage": "",
        },
        {
            "slug": "strong",
            "title": "Strong Anime News",
            "excerpt": "A complete anime news summary with a useful angle.",
            "date": "2026-06-20",
            "coverImage": "/uploads/strong.jpg",
            "category": "News",
        },
    ]

    candidates = pick_backlink_candidates(articles, limit=1)

    assert candidates[0]["slug"] == "strong"
    assert candidates[0]["score"] > 0
    assert candidates[0]["url"] == "https://example.com/zh/post/strong"


def test_campaign_draft_has_platform_specific_chinese_prompts():
    article = {
        "slug": "ghost-in-the-shell-iqunix-keyboard-keycap-collection",
        "title": "Ghost in the Shell keyboard collection revealed",
        "excerpt": "IQUNIX revealed a new Ghost in the Shell keyboard and keycap collection.",
        "translations": {
            "zh": {
                "title": "攻壳机动队键盘联名公开",
                "excerpt": "IQUNIX 公开全新攻壳机动队键盘与键帽系列，适合收藏党关注。",
            }
        },
        "category": "News",
    }

    draft = build_campaign_draft(article, ["blogger", "reddit", "x"])

    assert set(draft["drafts"]) == {"blogger", "reddit", "x"}
    assert "快速看点" in draft["drafts"]["blogger"]["body"]
    assert "你怎么看" in draft["drafts"]["reddit"]["body"]
    assert "攻壳机动队键盘联名公开" in draft["drafts"]["x"]["body"]
    assert "/zh/post/" in draft["article"]["url"]
    assert len(draft["drafts"]["x"]["body"]) <= 280
    assert draft["status"] == "draft"
    assert len(BACKLINK_PLATFORMS) >= 6


def test_publish_campaign_skips_unconfigured_platforms(monkeypatch):
    monkeypatch.setenv("BACKLINK_PUBLISH_ENABLED", "1")
    for key in [
        "BLOGGER_CLIENT_ID",
        "BLOGGER_CLIENT_SECRET",
        "BLOGGER_BLOG_ID",
        "MEDIUM_INTEGRATION_TOKEN",
        "MEDIUM_AUTHOR_ID",
    ]:
        monkeypatch.delenv(key, raising=False)
    campaign = build_campaign_draft(
        {
            "slug": "oshi-no-ko-news",
            "title": "推子新消息",
            "excerpt": "一条适合外链分发的动漫资讯摘要。",
        },
        ["blogger", "medium", "reddit"],
    )
    campaign["status"] = "approved"

    result = publish_campaign(campaign)

    assert result["success"] is False
    assert result["status"] == "partial"
    assert result["results"]["blogger"]["status"] == "skipped"
    assert "missing_credentials" in result["results"]["blogger"]["reason"]
    assert result["results"]["reddit"]["reason"] == "draft_only_platform"


def test_save_platform_config_masks_saved_secrets(monkeypatch, tmp_path):
    secret_path = tmp_path / "backlink_secrets.json"
    monkeypatch.setenv("BACKLINK_SECRET_PATH", str(secret_path))
    for key in ["BLOGGER_CLIENT_ID", "BLOGGER_CLIENT_SECRET", "BLOGGER_BLOG_ID", "BLOGGER_REFRESH_TOKEN"]:
        monkeypatch.delenv(key, raising=False)

    saved = save_platform_config("blogger", {
        "BLOGGER_CLIENT_ID": "client-id",
        "BLOGGER_CLIENT_SECRET": "client-secret",
        "BLOGGER_BLOG_ID": "blog-id",
        "BLOGGER_REFRESH_TOKEN": "refresh-token",
    })
    config = build_backlink_config()
    blogger = next(item for item in config["platforms"] if item["id"] == "blogger")

    assert saved["configured"] is True
    assert blogger["configured"] is True
    assert blogger["missing"] == []
    assert "client-secret" not in str(blogger)
    assert "client-secret" in secret_path.read_text(encoding="utf-8")


def test_saved_platform_config_is_used_by_publish(monkeypatch, tmp_path):
    monkeypatch.setenv("BACKLINK_PUBLISH_ENABLED", "1")
    secret_path = tmp_path / "backlink_secrets.json"
    monkeypatch.setenv("BACKLINK_SECRET_PATH", str(secret_path))
    monkeypatch.setenv("BLOGGER_PUBLISH_ADAPTER", "dry_run")
    for key in ["BLOGGER_CLIENT_ID", "BLOGGER_CLIENT_SECRET", "BLOGGER_BLOG_ID", "BLOGGER_REFRESH_TOKEN"]:
        monkeypatch.delenv(key, raising=False)
    save_platform_config("blogger", {
        "BLOGGER_CLIENT_ID": "client-id",
        "BLOGGER_CLIENT_SECRET": "client-secret",
        "BLOGGER_BLOG_ID": "blog-id",
        "BLOGGER_REFRESH_TOKEN": "refresh-token",
    })
    campaign = build_campaign_draft({
        "slug": "configured-blogger-test",
        "title": "已配置平台测试",
        "excerpt": "这是一条测试摘要。",
    }, ["blogger"])
    campaign["status"] = "approved"

    result = publish_campaign(campaign)

    assert result["results"]["blogger"]["status"] == "dry_run"


def test_blogger_api_adapter_exchanges_refresh_token_and_posts(monkeypatch):
    monkeypatch.setenv("BACKLINK_PUBLISH_ENABLED", "1")
    monkeypatch.setenv("BLOGGER_CLIENT_ID", "client-id")
    monkeypatch.setenv("BLOGGER_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv("BLOGGER_BLOG_ID", "blog-id")
    monkeypatch.setenv("BLOGGER_REFRESH_TOKEN", "refresh-token")
    monkeypatch.setenv("BLOGGER_PUBLISH_ADAPTER", "blogger_api")
    calls = []

    def fake_post(url, data=None, json=None, headers=None, timeout=None):
        calls.append({"url": url, "data": data, "json": json, "headers": headers, "timeout": timeout})
        if url == "https://oauth2.googleapis.com/token":
            return _FakeGithubResponse(200, {"access_token": "access-token"})
        if url == "https://www.googleapis.com/blogger/v3/blogs/blog-id/posts/":
            return _FakeGithubResponse(200, {
                "url": "https://example.blogspot.com/2026/06/test.html",
                "id": "post-id",
            })
        return _FakeGithubResponse(404, {"message": "unexpected url"})

    monkeypatch.setattr(backlinks.requests, "post", fake_post)
    campaign = build_campaign_draft({
        "slug": "blogger-test",
        "title": "Blogger Anime Article",
        "excerpt": "A clean anime summary for Blogger readers.",
    }, ["blogger"])
    campaign["status"] = "approved"

    result = publish_campaign(campaign, ["blogger"])

    blogger = result["results"]["blogger"]
    assert blogger["status"] == "published"
    assert blogger["url"] == "https://example.blogspot.com/2026/06/test.html"
    assert calls[0]["data"]["refresh_token"] == "refresh-token"
    assert calls[1]["headers"]["Authorization"] == "Bearer access-token"
    assert "Blogger Anime Article" in calls[1]["json"]["title"]
    assert "https://example.com/zh/post/blogger-test" in calls[1]["json"]["content"]


class _FakeGithubResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = str(payload)

    def json(self):
        return self._payload


def test_github_readme_adapter_creates_managed_backlink_block(monkeypatch):
    monkeypatch.setenv("BACKLINK_PUBLISH_ENABLED", "1")
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setenv("GITHUB_BACKLINK_REPO", "owner/repo")
    monkeypatch.setenv("GITHUB_PUBLISH_ADAPTER", "github_readme")
    calls = {}

    def fake_get(url, headers=None, timeout=None):
        calls["get"] = {"url": url, "headers": headers, "timeout": timeout}
        return _FakeGithubResponse(404, {"message": "Not Found"})

    def fake_put(url, headers=None, json=None, timeout=None):
        calls["put"] = {"url": url, "headers": headers, "json": json, "timeout": timeout}
        return _FakeGithubResponse(201, {
            "content": {"html_url": "https://github.com/owner/repo/blob/main/README.md"}
        })

    monkeypatch.setattr(backlinks.requests, "get", fake_get)
    monkeypatch.setattr(backlinks.requests, "put", fake_put)
    campaign = build_campaign_draft({
        "slug": "test-article",
        "title": "Test Anime Article",
        "excerpt": "Useful anime news summary for readers.",
    }, ["github"])
    campaign["status"] = "approved"

    result = publish_campaign(campaign, ["github"])

    payload = calls["put"]["json"]
    readme = base64.b64decode(payload["content"]).decode("utf-8")
    assert result["results"]["github"]["status"] == "published"
    assert calls["get"]["url"] == "https://api.github.com/repos/owner/repo/contents/README.md"
    assert calls["put"]["url"] == "https://api.github.com/repos/owner/repo/contents/README.md"
    assert "AnimePulse backlink:start" in readme
    assert "- [Test Anime Article](https://example.com/zh/post/test-article)" in readme
    assert "[]()" not in readme
    assert payload["message"] == "Update AnimePulse backlink links"


def test_github_readme_adapter_drops_legacy_empty_link_entries(monkeypatch):
    monkeypatch.setenv("BACKLINK_PUBLISH_ENABLED", "1")
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setenv("GITHUB_BACKLINK_REPO", "owner/repo")
    monkeypatch.setenv("GITHUB_PUBLISH_ADAPTER", "github_readme")
    calls = {}
    legacy = """# AnimePulse Links

<!-- AnimePulse backlink:start -->
## AnimePulse links

- [Old Article](https://example.com/zh/post/old) - - []() - Broken excerpt.
<!-- AnimePulse backlink:end -->
"""

    def fake_get(url, headers=None, timeout=None):
        return _FakeGithubResponse(200, {
            "sha": "readme-sha",
            "content": base64.b64encode(legacy.encode("utf-8")).decode("ascii"),
        })

    def fake_put(url, headers=None, json=None, timeout=None):
        calls["put"] = {"json": json}
        return _FakeGithubResponse(200, {
            "content": {"html_url": "https://github.com/owner/repo/blob/main/README.md"}
        })

    monkeypatch.setattr(backlinks.requests, "get", fake_get)
    monkeypatch.setattr(backlinks.requests, "put", fake_put)
    campaign = build_campaign_draft({
        "slug": "new-article",
        "title": "New Anime Article",
        "excerpt": "Clean anime news summary.",
    }, ["github"])
    campaign["status"] = "approved"

    publish_campaign(campaign, ["github"])

    payload = calls["put"]["json"]
    readme = base64.b64decode(payload["content"]).decode("utf-8")
    assert payload["sha"] == "readme-sha"
    assert "[]()" not in readme
    assert "Old Article" not in readme
    assert "- - Clean" not in readme
