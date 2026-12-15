from section_index_policy import filter_section_articles, indexable_section_langs


def _article(category, langs):
    return {"category": category, "indexableLangs": langs}


def test_section_aliases_match_real_database_categories():
    articles = [
        _article("新闻资讯", ["en", "zh"]),
        _article("Live-Action", ["en"]),
        _article("行业动态", ["zh"]),
    ]

    assert len(filter_section_articles(articles, "news")) == 1
    assert len(filter_section_articles(articles, "reviews")) == 1
    assert len(filter_section_articles(articles, "guide")) == 1


def test_section_languages_only_include_real_indexable_content():
    result = indexable_section_langs(
        [
            _article("新闻资讯", ["en", "zh"]),
            _article("Live-Action", ["en"]),
        ]
    )

    assert result["news"] == ["en", "zh"]
    assert result["reviews"] == ["en"]
    assert result["guide"] == []
    assert result["rankings"] == []


def test_section_policy_skips_none_and_non_mapping_articles():
    result = indexable_section_langs([None, "not-an-article", _article("新闻资讯", ["en"])])

    assert result["news"] == ["en"]


def test_anime_news_aliases_are_distinct_from_anime_series_section():
    articles = [
        _article("新番速报", ["zh"]),
        _article("Anime News", ["en"]),
        _article("Release Dates", ["en"]),
        _article("Anime", ["en"]),
    ]

    assert len(filter_section_articles(articles, "anime-news")) == 3
    assert len(filter_section_articles(articles, "anime")) == 1
