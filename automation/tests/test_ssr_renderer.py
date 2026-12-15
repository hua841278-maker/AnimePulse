import json

import ssr_renderer


def test_render_post_page_outputs_hreflang_and_en_translation(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>",
    )
    monkeypatch.setattr(ssr_renderer, "_get_cached_post", lambda key: None)
    monkeypatch.setattr(ssr_renderer, "_set_cached_post", lambda key, html: None)
    monkeypatch.setattr(
        ssr_renderer,
        "get_article",
        lambda slug, track_view=False: {
            "slug": slug,
            "title": "中文标题",
            "excerpt": "中文摘要",
            "content": "<p>中文正文</p>",
            "coverImage": "/uploads/cover.png",
            "date": "2026-06-07",
            "author": "AnimePulse",
            "category": "新番速报",
            "keywords": ["July anime", "main visual"],
            "updatedAt": "2026-06-08",
            "translations": {
                "en": {
                    "title": "English title",
                    "meta_description": "English meta description",
                    "html_content": "<p>English body</p>",
                }
            },
        },
    )

    html = ssr_renderer.render_post_page("sample-slug", "en")

    assert '<link data-ssr-seo="true" rel="alternate" hreflang="zh-CN" href="https://example.com/zh/post/sample-slug" />' in html
    assert '<link data-ssr-seo="true" rel="alternate" hreflang="x-default" href="https://example.com/en/post/sample-slug" />' in html
    assert "English body" in html
    assert "中文正文" not in html
    assert 'content="en_US"' in html

    marker = '<script type="application/ld+json"'
    start_tag_end = html.index(">", html.index(marker)) + 1
    end = html.index("</script>", start_tag_end)
    schema = json.loads(html[start_tag_end:end])

    assert 'data-ssr-seo="true"' in html[html.index(marker):start_tag_end]

    assert schema["@type"] == "NewsArticle"
    assert schema["headline"] == "English title"
    assert schema["inLanguage"] == "en"
    assert schema["dateModified"] == "2026-06-08"
    assert schema["articleSection"] == "新番速报"
    assert schema["keywords"] == ["July anime", "main visual"]
    assert schema["publisher"]["logo"]["url"] == "https://example.com/logo.png"


def test_render_post_page_outputs_single_helmet_compatible_seo_tags(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: (
            "<html><head>"
            '<meta name="robots" content="max-image-preview:large" />'
            "<title>Old</title><!-- SSR_META -->"
            "</head><body><div id=\"root\"></div><!-- SSR_CONTENT --></body></html>"
        ),
    )
    monkeypatch.setattr(ssr_renderer, "_get_cached_post", lambda key: None)
    monkeypatch.setattr(ssr_renderer, "_set_cached_post", lambda key, html: None)
    monkeypatch.setattr(
        ssr_renderer,
        "get_article",
        lambda slug, track_view=False: {
            "slug": slug,
            "title": "Vistoria season preview",
            "excerpt": "One clean SEO description.",
            "content": "<h2>Quick answer</h2><p>Article body</p>",
            "coverImage": "/uploads/cover.png",
            "date": "2026-06-21",
            "author": "AnimePulse",
            "category": "Anime News",
            "translations": {},
        },
    )

    html = ssr_renderer.render_post_page("vistoria-season-preview", "zh")

    assert html.lower().count("<title") == 1
    assert html.lower().count('name="description"') == 1
    assert html.lower().count('rel="canonical"') == 1
    assert html.lower().count("<h1") == 1
    assert '<title data-ssr-seo="true">' in html
    assert '<meta data-ssr-seo="true" name="description"' in html
    assert '<link data-ssr-seo="true" rel="canonical"' in html
    assert html.lower().count('name="robots"') == 1


def test_render_post_page_shortens_overlong_meta_title(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>",
    )
    monkeypatch.setattr(ssr_renderer, "_get_cached_post", lambda key: None)
    monkeypatch.setattr(ssr_renderer, "_set_cached_post", lambda key, html: None)
    monkeypatch.setattr(
        ssr_renderer,
        "get_article",
        lambda slug, track_view=False: {
            "slug": slug,
            "title": "5 Masterpiece Shonen Anime You Should Watch Before Black Clover Returns",
            "excerpt": "A focused AnimePulse guide to five shonen anime worth watching before Black Clover returns.",
            "content": "<p>Article body</p>",
            "coverImage": "/uploads/cover.png",
            "date": "2026-06-21",
            "author": "AnimePulse",
            "category": "Anime News",
            "translations": {},
        },
    )

    html = ssr_renderer.render_post_page("5-masterpiece-shonen-better-than-black-clover", "en")
    title_tag = html.index("<title")
    title_start = html.index(">", title_tag) + 1
    title_end = html.index("</title>")
    title = html[title_start:title_end]

    assert len(title) <= 68
    assert title.endswith(" | AnimePulse")
    assert "…" in title


