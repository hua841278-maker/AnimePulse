from article_locale_policy import article_locale_state


def _article():
    return {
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
            },
            "ja": {
                "title": "日本語タイトル",
                "html_content": "<p>" + ("日本語本文。" * 120) + "</p>",
            },
        },
    }


def test_locale_state_uses_real_available_and_indexable_translations():
    state = article_locale_state(_article())

    assert state["availableLangs"] == ["en", "zh", "ja"]
    assert state["indexableLangs"] == ["en", "zh"]
    assert state["canonicalLang"] == "en"


def test_unreviewed_ja_is_available_but_not_indexable():
    state = article_locale_state(_article())

    assert state["availableLangs"] == ["en", "zh", "ja"]
    assert state["indexableLangs"] == ["en", "zh"]
    assert state["canonicalLang"] == "en"


def test_reviewed_ja_becomes_indexable():
    article = _article()
    article["translations"]["ja"]["seo_reviewed"] = True

    state = article_locale_state(article)

    assert state["indexableLangs"] == ["en", "zh", "ja"]


def test_string_or_truthy_review_values_do_not_unlock_indexing():
    article = _article()
    article["translations"]["ja"]["seo_reviewed"] = "true"

    assert "ja" not in article_locale_state(article)["indexableLangs"]


def _article_with_ko():
    article = _article()
    article["translations"]["ko"] = {
        "title": "Korean title",
        "html_content": "<p>" + ("Korean article body. " * 80) + "</p>",
    }
    return article


def test_unreviewed_ko_is_available_but_not_indexable():
    state = article_locale_state(_article_with_ko())

    assert "ko" in state["availableLangs"]
    assert "ko" not in state["indexableLangs"]


def test_reviewed_ko_becomes_indexable():
    article = _article_with_ko()
    article["translations"]["ko"]["seo_reviewed"] = True

    assert "ko" in article_locale_state(article)["indexableLangs"]


def test_non_boolean_ko_review_values_do_not_unlock_indexing():
    for review_value in (1, "1", "yes"):
        article = _article_with_ko()
        article["translations"]["ko"]["seo_reviewed"] = review_value

        assert "ko" not in article_locale_state(article)["indexableLangs"]


def test_missing_translation_is_not_available_or_indexable():
    article = _article()
    article["translations"].pop("ja")

    state = article_locale_state(article)

    assert "ja" not in state["availableLangs"]
    assert "ja" not in state["indexableLangs"]


def test_generation_failure_blocks_all_indexable_languages():
    article = _article()
    article["content"] += " AI generated failed "

    assert article_locale_state(article)["indexableLangs"] == []


def test_no_real_body_has_no_canonical_language():
    article = _article()
    article["content"] = ""
    article["translations"] = {}

    assert article_locale_state(article)["canonicalLang"] is None
