import api_server


def en_zh_article():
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


def test_missing_article_locale_redirects_to_canonical(client, monkeypatch):
    monkeypatch.setattr(api_server, "get_article", lambda *args, **kwargs: en_zh_article())
    monkeypatch.setattr(
        api_server,
        "render_post_page",
        lambda slug, lang, **kwargs: "<html><head><title>sample</title></head></html>",
    )

    response = client.get("/ja/post/sample-slug", follow_redirects=False)

    assert response.status_code == 301
    assert response.headers["location"] == "/en/post/sample-slug"


def test_unknown_language_returns_real_404(client):
    response = client.get("/fr/post/sample-slug", follow_redirects=False)

    assert response.status_code == 404
    assert "noindex" in response.text


def test_missing_article_returns_real_404(client, monkeypatch):
    monkeypatch.setattr(api_server, "get_article", lambda *args, **kwargs: None)

    response = client.get("/en/post/not-found", follow_redirects=False)

    assert response.status_code == 404
    assert "noindex" in response.text
