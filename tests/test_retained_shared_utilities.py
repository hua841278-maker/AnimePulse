"""Shared regressions migrated from retired business-module test files."""
from pathlib import Path
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "automation"))
import generation_policy as policy


def _article(slug, title, content, cover="/uploads/cover.webp", source=True, date="2026-06-20"):
    source_html = (
        '<p class="article-source"><a href="https://example.com/source">Source</a></p>'
        if source
        else ""
    )
    return {
        "slug": slug,
        "title": title,
        "content": content,
        "excerpt": content[:180],
        "metaDescription": content[:180],
        "coverImage": cover,
        "date": date,
        "require_source": True,
        "translations": {
            "en": {
                "title": title,
                "meta_description": content[:150],
                "html_content": f"<p>{content}</p>{source_html}",
            },
            "zh": {
                "title": title,
                "meta_description": content[:150],
                "html_content": f"<p>{content}</p>{source_html}",
            },
        },
    }


def test_event_match_finds_same_news_event_with_different_wording():
    existing = [
        _article(
            "zenless-zone-zero-steam-release-season-3-update",
            "Zenless Zone Zero Steam Release Date Confirmed for June 17 Alongside Massive Season 3 Update",
            "Confirmed release report.",
            date="2026-06-07",
        )
    ]
    candidate = _article(
        "zenless-zone-zero-3-0-launch-roscaelifer-steam-release",
        "Zenless Zone Zero 3.0 Launches June 17: New Sky Island Roscaelifer and Steam Release",
        "A second report about the same launch.",
        date="2026-06-07",
    )

    match = policy.find_existing_event_match(candidate, existing)

    assert match is not None
    assert match["slug"] == "zenless-zone-zero-steam-release-season-3-update"
    assert match["confidence"] >= 0.7


def test_event_match_normalizes_development_and_announcement_wording():
    existing = [
        _article(
            "kikis-delivery-service-live-action-bbc-kadokawa",
            "Kiki's Delivery Service Live-Action TV Series in Development at BBC Studios and Kadokawa",
            "Development report.",
            date="2026-06-16",
        )
    ]
    candidate = _article(
        "live-action-kikis-delivery-service-show-in-development",
        "Live-Action Kiki's Delivery Service TV Series Announced: 10 Episodes, BBC and Kadokawa Collaboration",
        "Announcement report.",
        date="2026-06-16",
    )

    match = policy.find_existing_event_match(candidate, existing)

    assert match is not None
    assert match["slug"] == "kikis-delivery-service-live-action-bbc-kadokawa"


def test_event_match_does_not_merge_different_updates_for_same_series():
    existing = [
        _article(
            "frieren-season-2-release-date",
            "Frieren Season 2 Release Date Confirmed for January 2027",
            "Release date report.",
            date="2026-06-01",
        )
    ]
    candidate = _article(
        "frieren-season-2-episode-11-preview",
        "Frieren Season 2 Episode 11 Preview Images and Synopsis",
        "Episode preview report.",
        date="2027-03-10",
    )

    assert policy.find_existing_event_match(candidate, existing) is None


def test_event_match_keeps_different_season_numbers_separate():
    existing = [
        _article(
            "frieren-season-2-trailer",
            "Frieren Season 2 Trailer Reveals Main Cast",
            "Season two trailer report.",
            date="2026-06-20",
        )
    ]
    candidate = _article(
        "frieren-season-3-trailer",
        "Frieren Season 3 Trailer Reveals Main Cast",
        "Season three trailer report.",
        date="2026-06-20",
    )

    assert policy.find_existing_event_match(candidate, existing) is None


def test_get_article_only_returns_published(monkeypatch):
    import publisher

    calls = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query, params=None):
            calls.append(query)

        def fetchone(self):
            return None

    class Conn:
        def cursor(self):
            return Cursor()

    monkeypatch.setattr(publisher, "get_connection", lambda: Conn())
    monkeypatch.setattr(publisher, "release_connection", lambda conn: None)

    assert publisher.get_article("hidden-article", track_view=False) is None
    assert "status = 'published'" in calls[0]


def test_prepare_article_update_target_reuses_existing_slug_and_date():
    import publisher

    generated = {
        "slug": "zenless-zone-zero-3-0-launch",
        "date": "2026-06-28",
        "title": "New generated article",
    }
    match = {
        "slug": "zenless-zone-zero-steam-release-season-3-update",
        "date": "2026-06-07",
        "confidence": 0.82,
    }

    prepared = publisher.prepare_article_update_target(generated, match)

    assert prepared["slug"] == "zenless-zone-zero-steam-release-season-3-update"
    assert prepared["date"] == "2026-06-07"
    assert prepared["event_update"]["confidence"] == 0.82


@pytest.mark.parametrize(
    ("title", "category", "expected"),
    [
        ("New Fantasy Manga Gets TV Anime Adaptation", "新闻资讯", "announcement"),
        ("Frieren Season 2 Trailer Reveals Cast and Staff", "新番速报", "trailer_cast"),
        ("Anime X Premieres July 6 on Crunchyroll", "新番速报", "release_streaming"),
        ("Dragon Ball S.H. Figuarts Gohan Figure Price Revealed", "新闻资讯", "merchandise"),
        ("Episode 11 Preview Images and Synopsis", "影视情报", "episode_preview"),
        ("Why Frieren Changed Modern Fantasy Anime", "动漫评测", "review_analysis"),
        ("Top 10 Anime Openings Ranked", "排行榜", "ranking"),
        ("Studio Announces a New Production Update", "行业动态", "update"),
    ],
)
def test_article_archetype_router_selects_one_relevant_shape(title, category, expected):
    assert policy.select_article_archetype(title, category, title) == expected
