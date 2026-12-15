from collections.abc import Mapping

from article_locale_policy import LANG_PRIORITY, indexable_article_langs


ANIME_ROUTE_LANGS = LANG_PRIORITY


SECTION_DEFINITIONS = (
    ("news", "daily", "0.9"),
    ("anime", "daily", "0.9"),
    ("anime-news", "daily", "0.9"),
    ("reviews", "weekly", "0.8"),
    ("rankings", "daily", "0.8"),
    ("guide", "weekly", "0.7"),
)

SECTION_CATEGORY_ALIASES = {
    "news": {
        "新闻",
        "新闻资讯",
        "Anime News",
        "Release Dates",
        "Events",
        "People",
        "Animation",
        "Just for Fun",
    },
    "anime": {"Anime"},
    "anime-news": {"新番速报", "Anime News", "Release Dates"},
    "reviews": {"评测", "影视情报", "Live-Action"},
    "rankings": {"排行榜", "排行", "Rankings"},
    "guide": {
        "指南",
        "行业动态",
        "Industry",
        "Music",
        "Merch",
        "Events",
        "People",
    },
}


def filter_section_articles(articles, section_slug):
    aliases = SECTION_CATEGORY_ALIASES.get(section_slug, set())
    return [
        article
        for article in (articles or [])
        if isinstance(article, Mapping)
        and str(article.get("category") or "").strip() in aliases
    ]


def _article_langs(article):
    existing = article.get("indexableLangs")
    if isinstance(existing, list):
        return existing
    return indexable_article_langs(article)


def indexable_section_langs(articles):
    result = {slug: set() for slug in SECTION_CATEGORY_ALIASES}
    for slug in result:
        for article in filter_section_articles(articles, slug):
            result[slug].update(_article_langs(article))
    return {
        slug: [lang for lang in LANG_PRIORITY if lang in langs]
        for slug, langs in result.items()
    }