def test_render_post_page_extends_short_meta_description(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>",
    )
    monkeypatch.setattr(ssr_renderer, "_get_cached_post", lambda key: None)
    monkeypatch.setattr(ssr_renderer, "_set_cached_post", lambda key, html: None)
    monkeypatch.setattr(
        ssr_renderer,
        "get_article",
        lambda slug, track_view=False: {
            "slug": slug,
            "title": "Frieren Season 2 Trailer",
            "excerpt": "PV released.",
            "content": "<p>The new trailer confirms returning cast, release timing, production details, and early story clues for anime fans following the sequel.</p>",
            "coverImage": "/uploads/cover.png",
            "date": "2026-06-21",
            "author": "AnimePulse",
            "category": "Anime News",
            "translations": {},
        },
    )

    html = ssr_renderer.render_post_page("frieren-season-2-trailer", "en")

    marker = 'name="description" content="'
    start = html.index(marker) + len(marker)
    end = html.index('"', start)
    description = html[start:end]

    assert len(description) >= 120
    assert "Frieren Season 2 Trailer" in description


def test_render_category_page_outputs_distinct_long_metadata(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>",
    )
    monkeypatch.setattr(ssr_renderer, "load_indexing_article_summaries", lambda: [])

    news_html = ssr_renderer.render_category_page("新闻", "News", "en")
    rankings_html = ssr_renderer.render_category_page("排行榜", "Rankings", "en")

    def title_of(html):
        return html[html.index("<title") : html.index("</title>")]

    def description_of(html):
        marker = 'name="description" content="'
        start = html.index(marker) + len(marker)
        end = html.index('"', start)
        return html[start:end]

    assert title_of(news_html) != title_of(rankings_html)
    assert "Latest Anime News" in title_of(news_html)
    assert "Anime Rankings" in title_of(rankings_html)
    assert len(description_of(news_html)) >= 120
    assert len(description_of(rankings_html)) >= 120


def test_render_category_page_uses_explicit_url_slug(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>",
    )
    monkeypatch.setattr(
        ssr_renderer,
        "load_indexing_article_summaries",
        lambda: [
            {
                "category": "Anime News",
                "indexableLangs": ["zh"],
                "slug": "sample-anime",
                "title": "Sample anime",
            }
        ],
    )

    html = ssr_renderer.render_category_page("新番速报", "新番速报", "zh", url_slug="anime-news")

    assert '<link data-ssr-seo="true" rel="canonical" href="https://example.com/zh/anime-news" />' in html
    assert "<h1>新番速报</h1>" in html
    assert 'name="description"' in html


def test_empty_category_is_noindex_follow(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>",
    )
    monkeypatch.setattr(ssr_renderer, "load_indexing_article_summaries", lambda: [])

    html = ssr_renderer.render_category_page("评测", "Reviews", "en", url_slug="reviews")

    assert 'name="robots" content="noindex, follow"' in html
    assert 'rel="canonical"' not in html
    assert 'rel="alternate"' not in html


def test_empty_anime_page_is_noindex_follow(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>",
    )

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            return None

        def fetchall(self):
            return []

    class Connection:
        def cursor(self):
            return Cursor()

    monkeypatch.setattr(ssr_renderer, "get_connection", lambda: Connection())
    monkeypatch.setattr(ssr_renderer, "release_connection", lambda conn: None)

    html = ssr_renderer.render_anime_page("en")

    assert 'name="robots" content="noindex, follow"' in html
    assert 'rel="canonical"' not in html
    assert 'rel="alternate"' not in html


def test_anime_page_alternates_match_supported_route_languages(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>",
    )

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query):
            return None

        def fetchall(self):
            return [("One Piece", "Synopsis", 9.0, "TV", "Currently Airing")]

    class Connection:
        def cursor(self):
            return Cursor()

    monkeypatch.setattr(ssr_renderer, "get_connection", lambda: Connection())
    monkeypatch.setattr(ssr_renderer, "release_connection", lambda conn: None)

    html = ssr_renderer.render_anime_page("en")

    assert 'rel="canonical" href="https://example.com/en/anime"' in html
    expected_hreflangs = {"en": "en", "zh": "zh-CN", "ja": "ja", "ko": "ko"}
    for lang, hreflang in expected_hreflangs.items():
        assert f'hreflang="{hreflang}" href="https://example.com/{lang}/anime"' in html


def test_anime_news_category_uses_anime_news_aliases(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>",
    )
    monkeypatch.setattr(
        ssr_renderer,
        "load_indexing_article_summaries",
        lambda: [
            {
                "category": "Anime News",
                "indexableLangs": ["en"],
                "slug": "anime-news-item",
                "title": "Anime news item",
            }
        ],
    )

    html = ssr_renderer.render_category_page(
        "新番速报",
        "New Seasons",
        "en",
        url_slug="anime-news",
    )

    assert 'rel="canonical" href="https://example.com/en/anime-news"' in html
    assert "anime-news-item" in html


