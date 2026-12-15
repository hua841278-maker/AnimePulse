import json
import re
from html import escape as html_escape

import pytest
import ssr_renderer


def _install_home_template(monkeypatch, tmp_path):
    html_path = tmp_path / "index.html"
    html_path.write_text(
        '<html><head><!-- SSR_META --></head><body><div id="root"></div><!-- SSR_CONTENT --></body></html>',
        encoding="utf-8",
    )
    monkeypatch.setattr(ssr_renderer, "INDEX_HTML_PATH", str(html_path))
    return html_path


def test_home_ssr_injects_initial_article_summaries(monkeypatch, tmp_path):
    _install_home_template(monkeypatch, tmp_path)
    monkeypatch.setattr(
        ssr_renderer,
        "load_article_summaries",
        lambda: [{
            "slug": "fast-home",
            "title": "Fast home",
            "excerpt": "Visible before the articles API returns.",
            "availableLangs": ["en"],
            "canonicalLang": "en",
            "content": "this must not be shipped",
        }],
        raising=False,
    )

    html = ssr_renderer.render_home_page("zh")
    match = re.search(r"window\.__ANIMEPULSE_INITIAL_ARTICLES__ = (.*?);</script>", html)

    assert match
    payload = json.loads(match.group(1))
    assert payload == [{
        "slug": "fast-home",
        "title": "Fast home",
        "excerpt": "Visible before the articles API returns.",
        "availableLangs": ["en"],
        "canonicalLang": "en",
    }]
    assert "this must not be shipped" not in html


@pytest.mark.parametrize(
    ("lang", "h1", "latest_heading", "title_text", "description_text"),
    [
        (
            "en",
            "Verified Anime Release Dates & Watch Guides",
            "Latest anime release updates",
            "Verified Anime Release Dates &amp; Watch Guides | AnimePulse",
            "release dates, streaming platforms, verified sources",
        ),
        (
            "zh",
            "可核验的动漫播出与观看指南",
            "最新动漫播出更新",
            "动漫播出时间与观看指南｜AnimePulse",
            "通过 AnimePulse 查询动漫播出时间、播放平台、集数更新和来源核验信息",
        ),
        (
            "ja",
            "検証済みアニメ放送日と視聴ガイド",
            "最新アニメ放送日・配信情報",
            "検証済みアニメ放送日と視聴ガイド｜AnimePulse",
            "AnimePulseでは、アニメの放送日、配信プラットフォーム",
        ),
        (
            "ko",
            "검증된 애니 방영일 및 시청 가이드",
            "최신 애니 방영일 및 스트리밍 업데이트",
            "검증된 애니 방영일 및 시청 가이드 | AnimePulse",
            "AnimePulse에서는 애니메이션 방영일, 스트리밍 플랫폼",
        ),
    ],
)
def test_home_ssr_localizes_website_metadata(
    monkeypatch,
    tmp_path,
    lang,
    h1,
    latest_heading,
    title_text,
    description_text,
):
    _install_home_template(monkeypatch, tmp_path)
    html = ssr_renderer.render_home_page(lang, articles=[])

    assert html.lower().count("<h1") == 1
    assert f"<h1>{html_escape(h1)}</h1>" in html
    assert f"<h2>{latest_heading}</h2>" in html
    assert f'property="og:title" content="{title_text}"' in html
    assert description_text in html
    assert 'property="og:type" content="website"' in html
    compact_html = html.replace(" ", "")
    assert compact_html.count('"@type":"WebSite"') == 1
    assert f'"inLanguage":"{lang}"' in compact_html
    assert f'"target":"https://example.com/{lang}/search?q={{search_term_string}}"' in compact_html
