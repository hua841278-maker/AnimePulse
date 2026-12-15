import api_server


def article_with_en_zh_only():
    return {
        "slug": "sample-slug",
        "status": "published",
        "title": "中文标题",
        "content": "<p>" + ("中文正文内容。" * 220) + "</p>",
        "metaDescription": "中文摘要。" * 20,
        "coverImage": "/uploads/cover.jpg",
        "translations": {
            "en": {
                "title": "English title",
                "html_content": "<p>" + ("English article body. " * 80) + "</p>",
                "meta_description": "English summary. " * 12,
            }
        },
    }


def article_with_ja_translation(seo_reviewed=None):
    article = article_with_en_zh_only()
    article["translations"]["ja"] = {
        "title": "Japanese title",
        "html_content": "<p>" + ("Japanese article body. " * 80) + "</p>",
    }
    if seo_reviewed is not None:
        article["translations"]["ja"]["seo_reviewed"] = seo_reviewed
    return article


def test_article_api_exposes_locale_state(client, monkeypatch):
    monkeypatch.setattr(
        api_server,
        "_get_cached_article_detail",
        lambda slug: article_with_en_zh_only(),
    )
    monkeypatch.setattr(
        api_server,
        "_schedule_article_view_increment",
        lambda slug, background_tasks: None,
    )

    payload = client.get("/api/articles/sample-slug").json()["article"]

    assert payload["availableLangs"] == ["en", "zh"]
    assert payload["indexableLangs"] == ["en", "zh"]
    assert payload["canonicalLang"] == "en"


def test_article_api_keeps_unreviewed_ja_available_but_not_indexable(client, monkeypatch):
    monkeypatch.setattr(
        api_server,
        "_get_cached_article_detail",
        lambda slug: article_with_ja_translation(),
    )
    monkeypatch.setattr(
        api_server,
        "_schedule_article_view_increment",
        lambda slug, background_tasks: None,
    )

    payload = client.get("/api/articles/sample-slug").json()["article"]

    assert payload["availableLangs"] == ["en", "zh", "ja"]
    assert payload["indexableLangs"] == ["en", "zh"]
    assert payload["canonicalLang"] == "en"


def test_article_api_exposes_reviewed_ja_as_indexable(client, monkeypatch):
    monkeypatch.setattr(
        api_server,
        "_get_cached_article_detail",
        lambda slug: article_with_ja_translation(seo_reviewed=True),
    )
    monkeypatch.setattr(
        api_server,
        "_schedule_article_view_increment",
        lambda slug, background_tasks: None,
    )

    payload = client.get("/api/articles/sample-slug").json()["article"]

    assert payload["indexableLangs"] == ["en", "zh", "ja"]


def test_sitemap_locale_set_matches_article_policy():
    article = article_with_en_zh_only()

    assert api_server._sitemap_article_langs(article) == ["en", "zh"]