def test_render_category_page_uses_indexing_summaries_for_filtering_and_alternates(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>",
    )

    def reject_load_articles():
        raise AssertionError("render_category_page must not load full articles")

    monkeypatch.setattr(ssr_renderer, "load_articles", reject_load_articles)
    category_articles = [
        {
            "category": "Anime News",
            "indexableLangs": ["en", "zh"],
            "slug": f"en-news-{index}",
            "title": f"English news {index}",
        }
        for index in range(1, 21)
    ]
    category_articles.append(
        {
            "category": "Anime News",
            "indexableLangs": ["ja"],
            "slug": "ja-news-sentinel",
            "title": "Japanese news sentinel",
        }
    )
    monkeypatch.setattr(
        ssr_renderer,
        "load_indexing_article_summaries",
        lambda: category_articles,
    )

    html = ssr_renderer.render_category_page("新闻", "News", "en", url_slug="news")

    for index in range(1, 21):
        assert f'href="/en/post/en-news-{index}"' in html
    assert "ja-news-sentinel" not in html
    assert 'rel="canonical" href="https://example.com/en/news"' in html
    assert 'hreflang="zh-CN" href="https://example.com/zh/news"' in html
    assert 'hreflang="ja" href="https://example.com/ja/news"' in html


def test_inject_meta_trims_robots_before_noindex_check(monkeypatch):
    html = '<html><head><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>'

    rendered = ssr_renderer._inject_meta(
        html,
        title="Empty",
        description="Empty",
        url="/en/anime",
        robots="  NoIndex, Follow",
    )

    assert 'name="robots" content="  NoIndex, Follow"' in rendered
    assert 'rel="canonical"' not in rendered
    assert 'rel="alternate"' not in rendered


def test_render_static_page_outputs_unique_indexable_metadata(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>",
    )

    html = ssr_renderer.render_static_page("about", "zh")

    assert '<title data-ssr-seo="true">关于 AnimePulse - 动漫资讯平台介绍 | AnimePulse</title>' in html
    assert '<link data-ssr-seo="true" rel="canonical" href="https://example.com/zh/about" />' in html
    assert "<h1>关于 AnimePulse</h1>" in html
    assert html.count('name="description"') == 1


def test_render_post_page_sanitizes_stored_article_html(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>",
    )
    monkeypatch.setattr(ssr_renderer, "_get_cached_post", lambda key: None)
    monkeypatch.setattr(ssr_renderer, "_set_cached_post", lambda key, html: None)
    monkeypatch.setattr(
        ssr_renderer,
        "get_article",
        lambda slug, track_view=False: {
            "slug": slug,
            "title": 'Safe </script><script>alert("title")</script>',
            "excerpt": "Summary",
            "content": (
                '<p onclick="alert(1)">Body</p>'
                '<script>alert("body")</script>'
                '<a href="javascript:alert(2)">bad link</a>'
                '<img src="/uploads/good.jpg" onerror="alert(3)">'
            ),
            "coverImage": "/uploads/cover.png",
            "date": "2026-06-11",
            "author": "AnimePulse",
            "category": "新闻资讯",
            "translations": {},
        },
    )

    html = ssr_renderer.render_post_page("unsafe", "zh")

    assert "<script>alert" not in html
    assert "onclick=" not in html
    assert "onerror=" not in html
    assert "javascript:" not in html
    assert '<img src="/uploads/good.jpg"' in html
    assert "\\u003c/script\\u003e" in html


def test_render_post_page_repairs_dangling_seo_answer_block(monkeypatch):
    complete_sentence = (
        "\u300a\u732b\u4e0e\u9f99\u300b\u57fa\u7840\u653e\u9001\u60c5\u62a5\uff08\u901f\u89c8\u7248\uff09"
        "\u9996\u64ad\u65e5\u671f\u4e3a2025\u5e747\u67084\u65e5\uff0c\u603b\u96c6\u6570\u5c1a\u672a\u516c\u5e03\uff0c"
        "\u770b\u70b9\u805a\u7126\u4e00\u53ea\u732b\u4e0e\u4e00\u6761\u9f99\u5728\u5947\u5e7b\u4e16\u754c\u4e2d\u7ed3\u4e0b\u7f81\u7eca\u7684\u6545\u4e8b\u3002"
    )
    dangling_sentence = "\u867d\u7136\u8be6\u7ec6\u5267\u60c5\u5c1a\u672a\u516c\u5f00\uff0c\u4f46\u4ece\u9884\u544a\u7247\u6765"

    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>",
    )
    monkeypatch.setattr(ssr_renderer, "_get_cached_post", lambda key: None)
    monkeypatch.setattr(ssr_renderer, "_set_cached_post", lambda key, html: None)
    monkeypatch.setattr(
        ssr_renderer,
        "get_article",
        lambda slug, track_view=False: {
            "slug": slug,
            "title": "Neko to Ryuu",
            "excerpt": "Summary",
            "content": f'<section class="seo-answer-block"><h2>\u5feb\u901f\u7ed3\u8bba</h2><p>{complete_sentence}{dangling_sentence}</p></section><p>Body stays.</p>',
            "coverImage": "/uploads/cover.png",
            "date": "2026-06-19",
            "author": "AnimePulse",
            "category": "News",
            "translations": {},
        },
    )

    html = ssr_renderer.render_post_page("neko", "zh")

    assert complete_sentence in html
    assert dangling_sentence not in html
    assert "Body stays." in html


