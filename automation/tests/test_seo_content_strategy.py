from generation_policy import (
    ensure_content_quality_blocks,
    ensure_article_media_plan,
    get_seo_content_strategy,
    normalize_article_category,
    select_article_keywords,
)
from generation_policy import build_sentence_safe_summary
from scrape_news import auto_classify


def test_news_strategy_is_not_too_short():
    strategy = get_seo_content_strategy("新闻资讯")

    assert "900 - 1300" in strategy["word_count"]
    assert "FAQ" in strategy["tier"]


def test_ranking_strategy_uses_deep_content_tier():
    strategy = get_seo_content_strategy("排行榜")

    assert "1800 - 3000" in strategy["word_count"]
    assert "每个条目都有独立理由" in strategy["tier"]


def test_merchandise_title_does_not_become_classic_anime():
    title = "龙珠手办炸裂情报：SHF少年孙悟饭首曝，定价49美元"

    assert normalize_article_category("经典老番", title) == "新闻资讯"
    assert auto_classify(title) == "新闻资讯"


def test_media_plan_adds_inline_image_from_scraped_extra():
    translations = {
        "zh": {
            "html_content": '<p class="lead">PV released.</p><h2>Cast details</h2><p>More details.</p>'
        },
        "en": {
            "html_content": '<p class="lead">PV released.</p><h2>Cast details</h2><p>More details.</p>'
        },
    }

    inline_images, trailer_keyword = ensure_article_media_plan(
        category="新番速报",
        title="New Anime PV Reveals Main Cast",
        text_content="The official PV and trailer revealed cast details.",
        inline_images=[],
        translations=translations,
        scraped_extra=["/uploads/source-extra.jpg"],
        trailer_keyword="",
    )

    assert inline_images[0]["id"] == "img1"
    assert trailer_keyword == "New Anime PV Reveals Main Cast official trailer PV"
    assert "[IMAGE_img1]" in translations["zh"]["html_content"]
    assert "[IMAGE_img1]" in translations["en"]["html_content"]


def test_media_plan_does_not_duplicate_existing_placeholder():
    translations = {
        "zh": {"html_content": "<p>Intro</p>[IMAGE_img1]<h2>More</h2><p>Body</p>"},
    }

    inline_images, trailer_keyword = ensure_article_media_plan(
        category="新闻资讯",
        title="Figure Price Announced",
        text_content="A figure price was announced.",
        inline_images=[{"id": "img1", "prompt": "figure product shot"}],
        translations=translations,
        scraped_extra=["/uploads/source-extra.jpg"],
        trailer_keyword="",
    )

    assert len(inline_images) == 1
    assert trailer_keyword == ""
    assert translations["zh"]["html_content"].count("[IMAGE_img1]") == 1


def test_media_plan_adds_placeholder_to_each_missing_translation():
    translations = {
        "zh": {"html_content": "<p>Intro</p>[IMAGE_img1]<h2>More</h2><p>Body</p>"},
        "en": {"html_content": "<p>Intro</p><h2>More</h2><p>Body</p>"},
    }

    ensure_article_media_plan(
        category="新闻资讯",
        title="Trailer Visual Released",
        text_content="Trailer visual released.",
        inline_images=[{"id": "img1", "prompt": "key visual"}],
        translations=translations,
        scraped_extra=[],
        trailer_keyword="Trailer Visual Released official trailer",
    )

    assert translations["zh"]["html_content"].count("[IMAGE_img1]") == 1
    assert translations["en"]["html_content"].count("[IMAGE_img1]") == 1


def test_select_article_keywords_merges_scraped_and_ai_keywords():
    keywords = select_article_keywords(
        scraped_keywords=["Dragon Ball figure", "SHF"],
        ai_keywords=["SHF", "Son Gohan figure", "", "Dragon Ball figure"],
        title="Dragon Ball SHF Son Gohan Figure Revealed",
        category="新闻资讯",
    )

    assert keywords[:3] == ["Dragon Ball figure", "SHF", "Son Gohan figure"]
    assert len(keywords) == len(set(keywords))


def test_select_article_keywords_falls_back_to_title_terms():
    keywords = select_article_keywords(
        scraped_keywords=[],
        ai_keywords=[],
        title="Frieren Season 2 Trailer Release Date",
        category="新番速报",
    )

    assert "Frieren" in keywords
    assert "Trailer" in keywords


def test_content_quality_blocks_preserve_archetype_specific_structure():
    translations = {
        "zh": {
            "title": "7月新番公布主视觉图",
            "html_content": '<p class="lead">动画公开主视觉图并确认开播时间。</p><h2>核心情报</h2><p>官方公布了新的视觉图。</p>',
        },
        "en": {
            "title": "July Anime Reveals Main Visual",
            "html_content": '<p class="lead">The anime revealed a new main visual.</p><h2>Key News</h2><p>The official team shared new details.</p>',
        },
    }

    ensure_content_quality_blocks(
        translations=translations,
        category="新番速报",
        title="7月新番公布主视觉图",
        date="2026-06-07",
        keywords=["July anime", "main visual"],
    )

    zh_html = translations["zh"]["html_content"]
    en_html = translations["en"]["html_content"]

    assert zh_html == '<p class="lead">动画公开主视觉图并确认开播时间。</p><h2>核心情报</h2><p>官方公布了新的视觉图。</p>'
    assert en_html == '<p class="lead">The anime revealed a new main visual.</p><h2>Key News</h2><p>The official team shared new details.</p>'
    assert "seo-answer-block" not in zh_html
    assert "fact-list" not in zh_html
    assert "FAQ" not in en_html


def test_content_quality_summary_stops_at_sentence_boundary():
    complete_sentence = (
        "\u300a\u732b\u4e0e\u9f99\u300b\u57fa\u7840\u653e\u9001\u60c5\u62a5\uff08\u901f\u89c8\u7248\uff09"
        "\u9996\u64ad\u65e5\u671f\u4e3a2025\u5e747\u67084\u65e5\uff0c\u603b\u96c6\u6570\u5c1a\u672a\u516c\u5e03\uff0c"
        "\u770b\u70b9\u805a\u7126\u4e00\u53ea\u732b\u4e0e\u4e00\u6761\u9f99\u5728\u5947\u5e7b\u4e16\u754c\u4e2d\u7ed3\u4e0b\u7f81\u7eca\u7684\u6545\u4e8b\u3002"
    )
    dangling_sentence = "\u867d\u7136\u8be6\u7ec6\u5267\u60c5\u5c1a\u672a\u516c\u5f00\uff0c\u4f46\u4ece\u9884\u544a\u7247\u6765" * 12

    summary = build_sentence_safe_summary(
        complete_sentence + dangling_sentence,
        fallback="\u5143\u63cf\u8ff0",
        limit=220,
    )

    assert summary == complete_sentence
    assert "\u4f46\u4ece\u9884\u544a\u7247\u6765" not in summary
