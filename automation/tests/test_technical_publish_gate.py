"""Objective publication constraints, deliberately independent of editorial quality."""

import copy
import importlib
import json
from datetime import datetime, timezone

import pytest
from PIL import Image


def check(article, **kwargs):
    try:
        module = importlib.import_module("technical_publish_gate")
    except ModuleNotFoundError:
        pytest.fail("objective technical publication gate is not implemented")
    return module.check_publish_eligibility(article, **kwargs)


@pytest.fixture
def media_root(tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    # A tiny, dark, decodable image is technically usable; aesthetic thresholds
    # and minimum dimensions/bytes belong outside this gate.
    Image.new("RGB", (2, 2), "black").save(uploads / "valid.png")
    return uploads


@pytest.fixture
def article():
    return {
        "slug": "short-news",
        "title": "A new screening",
        "content": '<p>Tickets open today.</p><img src="/uploads/valid.png">',
        "cover_image": "/uploads/valid.png",
        "translations": {
            "en": {"title": "A new screening", "html_content": "<p>Tickets open today.</p>",
                   "meta_description": "Ticket sales are open."},
            "zh": {"title": "新场次", "html_content": "<p>门票今日开售。</p>",
                   "meta_description": "门票已经开售。"},
        },
    }


def assert_blockers(article, media_root, *codes, **kwargs):
    result = check(article, media_root=media_root, **kwargs)
    assert result == {"eligible": not codes, "blockers": list(codes)}


def test_short_complete_news_is_eligible(article, media_root):
    assert_blockers(article, media_root)


def _november_clock():
    return datetime(2026, 11, 12, 13, tzinfo=timezone.utc)


@pytest.mark.parametrize("claim,event_date,publication_date", [
    ("最终话将于2026年9月15日发布。", "2026-09-15", "2026-11-11"),
    ("第49、50集将延期至2026年10月播出。", "2026-10", "2026-11-10"),
    ("本作将于<strong>2026年10月5日</strong>首播。", "2026-10-05", "2026-11-09"),
    ("第二季将于2026年10月2日上线。", "2026-10-02", "2026-11-07"),
    ("新作将于 2026 年 10 月 20 日全球首播。", "2026-10-20", "2026-11-05"),
    ("漫画将于2026年10月15日迎来最终话。", "2026-10-15", "2026-10-29"),
])
def test_elapsed_schedule_cannot_be_published_as_upcoming(
    article, media_root, claim, event_date, publication_date,
):
    article["translations"]["zh"]["html_content"] = f"<p>{claim}</p>"
    result = check(article, media_root=media_root, now=lambda: datetime.fromisoformat(
        publication_date + "T13:00:00+00:00",
    ))
    assert result["eligible"] is False
    assert result["blockers"] == ["past_event_as_upcoming"]
    assert result["date_findings"][0]["event_date"] == event_date
    assert result["date_findings"][0]["locale"] == "zh"


def test_missing_year_requests_verification_without_assuming_current_year(article, media_root):
    article["translations"]["zh"]["title"] = "第12卷将于10月16日发售"
    result = check(article, media_root=media_root, now=_november_clock)
    assert result["eligible"] and result["blockers"] == []
    assert result["date_findings"][0]["kind"] == "verify_event_year"
    assert result["date_findings"][0]["event_date"] == "10-16"


@pytest.mark.parametrize("html_content", [
    "<p>第二季将于2027年1月10日开播。</p>",
    "<p>该作已于2026年10月5日开播。</p>",
    "<p>原公告称将于2026年10月5日开播，随后延期。</p>",
    "<blockquote>本作将于2026年10月5日播出。</blockquote><p>这是早期公告的原话。</p>",
    "<p>当时的报道写道：“将于2026年10月5日播出。”</p>",
    "<p>新作将于2026年11月12日首播。</p>",
    "<p>将在2026年10月到12月之间分批上线。</p>",
    "<p>本作将于2026年11月播出，日期待定。</p>",
    "<p>早先原定于2026年10月5日开播，目前仍待官方公布新日期。</p>",
    "<p>该作将于2026年10月5日开播吗？</p>",
])
def test_time_gate_does_not_block_historical_quotes_or_valid_previews(
    article, media_root, html_content,
):
    article["translations"]["zh"]["html_content"] = html_content
    assert_blockers(article, media_root, now=_november_clock)


def test_english_headline_conflict_reaches_reviewer(article, media_root):
    from agent_prompts import build_quality_judge_prompt

    article["translations"]["en"]["title"] = "Season 2 will premiere on October 20, 2026"
    result = check(article, media_root=media_root, now=_november_clock)
    assert result["blockers"] == ["past_event_as_upcoming"]
    assert result["date_findings"][0]["field"] == "title"
    review = json.loads(build_quality_judge_prompt(article, {}, [], technical_eligibility=result))
    assert review["technical_eligibility"]["date_findings"] == result["date_findings"]


def test_historical_attribution_is_preserved_with_dotted_title(article, media_root):
    article["translations"]["en"]["html_content"] = (
        "<p>The original announcement said Dr. Stone will premiere on October 20, 2026. "
        "It was later delayed.</p>"
    )
    assert_blockers(article, media_root, now=_november_clock)


def test_missing_locale_and_script_have_only_objective_blockers(article, media_root):
    del article["translations"]["zh"]
    article["content"] += "<script>alert(1)</script>"
    assert_blockers(article, media_root, "missing_required_locale", "unsafe_html")


@pytest.mark.parametrize("field,value", [
    ("slug", None), ("slug", ""), ("slug", "../news"), ("slug", "bad slug"),
    ("title", []), ("title", " "), ("content", {}), ("content", ""),
])
def test_invalid_root_fields(article, media_root, field, value):
    article[field] = value
    assert_blockers(article, media_root, "invalid_article_fields")


@pytest.mark.parametrize("value", [None, [], "bad", 1])
def test_article_must_be_mapping(value, media_root):
    assert_blockers(value, media_root, "invalid_article_fields")


@pytest.mark.parametrize("field,value", [
    ("title", ""), ("title", False), ("html_content", []),
    ("html_content", " "), ("meta_description", {}), ("meta_description", ""),
])
def test_required_locale_fields(article, media_root, field, value):
    article["translations"]["zh"][field] = value
    assert_blockers(article, media_root, "missing_required_locale")


@pytest.mark.parametrize("translations", [None, [], {"en": []}, {"zh": "invalid"}])
def test_malformed_locale_container(article, media_root, translations):
    article["translations"] = translations
    assert_blockers(article, media_root, "missing_required_locale")


@pytest.mark.parametrize("body_key", ["content", "body", "htmlContent"])
def test_actual_camel_case_and_body_aliases(article, media_root, body_key):
    article["coverImage"] = article.pop("cover_image")
    article["metaDescription"] = "Ticket sales are open."
    for locale in article["translations"].values():
        locale[body_key] = locale.pop("html_content")
        locale["metaDescription"] = locale.pop("meta_description")
    assert_blockers(article, media_root)


@pytest.mark.parametrize("marker", [
    "AI生成失败", "AI generated failed", "GENERATION FAILED",
    "name 'wait_sec' is not defined", "已重试3次",
    "AI&amp;#32;generated&amp;#32;failed",
])
def test_known_ai_failure_markers(article, media_root, marker):
    article["translations"]["en"]["html_content"] = "<p>" + marker + "</p>"
    assert_blockers(article, media_root, "ai_failure_marker")


@pytest.mark.parametrize("placeholder", [
    "[IMAGE_img1]", "[TRAILER]", "[PLACEHOLDER]", "[TODO]",
    "&amp;#91;IMAGE_img2&amp;#93;", "{{PLACEHOLDER}}",
])
def test_unresolved_explicit_placeholders(article, media_root, placeholder):
    article["content"] += placeholder
    assert_blockers(article, media_root, "unresolved_placeholder")


@pytest.mark.parametrize("html", [
    "<script>alert(1)</script>", "<style>p{display:none}</style>",
    "<object></object>", "<embed src='https://example.com/a'>", "<form></form>",
    "<p onmouseover='alert(1)'>News</p>", "<svg onload='alert(1)'></svg>",
    '<a href="javascript:alert(1)">click</a>', '<a href="data:text/html,attack">click</a>',
    '<a href="java&amp;#x73;cript:alert(1)">click</a>',
    '<a href="java&#10;script:alert(1)">click</a>',
    '<iframe src="https://evil.example/embed/AbCdEf12345"></iframe>',
    '<iframe src="https://www.youtube-nocookie.com.evil.example/embed/AbCdEf12345"></iframe>',
    '<iframe src="https://www.youtube-nocookie.com/watch?v=AbCdEf12345"></iframe>',
    '<iframe src="http://www.youtube-nocookie.com/embed/AbCdEf12345"></iframe>',
    '<iframe srcdoc="<p>attack</p>" src="https://www.youtube-nocookie.com/embed/AbCdEf12345"></iframe>',
])
def test_unsafe_html(article, media_root, html):
    article["content"] += html
    assert_blockers(article, media_root, "unsafe_html")


def test_safe_generator_trailer_embed_is_allowed(article, media_root):
    article["content"] += (
        '<iframe src="https://www.youtube-nocookie.com/embed/AbCdEf12345" '
        'title="Trailer" frameborder="0" allow="accelerometer; autoplay; encrypted-media; '
        'gyroscope; picture-in-picture" allowfullscreen loading="lazy"></iframe>'
    )
    assert_blockers(article, media_root)


@pytest.mark.parametrize("url", [
    "", "javascript:alert(1)", "data:text/html,hi", "/relative/path",
    "https://user:password@example.com/a", "https://127.0.0.1/a",
    "http://[::1]/a", "https://10.1.2.3/a", "https://169.254.169.254/a",
    "https://localhost/a", "https://example.com/\nattack", "https://example.com/\x7f",
    "https://example.com:bad/a", "https:///missing-host", "https://example.com/%0aattack",
])
def test_invalid_claim_evidence_url(article, media_root, url):
    article["claim_evidence"] = [{"status": "confirmed", "evidence": url}]
    assert_blockers(article, media_root, "invalid_source_url")


@pytest.mark.parametrize("evidence", [None, {}, "https://example.com", [None], [{"evidence": []}]])
def test_malformed_claim_evidence(article, media_root, evidence):
    article["claim_evidence"] = evidence
    assert_blockers(article, media_root, "invalid_source_url")


def test_unconfirmed_empty_evidence_and_arbitrary_public_domains_are_allowed(article, media_root):
    article["claim_evidence"] = [
        {"status": "unconfirmed", "evidence": ""},
        {"status": "confirmed", "evidence": "https://unfamiliar-public.example/news"},
    ]
    assert_blockers(article, media_root)


def test_no_word_count_fact_keyword_source_count_or_quality_score_policy(article, media_root):
    article["content"] = "<p>Hello.</p>"
    article["quality_score"] = 0
    article["require_source"] = True
    article["claim_evidence"] = []
    article["needs_editor_review"] = True
    assert_blockers(article, media_root)


@pytest.mark.parametrize("cover", [
    None, "", [], "/uploads/missing.png", "/uploads/empty.png", "/uploads/broken.png",
    "/uploads/", "/uploads/../outside.png", "/uploads/%2e%2e/outside.png",
    "/uploads/sub/../../outside.png", "/uploads/..\\outside.png",
    "https://images.example/cover.png", "data:image/png;base64,AAAA",
])
def test_media_is_validated_instead_of_trusting_url_shape(article, media_root, cover):
    (media_root / "empty.png").touch()
    (media_root / "broken.png").write_bytes(b"not a PNG")
    Image.new("RGB", (2, 2)).save(media_root.parent / "outside.png")
    article["cover_image"] = cover
    assert_blockers(article, media_root, "invalid_media")


@pytest.mark.parametrize("src", ["", "/uploads/missing.png", "https://images.example/a.png"])
def test_inline_images_are_validated(article, media_root, src):
    article["translations"]["zh"]["html_content"] += '<img src="' + src + '">'
    assert_blockers(article, media_root, "invalid_media")


@pytest.mark.parametrize("img", ["<img>", '<img src="javascript:alert(1)">', '<img src="data:image/png,hi">'])
def test_empty_or_dangerous_img_sources_are_rejected(article, media_root, img):
    article["content"] = "<p>News.</p>" + img
    result = check(article, media_root=media_root)
    assert not result["eligible"]
    assert "invalid_media" in result["blockers"]


def test_trusted_injected_media_validator_can_confirm_remote_media(article, media_root):
    remote = "https://images.example/confirmed.png"
    article["cover_image"] = remote
    article["content"] = '<p>News.</p><img src="' + remote + '">'
    calls = []

    def validator(url):
        calls.append(url)
        return url == remote

    assert_blockers(article, media_root, media_validator=validator)
    assert remote in calls


def test_validator_failure_fails_closed(article, media_root):
    article["cover_image"] = "https://images.example/a.png"

    def validator(_url):
        raise OSError("unavailable")

    assert_blockers(article, media_root, "invalid_media", media_validator=validator)


def test_checker_does_not_mutate_article(article, media_root):
    before = copy.deepcopy(article)
    assert_blockers(article, media_root)
    assert article == before


@pytest.mark.parametrize("html", [
    '<p style="background:url(javascript:alert(1))">News.</p>',
    '<p style="background:url(data:text/html,attack)">News.</p>',
    '<![unknown[attack]]>',
])
def test_unsafe_css_or_malformed_html_fails_closed(article, media_root, html):
    article["content"] += html
    assert_blockers(article, media_root, "unsafe_html")


def test_percent_encoded_spaces_are_legal_in_public_source_urls(article, media_root):
    article["claim_evidence"] = [{"status": "confirmed", "evidence": "https://example.com/a%20b"}]
    assert_blockers(article, media_root)


def test_inline_srcset_cannot_hide_unconfirmed_remote_images(article, media_root):
    article["content"] += (
        '<img src="/uploads/valid.png" '
        'srcset="/uploads/valid.png 1x, https://images.example/unconfirmed.png 2x">'
    )
    assert_blockers(article, media_root, "invalid_media")


@pytest.mark.parametrize("payload", [
    (
        '<svg><a href="https://example.com"><animate attributeName="href" '
        'values="https://example.com;javascript:alert(1)" dur="1ms" fill="freeze"/>'
        '<text>click</text></a></svg>'
    ),
    '<noscript><p title="</noscript><img src=\'https://images.example/ok.png\' '
    'onload=\'alert(1)\'>">',
])
def test_browser_parser_differential_payloads_are_blocked(article, media_root, payload):
    article["content"] += payload
    assert_blockers(article, media_root, "unsafe_html")


@pytest.mark.parametrize("tag", [
    "svg", "math", "noscript", "template", "head", "title", "meta", "link", "custom-element",
])
def test_unsupported_html_nodes_are_blocked(article, media_root, tag):
    article["content"] += "<" + tag + ">Text</" + tag + ">"
    assert_blockers(article, media_root, "unsafe_html")


@pytest.mark.parametrize("tag", [
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "div", "span", "article", "main",
    "section", "figure", "figcaption", "a", "br", "hr", "ul", "ol", "li", "strong",
    "em", "b", "i", "u", "s", "blockquote", "pre", "code", "table", "thead", "tbody",
    "tfoot", "tr", "td", "th", "caption", "time",
])
def test_supported_article_html_is_not_blocked(article, media_root, tag):
    article["content"] += "<" + tag + ">Text</" + tag + ">"
    assert_blockers(article, media_root)


def test_comment_end_bang_browser_payload_is_blocked(article, media_root):
    article["content"] += (
        '<!-- --!><img src="https://images.example/ok.png" onload="alert(1)"><!-- -->'
    )
    result = check(article, media_root=media_root)
    assert not result['eligible'] and 'unsafe_html' in result['blockers']


@pytest.mark.parametrize("markup", [
    "<!-- harmless comment -->", "<!-- unfinished comment", "<!DOCTYPE html>",
    "<![CDATA[text]]>", "<?processing instruction?>",
])
def test_comments_declarations_and_processing_instructions_are_rejected(article, media_root, markup):
    article["content"] += markup
    assert_blockers(article, media_root, "unsafe_html")


@pytest.mark.parametrize("literal", [
    "&lt;p&gt;Literal paragraph tag&lt;/p&gt;", "&lt;script&gt;sample&lt;/script&gt;",
    '&lt;img src="https://images.example/literal.png" onload="sample"&gt;',
    "&lt;!-- literal comment --&gt;", "&lt;!DOCTYPE html&gt;", "&lt;?instruction?&gt;",
    "&amp;lt;script&amp;gt;sample&amp;lt;/script&amp;gt;",
])
def test_escaped_literal_markup_stays_text(article, media_root, literal):
    from ssr_renderer import _clean_article_content

    # Neither SSR's sanitizer nor the client renderer promotes character
    # references to markup: eligibility must use that same input boundary.
    article["content"] = "<p>Literal example: " + literal + "</p>"
    assert literal.replace('"', "&quot;") in _clean_article_content(article["content"])
    assert_blockers(article, media_root)


@pytest.mark.parametrize("field", ["title", "meta_description", "metaDescription"])
def test_root_display_text_is_not_interpreted_as_html(article, media_root, field):
    article[field] = 'Series <Special> Premiere <img src="literal.png">'
    assert_blockers(article, media_root)


@pytest.mark.parametrize("field", ["title", "meta_description", "metaDescription"])
def test_locale_display_text_is_not_interpreted_as_html(article, media_root, field):
    for locale in article["translations"].values():
        locale[field] = "Series <Special> Premiere"
    assert_blockers(article, media_root)


@pytest.mark.parametrize("location,blocker", [
    ("root", "invalid_article_fields"), ("en", "missing_required_locale"),
    ("zh", "missing_required_locale"),
])
@pytest.mark.parametrize("body", ["<p> </p>", "<p>&nbsp;&#32;\n</p>", "<div><br><hr></div>"])
def test_required_bodies_need_nonempty_visible_text(article, media_root, location, blocker, body):
    if location == "root":
        article["content"] = body
    else:
        article["translations"][location]["html_content"] = body
    assert_blockers(article, media_root, blocker)


@pytest.mark.parametrize("body", ["<p>&amp;</p>", "<p>&lt;p&gt;</p>", "<p>&#x65B0;</p>", "<p>A</p>"])
def test_one_visible_character_or_entity_is_enough(article, media_root, body):
    article["content"] = body
    for locale in article["translations"].values():
        locale["html_content"] = body
    assert_blockers(article, media_root)


@pytest.mark.parametrize("field,marker,blocker", [
    ("title", "GENERATION FAILED", "ai_failure_marker"),
    ("meta_description", "AI&amp;#32;generated&amp;#32;failed", "ai_failure_marker"),
    ("metaDescription", "[IMAGE_img1]", "unresolved_placeholder"),
])
def test_plain_display_text_still_checks_failure_and_placeholders(article, media_root, field, marker, blocker):
    article[field] = marker
    assert_blockers(article, media_root, blocker)