def test_render_post_page_unwraps_legacy_nested_image_fragments(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>",
    )
    monkeypatch.setattr(ssr_renderer, "_get_cached_post", lambda key: None)
    monkeypatch.setattr(ssr_renderer, "_set_cached_post", lambda key, html: None)
    monkeypatch.setattr(
        ssr_renderer,
        "get_article",
        lambda slug, track_view=False: {
            "slug": slug,
            "title": "Hard sci-fi anime",
            "excerpt": "Summary",
            "content": (
                '<p>Intro</p><figure><img src="<figure class="article-inline-image">'
                '<img src="/uploads/hard-sci-fi-extra1.jpg" alt="Article img1" '
                'loading="lazy" decoding="async" /></figure>" alt="Cover collage"></figure>'
                '<h2>1. Dr. Stone</h2>'
            ),
            "coverImage": "/uploads/cover.png",
            "date": "2026-06-24",
            "author": "AnimePulse",
            "category": "Rankings",
            "translations": {},
        },
    )

    html = ssr_renderer.render_post_page("hard-sci-fi", "zh")

    assert '<img src="/uploads/hard-sci-fi-extra1.jpg" alt="Article img1" loading="lazy" decoding="async">' in html
    assert 'src="&lt;figure' not in html
    assert '" alt="Cover collage"' not in html
    assert "<h2>1. Dr. Stone</h2>" in html


def test_safe_script_json_escapes_html_breakout_characters():
    encoded = ssr_renderer._safe_script_json({"title": "</script><script>alert(1)</script>"})

    assert "</script>" not in encoded
    assert "<script>" not in encoded
    assert "\\u003c/script\\u003e" in encoded


def test_render_post_page_returns_explicit_404_html_when_article_is_missing(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: "<html><head><title>Old</title><!-- SSR_META --></head><body><div id=\"root\"></div><!-- SSR_CONTENT --></body></html>",
    )
    monkeypatch.setattr(ssr_renderer, "_get_cached_post", lambda key: None)
    monkeypatch.setattr(ssr_renderer, "_set_cached_post", lambda key, html: None)
    monkeypatch.setattr(ssr_renderer, "get_article", lambda slug, track_view=False: None)

    html = ssr_renderer.render_post_page("missing-slug", "zh")

    assert html is not None
    assert "404 Not Found" in html
    assert "noindex, nofollow" in html
    assert "missing-slug" in html


def test_render_post_page_non_indexable_locale_has_no_canonical_or_hreflang(monkeypatch):
    monkeypatch.setattr(
        ssr_renderer,
        "_get_html_template",
        lambda: '<html lang="zh-CN"><head><title>Old</title><!-- SSR_META --></head><body><!-- SSR_CONTENT --></body></html>',
    )
    monkeypatch.setattr(ssr_renderer, "_get_cached_post", lambda key: None)
    monkeypatch.setattr(ssr_renderer, "_set_cached_post", lambda key, html: None)

    article = {
        "slug": "sample-slug",
        "title": "中文标题",
        "excerpt": "中文摘要。" * 20,
        "content": "<p>" + ("中文正文内容。" * 220) + "</p>",
        "coverImage": "/uploads/cover.png",
        "date": "2026-06-07",
        "author": "AnimePulse",
        "translations": {
            "en": {
                "title": "English title",
                "meta_description": "English summary. " * 12,
                "html_content": "<p>" + ("English body. " * 80) + "</p>",
            }
        },
    }

    html = ssr_renderer.render_post_page(
        "sample-slug",
        "en",
        article=article,
        locale_state={
            "availableLangs": ["en", "zh"],
            "indexableLangs": [],
            "canonicalLang": "en",
        },
    )

    assert 'name="robots" content="noindex, follow"' in html
    assert 'rel="canonical"' not in html
    assert 'rel="alternate"' not in html
    assert '<html lang="en">' in html
