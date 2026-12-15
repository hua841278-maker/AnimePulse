from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html import unescape
from html.entities import html5
import json
import re
import threading
import time
import timeit

import pytest

import api_server
import publisher
from article_locale_policy import article_locale_state


INDEXING_SUMMARY_KEYS = {
    "slug",
    "title",
    "category",
    "coverImage",
    "status",
    "updatedAt",
    "indexableLangs",
}


def _strong_article():
    return {
        "slug": "bounded-indexing-summary",
        "title": "中文标题",
        "category": "新闻资讯",
        "cover_image": "/uploads/cover.jpg",
        "updated_at": datetime(2026, 7, 28, 12, 34, 56),
        "excerpt": "中文摘要。" * 20,
        "content": "中" * 800,
        "meta_description": "摘" * 70,
        "status": "published",
        "translations": {
            "en": {
                "title": "English title",
                "html_content": "E" * 900,
                "meta_description": "D" * 120,
            },
            "ja": {
                "title": "日本語タイトル",
                "html_content": "日" * 450,
                "meta_description": "",
                "seo_reviewed": True,
            },
            "ko": {
                "title": "한국어 제목",
                "html_content": "한" * 450,
                "meta_description": "",
                "seo_reviewed": True,
            },
        },
    }


def _indexing_summary_row(article, *, failure_marker=False):
    translations = article.get("translations") or {}

    def normalized_policy_text(value, limit):
        without_tags = re.sub(r"<[^>]+>", " ", str(value or ""))
        if "&" not in without_tags:
            return re.sub(r"\s+", " ", without_tags).strip()[:limit]
        invalid_barrier = getattr(
            publisher,
            "HTML_INVALID_NUMERIC_BARRIER",
            "<i>",
        )
        invalid_numeric = getattr(
            publisher,
            "HTML_INVALID_NUMERIC_ENTITY_PATTERN",
            r"(?!)",
        )
        whitespace_entity = getattr(
            publisher,
            "HTML_WHITESPACE_ENTITY_PATTERN",
            r"(?!)",
        )
        numeric_entity = getattr(
            publisher,
            "HTML_NUMERIC_ENTITY_PATTERN",
            r"(?!)",
        )
        source_unit_limit = getattr(
            publisher,
            "HTML_POLICY_SOURCE_UNIT_MAX_LENGTH",
            max(len(f"&{name}") for name in html5) + len(invalid_barrier),
        )
        normalized = re.sub(invalid_numeric, invalid_barrier, without_tags)
        normalized = re.sub(whitespace_entity, " ", normalized)
        normalized = re.sub(numeric_entity, "x", normalized)
        barrier = re.escape(invalid_barrier)
        normalized = re.sub(
            rf"(?:{barrier})*\s+(?:(?:{barrier})+\s+)*(?:{barrier})*",
            " ",
            normalized,
        )
        normalized = re.sub(rf"(?:{barrier})+", invalid_barrier, normalized)
        source_limit = (
            (limit * source_unit_limit) + source_unit_limit - 1
            if limit
            else 0
        )
        return normalized.strip()[:source_limit]

    def policy_translation(lang, body_limit):
        values = translations.get(lang) or {}
        payload = {
            "title": values.get("title"),
            "html_content": normalized_policy_text(
                values.get("html_content")
                or values.get("content")
                or values.get("body")
                or "",
                body_limit,
            ),
            "meta_description": normalized_policy_text(
                values.get("meta_description")
                or values.get("metaDescription")
                or values.get("description")
                or values.get("excerpt")
                or "",
                240,
            ),
        }
        if lang in {"ja", "ko"}:
            payload["seo_reviewed"] = values.get("seo_reviewed")
        return payload

    locale_policy_translations = {
        "en": policy_translation("en", 1600),
        "zh": {
            "title": article.get("title"),
            "html_content": normalized_policy_text(article.get("content"), 2000),
            "meta_description": normalized_policy_text(
                article.get("meta_description")
                or article.get("excerpt")
                or "",
                240,
            ),
        },
        "ja": policy_translation("ja", 1000),
        "ko": policy_translation("ko", 1000),
    }
    return (
        article.get("slug"),
        article.get("title"),
        article.get("category"),
        article.get("cover_image"),
        article.get("updated_at"),
        normalized_policy_text(article.get("content"), 2000),
        normalized_policy_text(
            article.get("meta_description") or article.get("excerpt") or "",
            400,
        ),
        article.get("status"),
        locale_policy_translations,
        failure_marker,
    )


def _install_fake_connection(monkeypatch, *, rows=None, connection_error=None):
    rows = rows if rows is not None else []
    state = {
        "connection_calls": 0,
        "release_calls": 0,
        "queries": [],
    }

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query, params=None):
            state["queries"].append((query, params))

        def fetchall(self):
            return list(rows)

    class Connection:
        def cursor(self):
            return Cursor()

    def get_connection():
        state["connection_calls"] += 1
        if connection_error is not None:
            raise connection_error
        return Connection()

    def release_connection(conn):
        state["release_calls"] += 1

    monkeypatch.setattr(publisher, "get_connection", get_connection)
    monkeypatch.setattr(publisher, "release_connection", release_connection)
    return state


def _clear_indexing_cache_if_available():
    clear_cache = getattr(
        publisher,
        "clear_indexing_article_summaries_cache",
        None,
    )
    if clear_cache is not None:
        clear_cache()


def _article_for_policy_case(case):
    article = deepcopy(_strong_article())
    failure_marker = False
    if case == "en-body-short":
        article["translations"]["en"]["html_content"] = "E" * 799
    elif case == "zh-body-599":
        article["content"] = "中" * 599
    elif case == "zh-body-600":
        article["content"] = "中" * 600
    elif case == "ja-unreviewed":
        article["translations"]["ja"]["seo_reviewed"] = False
    elif case == "ja-reviewed":
        article["translations"]["ja"]["seo_reviewed"] = True
    elif case == "ko-unreviewed":
        article["translations"]["ko"]["seo_reviewed"] = False
    elif case == "ko-reviewed":
        article["translations"]["ko"]["seo_reviewed"] = True
    elif case == "failure-marker-after-policy-cutoff":
        article["content"] = ("中" * 2100) + " AI generated failed"
        failure_marker = True
    else:
        raise AssertionError(f"Unknown policy case: {case}")
    return article, failure_marker


def _entity_article_for_policy_case(case):
    article = deepcopy(_strong_article())
    if case == "zh-numeric-body-599":
        article["content"] = "&#20013;" * 599
    elif case == "zh-numeric-body-600":
        article["content"] = "&#20013;" * 600
    elif case == "en-numeric-body-799":
        article["translations"]["en"]["html_content"] = "&#69;" * 799
    elif case == "en-numeric-body-800":
        article["translations"]["en"]["html_content"] = "&#x45;" * 800
    elif case == "zh-numeric-meta-69":
        article["meta_description"] = "&#25688;" * 69
    elif case == "zh-numeric-meta-70":
        article["meta_description"] = "&#x6458;" * 70
    elif case == "en-numeric-meta-119":
        article["translations"]["en"]["meta_description"] = "&#68;" * 119
    elif case == "en-numeric-meta-120":
        article["translations"]["en"]["meta_description"] = "&#x44;" * 120
    elif case == "whitespace-does-not-add-body-length":
        article["content"] = ("&nbsp;&#32;&#x20;" * 500) + ("中" * 599)
    elif case == "two-codepoint-named-entity":
        article["content"] = "&NotEqualTilde;" * 300
    elif case == "unknown-named-entity":
        article["content"] = "&bogus;" * 86
    elif case == "semicolonless-named-entity":
        article["content"] = "&copy" * 600
    elif case == "invalid-numeric-is-deleted":
        article["content"] = ("&#1;" * 500) + ("中" * 599)
    elif case == "escaped-tags-are-not-stripped-twice":
        article["content"] = "&lt;b&gt;" * 200
    elif case == "split-copy-entity-keeps-literal-threshold-length":
        article["content"] = "&cop&#1;y;" * 100
    elif case == "split-nbsp-entity-keeps-literal-threshold-length":
        article["content"] = "&nbs&#1;p;" * 100
    elif case == "split-numeric-entity-keeps-literal-threshold-length":
        article["content"] = "&#&#1;65;" * 120
    else:
        raise AssertionError(f"Unknown entity policy case: {case}")
    return article


def _database_failure_marker(article):
    postgres_patterns = getattr(
        publisher,
        "ENTITY_AWARE_FAILURE_MARKER_PATTERNS",
        (),
    )
    python_patterns = [
        pattern.replace("[[:space:]]", r"\s")
        for pattern in postgres_patterns
    ]
    fields = (
        article.get("title"),
        article.get("excerpt"),
        article.get("meta_description"),
        article.get("content"),
        json.dumps(article.get("translations") or {}, ensure_ascii=False),
    )
    for value in fields:
        without_tags = re.sub(r"<[^>]+>", " ", str(value or ""))
        normalized = re.sub(r"\s+", " ", without_tags)
        if any(re.search(pattern, normalized) for pattern in python_patterns):
            return True
    return False


def test_named_entity_pattern_is_an_equivalent_case_sensitive_prefix_trie():
    names = tuple(html5)
    pattern = publisher._named_entity_pattern(names)
    compiled = re.compile(pattern)
    legacy_flat_pattern = rf"&(?:{publisher._regex_alternation(names)})"

    assert len(names) == 2231
    assert compiled.groups == 0
    assert pattern.count("(?:") > 100
    assert pattern.count("|") < len(names) - 1
    assert all(compiled.fullmatch(f"&{name}") for name in names)
    assert compiled.fullmatch("&copy")
    assert compiled.fullmatch("&copy;")
    assert compiled.match("&notin;").group(0) == "&notin;"
    assert compiled.fullmatch("&nbsp;")
    assert compiled.fullmatch("&NBSP;") is None
    assert compiled.fullmatch("&CounterclockwiseContourIntegral;") is None

    corpus = "|".join(f"&{name}" for name in names)
    corpus += "|&bogus;|&NBSP;|&CounterclockwiseContourIntegral;"
    assert compiled.sub("x", corpus) == re.sub(legacy_flat_pattern, "x", corpus)


def test_invalid_numeric_entity_pattern_uses_equivalent_compact_ranges():
    codepoints = publisher._HTML_INVALID_NUMERIC_CODEPOINTS
    legacy_pattern = publisher._numeric_entity_pattern(codepoints)
    compact = re.compile(publisher.HTML_INVALID_NUMERIC_ENTITY_PATTERN)
    invalid = set(codepoints)
    valid_boundaries = {
        neighbor
        for codepoint in codepoints
        for neighbor in (codepoint - 1, codepoint + 1)
        if neighbor >= 0 and neighbor not in invalid
    }
    valid_boundaries.update({0, 32, 0x10FFFF + 1, *range(0x80, 0xA0)})

    assert len(codepoints) == 94
    for codepoint in invalid | valid_boundaries:
        expected = codepoint in invalid
        for token in (
            f"&#{codepoint};",
            f"&#{codepoint}",
            f"&#000{codepoint};",
            f"&#000{codepoint}",
            f"&#x{codepoint:x};",
            f"&#x{codepoint:x}",
            f"&#X{codepoint:X};",
            f"&#X000{codepoint:X}",
        ):
            assert bool(compact.fullmatch(token)) is expected, token
            assert bool(re.fullmatch(legacy_pattern, token)) is expected, token

    assert compact.fullmatch("&#0;") is None
    assert all(
        compact.fullmatch(f"&#{codepoint};") is None
        for codepoint in range(0x80, 0xA0)
    )
    assert len(publisher.HTML_INVALID_NUMERIC_ENTITY_PATTERN) < (
        len(legacy_pattern) * 0.3
    )


def test_whitespace_entity_prefilter_covers_candidates_without_split_reassembly():
    compiled = re.compile(publisher.HTML_WHITESPACE_ENTITY_PREFILTER_PATTERN)

    assert all(
        compiled.search(f"&{name}")
        for name in publisher._HTML_WHITESPACE_ENTITY_NAMES
    )
    assert compiled.search("&#32;")
    assert compiled.search("&#x20;")
    assert compiled.search("&#X20;")
    assert compiled.search("&cop<i>y;") is None
    assert compiled.search("&nbs<i>p;") is None
    assert compiled.search("&#<i>65;") is None


def test_named_entity_trie_is_faster_for_dense_long_legal_entities():
    names = tuple(
        name
        for name, decoded in html5.items()
        if len(decoded) == 1 and not decoded.isspace()
    )
    legacy_flat = re.compile(rf"&(?:{publisher._regex_alternation(names)})")
    trie = re.compile(publisher._named_entity_pattern(names))
    dense_entities = "&RightUpDownVector;" * 160

    assert legacy_flat.sub("x", dense_entities) == trie.sub("x", dense_entities)
    legacy_times = timeit.repeat(
        lambda: legacy_flat.sub("x", dense_entities),
        number=500,
        repeat=5,
    )
    trie_times = timeit.repeat(
        lambda: trie.sub("x", dense_entities),
        number=500,
        repeat=5,
    )

    assert sorted(trie_times)[2] < sorted(legacy_times)[2] * 0.8


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("&copy;", "x"),
        ("&copy", "x"),
        ("&NotEqualTilde;", "xx"),
        ("&nbsp;&#32;&#x20;", ""),
        ("&#1;A", "A"),
        ("&cop&#1;y;", "xcopy;"),
        ("&nbs&#1;p;", "xnbsp;"),
        ("&#&#1;65;", "x#65;"),
        ("&bogus;", "&bogus;"),
        ("&amp;#32;", "x#32;"),
        ("&amp;#1;", "x#1;"),
        ("<i>", ""),
        ("&lt;i&gt;", "xix"),
        ("<invalid-numeric-entity>", ""),
        ("&lt;invalid-numeric-entity&gt;", "xinvalid-numeric-entityx"),
        ("A" + ("&#1;" * 5000) + "B", "AB"),
        ("A" + ("&#1;&nbsp;" * 1000) + "B", "A B"),
        ("&NBSP;", "&NBSP;"),
    ],
)
def test_python_policy_surrogate_preserves_single_pass_entity_semantics(
    source,
    expected,
):
    assert publisher._normalized_policy_text(source, 2000) == expected


def test_python_policy_surrogate_uses_bounded_longest_named_entity_lookup():
    assert hasattr(publisher, "_HTML_NAMED_ENTITY_CANDIDATE_RE")
    corpus = "|".join(f"&{name}" for name in html5)
    corpus += "|&copycat|&bogus;|&NBSP;|&amp;#32;"
    legacy = re.sub(r"<[^>]+>", " ", corpus)
    legacy = re.sub(publisher.HTML_INVALID_NUMERIC_ENTITY_PATTERN, "", legacy)
    legacy = re.sub(publisher.HTML_WHITESPACE_ENTITY_PATTERN, " ", legacy)
    legacy = re.sub(publisher.HTML_TWO_CHAR_ENTITY_PATTERN, "xx", legacy)
    legacy = re.sub(publisher.HTML_ONE_CHAR_ENTITY_PATTERN, "x", legacy)
    legacy = re.sub(r"\s+", " ", legacy).strip()

    assert publisher._HTML_NAMED_ENTITY_CANDIDATE_RE.pattern.endswith(
        "{0,31};?)"
    )
    assert publisher._normalized_policy_text(corpus, len(corpus)) == legacy


def test_python_policy_surrogate_caches_repeated_named_entity_candidates():
    resolver = publisher._named_entity_candidate_surrogate
    resolver.cache_clear()

    assert publisher._normalized_policy_text("&bogus;" * 700, 10_000) == (
        "&bogus;" * 700
    )

    cache = resolver.cache_info()
    assert cache.misses == 1
    assert cache.hits >= 699


def test_failure_marker_prefilter_covers_encoded_prefixes_without_folding_entities(
):
    pattern = publisher.FAILURE_MARKER_PREFILTER_PATTERN.replace(
        "[[:space:]]",
        r"\s",
    )
    compiled = re.compile(pattern)

    for encoded_prefix in (
        "AI",
        "a&#1;i",
        "&#65;I",
        "A&#x49;",
        "G&#101;",
        "I&#109;",
        "N&#97;",
        "&#24050;&#37325;",
    ):
        assert compiled.search(encoded_prefix)
    assert compiled.search("&acy;I") is None
    assert compiled.search("&CounterClockwiseContourIntegral;" * 4) is None
    assert compiled.search("&bogus;" * 4) is None


def test_failure_marker_patterns_delete_invalid_numeric_entities_between_tokens():
    patterns = [
        re.compile(pattern.replace("[[:space:]]", r"\s"))
        for pattern in publisher.ENTITY_AWARE_FAILURE_MARKER_PATTERNS
    ]

    assert any(pattern.search("a&#1;i generated failed") for pattern in patterns)
    assert any(pattern.search("已&#1;重试") for pattern in patterns)
    assert not any(pattern.search("a&#1; generated failed") for pattern in patterns)


@pytest.mark.parametrize(
    "marker",
    [marker for marker in publisher.FAILURE_MARKERS if " " in marker],
)
def test_failure_marker_patterns_allow_invalid_numeric_inside_whitespace_runs(
    marker,
):
    marker_pattern = publisher.ENTITY_AWARE_FAILURE_MARKER_PATTERNS[
        publisher.FAILURE_MARKERS.index(marker)
    ].replace("[[:space:]]", r"\s")
    compiled = re.compile(marker_pattern)

    assert compiled.search(marker.replace(" ", "&#1; "))
    assert compiled.search(marker.replace(" ", " &#1;"))
    assert compiled.search(marker.replace(" ", " &#1; "))
    assert compiled.search(marker.replace(" ", "&nbsp;&#1;&nbsp;"))
    assert compiled.search(marker.replace(" ", "&#1;")) is None


def _summary_row():
    body = "<p>" + ("中文正文内容。" * 220) + "</p>"
    locale_translations = {
        "en": {
            "title": "English title",
            "html_content": "<p>" + ("English article body. " * 80) + "</p>",
            "meta_description": "English summary. " * 12,
        },
        "zh": {
            "title": "中文标题",
            "html_content": body,
            "meta_description": "中文摘要。" * 20,
        },
        "ja": {
            "title": "Japanese title",
            "html_content": "<p>" + ("Japanese article body. " * 80) + "</p>",
            "meta_description": "Japanese summary. " * 12,
        },
        "ko": {
            "title": "Korean title",
            "html_content": "<p>" + ("Korean article body. " * 80) + "</p>",
            "meta_description": "Korean summary. " * 12,
        },
    }
    return (
        "1",
        "summary-locale-state",
        "中文标题",
        "中文摘要。" * 20,
        "新闻资讯",
        "/uploads/cover.jpg",
        "2026-07-28",
        5,
        {
            lang: {
                "title": values["title"],
                "excerpt": values["meta_description"],
            }
            for lang, values in locale_translations.items()
        },
        12,
        body,
        "中文摘要。" * 20,
        "published",
        locale_translations,
        False,
    )


def test_public_summary_api_exposes_locale_state_without_full_body(client, monkeypatch):
    api_server._articles_cache = {"data": None, "ts": 0.0}
    mapped = publisher._map_summary_row(_summary_row())
    monkeypatch.setattr(api_server, "load_article_summaries", lambda: [mapped])

    response = client.get("/api/articles")

    assert response.status_code == 200
    article = response.json()["articles"][0]
    assert article["availableLangs"] == ["en", "zh", "ja", "ko"]
    assert article["canonicalLang"] == "en"
    assert article["indexableLangs"] == ["en", "zh"]
    assert "content" not in article
    assert "html_content" not in str(article)
    assert "seo_reviewed" not in str(article)


def test_public_summary_does_not_advertise_chinese_route_without_body():
    row = list(_summary_row())
    row[publisher.ARTICLE_SUMMARY_COLUMNS.index("policy_content")] = ""
    article = publisher._map_summary_row(tuple(row))

    assert article["translations"]["zh"]["title"]
    assert "zh" not in article["availableLangs"]
    assert article["canonicalLang"] == "en"


def test_legacy_summary_mapper_keeps_excerpt_in_locale_policy_input(monkeypatch):
    captured = {}

    def capture_locale_state(article):
        captured.update(article)
        return {"indexableLangs": ["zh"]}

    monkeypatch.setattr(publisher, "article_locale_state", capture_locale_state)

    summary = publisher._map_summary_row(_summary_row())

    assert summary["excerpt"] == "中文摘要。" * 20
    assert captured["excerpt"] == "中文摘要。" * 20
    assert captured["meta_description"] == "中文摘要。" * 20


def test_indexing_summary_mapper_uses_policy_meta_without_excerpt(monkeypatch):
    captured = {}

    def capture_indexable_langs(article):
        captured.update(article)
        return ["zh"]

    article = _strong_article()
    monkeypatch.setattr(publisher, "indexable_article_langs", capture_indexable_langs)

    summary = publisher._map_indexing_summary_row(_indexing_summary_row(article))

    assert summary["indexableLangs"] == ["zh"]
    assert "excerpt" not in captured
    assert captured["meta_description"] == article["meta_description"]


def test_indexing_summary_contains_only_route_and_indexing_fields(monkeypatch):
    _clear_indexing_cache_if_available()
    article = _strong_article()
    _install_fake_connection(
        monkeypatch,
        rows=[_indexing_summary_row(article)],
    )

    summaries = publisher.load_indexing_article_summaries()

    assert len(summaries) == 1
    summary = summaries[0]
    assert set(summary) == INDEXING_SUMMARY_KEYS
    assert summary["slug"] == article["slug"]
    assert summary["title"] == article["title"]
    assert summary["category"] == article["category"]
    assert summary["coverImage"] == article["cover_image"]
    assert summary["status"] == article["status"]
    assert summary["updatedAt"] == article["updated_at"]
    assert summary["indexableLangs"] == ["en", "zh", "ja", "ko"]
    assert "content" not in summary
    assert "translations" not in summary


def test_indexing_summary_normalizes_html_before_bounding_policy_text(monkeypatch):
    publisher.clear_indexing_article_summaries_cache()
    empty_markup = "<div></div>" * 300
    article = _strong_article()
    article["content"] = empty_markup + ("中" * 650)
    article["translations"] = {
        "en": {
            "title": "English title",
            "html_content": empty_markup + ("E" * 850),
            "meta_description": "D" * 120,
        },
    }
    row = _indexing_summary_row(article)
    _install_fake_connection(monkeypatch, rows=[row])

    summary = publisher.load_indexing_article_summaries(limit=45_000)[0]

    assert article_locale_state(article)["indexableLangs"] == ["en", "zh"]
    assert summary["indexableLangs"] == article_locale_state(article)[
        "indexableLangs"
    ]


def test_split_markup_failure_marker_is_normalized_before_database_flag_mapping(
    monkeypatch,
):
    publisher.clear_indexing_article_summaries_cache()
    article = _strong_article()
    split_marker = "AI <span>generated</span> failed"
    article["content"] += split_marker
    normalized_marker = re.sub(
        r"\s+",
        " ",
        re.sub(r"<[^>]+>", " ", split_marker),
    ).lower()
    _install_fake_connection(
        monkeypatch,
        rows=[_indexing_summary_row(article, failure_marker=True)],
    )

    summary = publisher.load_indexing_article_summaries(limit=45_000)[0]

    assert "ai generated failed" in normalized_marker
    assert article_locale_state(article)["indexableLangs"] == []
    assert summary["indexableLangs"] == []


def test_indexing_summary_empty_translation_fields_follow_full_fallback_policy(
    monkeypatch,
):
    publisher.clear_indexing_article_summaries_cache()
    article = _strong_article()
    article["meta_description"] = ""
    article["excerpt"] = "摘" * 70
    article["translations"] = {
        "en": {
            "title": "English fallback title",
            "html_content": "",
            "content": "E" * 900,
            "body": "B" * 900,
            "meta_description": "",
            "metaDescription": "D" * 120,
            "description": "English description fallback",
            "excerpt": "English excerpt fallback",
        },
        "ja": {
            "title": "日本語フォールバック",
            "html_content": "",
            "content": "",
            "body": "日" * 450,
            "meta_description": "",
            "metaDescription": "",
            "description": "日本語の説明",
            "excerpt": "日本語の抜粋",
            "seo_reviewed": True,
        },
        "ko": {
            "title": "한국어 대체 제목",
            "html_content": "",
            "content": "한" * 450,
            "body": "몸" * 450,
            "meta_description": "",
            "metaDescription": "",
            "description": "",
            "excerpt": "한국어 설명",
            "seo_reviewed": True,
        },
    }
    executed_query = {"value": ""}

    def sql_coalesce(values, *, empty_aware):
        if empty_aware:
            return next((value for value in values if value not in (None, "")), "")
        return next((value for value in values if value is not None), "")

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query, params=None):
            executed_query["value"] = query

        def fetchall(self):
            query = executed_query["value"]
            policy_translations = {}
            for lang, body_limit in (("en", 1600), ("ja", 1000), ("ko", 1000)):
                values = article["translations"][lang]
                body = sql_coalesce(
                    [values.get(key) for key in ("html_content", "content", "body")],
                    empty_aware=(
                        f"NULLIF(translations #>> '{{{lang},html_content}}', '')"
                        in query
                    ),
                )
                description = sql_coalesce(
                    [
                        values.get(key)
                        for key in (
                            "meta_description",
                            "metaDescription",
                            "description",
                            "excerpt",
                        )
                    ],
                    empty_aware=(
                        f"NULLIF(translations #>> '{{{lang},meta_description}}', '')"
                        in query
                    ),
                )
                policy_translations[lang] = {
                    "title": values["title"],
                    "html_content": body[:body_limit],
                    "meta_description": description[:240],
                    "seo_reviewed": values["seo_reviewed"]
                    if lang in {"ja", "ko"}
                    else None,
                }

            base_meta = sql_coalesce(
                [article["meta_description"], article["excerpt"]],
                empty_aware="NULLIF(meta_description, '')" in query,
            )
            policy_translations["zh"] = {
                "title": article["title"],
                "html_content": article["content"][:2000],
                "meta_description": base_meta[:240],
            }
            return [(
                article["slug"],
                article["title"],
                article["category"],
                article["cover_image"],
                article["updated_at"],
                article["content"][:2000],
                base_meta[:400],
                article["status"],
                policy_translations,
                False,
            )]

    class Connection:
        def cursor(self):
            return Cursor()

    monkeypatch.setattr(publisher, "get_connection", Connection)
    monkeypatch.setattr(publisher, "release_connection", lambda conn: None)

    try:
        summary = publisher.load_indexing_article_summaries(limit=93)[0]

        assert summary["indexableLangs"] == article_locale_state(article)[
            "indexableLangs"
        ]
        assert summary["indexableLangs"] == ["en", "zh", "ja", "ko"]
    finally:
        publisher.clear_indexing_article_summaries_cache()


@pytest.mark.parametrize(
    "case",
    [
        "en-body-short",
        "zh-body-599",
        "zh-body-600",
        "ja-unreviewed",
        "ja-reviewed",
        "ko-unreviewed",
        "ko-reviewed",
        "failure-marker-after-policy-cutoff",
    ],
)
def test_indexing_summary_matches_full_article_locale_policy(case, monkeypatch):
    _clear_indexing_cache_if_available()
    article, failure_marker = _article_for_policy_case(case)
    row = _indexing_summary_row(article, failure_marker=failure_marker)
    _install_fake_connection(monkeypatch, rows=[row])

    summary = publisher.load_indexing_article_summaries(limit=45000)[0]

    assert summary["indexableLangs"] == article_locale_state(article)["indexableLangs"]
    if case == "failure-marker-after-policy-cutoff":
        assert "ai generated failed" not in row[5].lower()
        assert row[9] is True


def test_indexing_summary_only_calculates_indexable_languages(monkeypatch):
    article, marker = _article_for_policy_case("ja-reviewed")
    expected = article_locale_state(article)["indexableLangs"]

    def full_state_not_needed(_article):
        raise AssertionError("summary does not need canonical or available language state")

    monkeypatch.setattr(publisher, "article_locale_state", full_state_not_needed)
    result = publisher._map_indexing_summary_row(_indexing_summary_row(article, failure_marker=marker))
    assert result["indexableLangs"] == expected


@pytest.mark.parametrize(
    "case",
    [
        "zh-numeric-body-599",
        "zh-numeric-body-600",
        "en-numeric-body-799",
        "en-numeric-body-800",
        "zh-numeric-meta-69",
        "zh-numeric-meta-70",
        "en-numeric-meta-119",
        "en-numeric-meta-120",
        "whitespace-does-not-add-body-length",
        "two-codepoint-named-entity",
        "unknown-named-entity",
        "semicolonless-named-entity",
        "invalid-numeric-is-deleted",
        "escaped-tags-are-not-stripped-twice",
        "split-copy-entity-keeps-literal-threshold-length",
        "split-nbsp-entity-keeps-literal-threshold-length",
        "split-numeric-entity-keeps-literal-threshold-length",
    ],
)
def test_entity_normalized_indexing_summary_matches_full_policy(case, monkeypatch):
    publisher.clear_indexing_article_summaries_cache()
    article = _entity_article_for_policy_case(case)
    row = _indexing_summary_row(article)
    _install_fake_connection(monkeypatch, rows=[row])

    summary = publisher.load_indexing_article_summaries(limit=45_000)[0]
    full_policy = article_locale_state(article)["indexableLangs"]

    assert summary["indexableLangs"] == full_policy
    if case == "two-codepoint-named-entity":
        assert len(unescape(article["content"])) == 600
        assert "zh" in summary["indexableLangs"]
    elif case == "unknown-named-entity":
        assert len(unescape(article["content"])) == 602
        assert "zh" in summary["indexableLangs"]
    elif case == "escaped-tags-are-not-stripped-twice":
        assert unescape(article["content"][:9]) == "<b>"
        assert "zh" in summary["indexableLangs"]
    elif case.startswith("split-"):
        assert len(unescape(article["content"])) == 600
        assert "zh" in summary["indexableLangs"]


@pytest.mark.parametrize(
    ("encoded_marker", "expected"),
    [
        ("AI&#32;generated failed", True),
        ("AI&#x20;generated failed", True),
        ("AI&nbsp;generated failed", True),
        ("AI g&#101;nerated failed", True),
        ("AI g&#x65;nerated failed", True),
        ("a&#1;i generated failed", True),
        ("ai &#1; generated failed", True),
        ("ai&nbsp;&#1;&nbsp;generated failed", True),
        ("ai&#1;generated failed", False),
        ("已&#1;重试", True),
        ("AI<span></span>generated failed", True),
        ("AI GENERATED FAILED", True),
        ("NAME 'WAIT_SEC' IS NOT DEFINED", True),
        (("中" * 2100) + " AI generated failed", True),
        ("AI&copy;generated failed", False),
        ("AI&amp;#32;generated failed", False),
        ("AI&NBSP;generated failed", False),
        ("name &APOS;wait_sec&APOS; is not defined", False),
        ("name 'wait&LOWBAR;sec' is not defined", False),
    ],
)
def test_entity_aware_failure_marker_matches_full_policy(
    encoded_marker,
    expected,
    monkeypatch,
):
    publisher.clear_indexing_article_summaries_cache()
    article = deepcopy(_strong_article())
    article["content"] += encoded_marker
    failure_marker = _database_failure_marker(article)
    _install_fake_connection(
        monkeypatch,
        rows=[_indexing_summary_row(article, failure_marker=failure_marker)],
    )

    summary = publisher.load_indexing_article_summaries(limit=45_000)[0]

    assert failure_marker is expected
    assert summary["indexableLangs"] == article_locale_state(article)[
        "indexableLangs"
    ]
    assert (summary["indexableLangs"] == []) is expected


def test_failure_marker_does_not_match_across_database_fields(monkeypatch):
    publisher.clear_indexing_article_summaries_cache()
    article = deepcopy(_strong_article())
    article["title"] = "AI"
    article["excerpt"] = "generated failed"
    failure_marker = _database_failure_marker(article)
    _install_fake_connection(
        monkeypatch,
        rows=[_indexing_summary_row(article, failure_marker=failure_marker)],
    )

    summary = publisher.load_indexing_article_summaries(limit=45_000)[0]

    assert failure_marker is False
    assert summary["indexableLangs"] == article_locale_state(article)[
        "indexableLangs"
    ]


def test_clear_indexing_summary_cache_forces_a_database_reload(monkeypatch):
    publisher.clear_indexing_article_summaries_cache()
    first_article = _strong_article()
    second_article = _strong_article()
    second_article["slug"] = "after-explicit-cache-clear"
    rows = [_indexing_summary_row(first_article)]
    state = _install_fake_connection(monkeypatch, rows=rows)

    first = publisher.load_indexing_article_summaries(limit=77)
    rows[:] = [_indexing_summary_row(second_article)]
    cached = publisher.load_indexing_article_summaries(limit=77)

    assert first[0]["slug"] == first_article["slug"]
    assert cached[0]["slug"] == first_article["slug"]
    assert state["connection_calls"] == 1

    publisher.clear_indexing_article_summaries_cache()
    reloaded = publisher.load_indexing_article_summaries(limit=77)

    assert reloaded[0]["slug"] == second_article["slug"]
    assert state["connection_calls"] == 2


def test_indexing_summary_cache_reuses_within_ttl_and_reloads_after_expiry(
    monkeypatch,
):
    publisher.clear_indexing_article_summaries_cache()
    clock = {"now": 100.0}
    monkeypatch.setattr(publisher, "INDEXING_SUMMARY_CACHE_TTL", 10)
    monkeypatch.setattr(publisher.time, "monotonic", lambda: clock["now"])

    first_article = _strong_article()
    expired_article = _strong_article()
    expired_article["slug"] = "after-indexing-summary-cache-expiry"
    rows = [_indexing_summary_row(first_article)]
    state = _install_fake_connection(monkeypatch, rows=rows)

    try:
        first = publisher.load_indexing_article_summaries(limit=91)
        rows[:] = [_indexing_summary_row(expired_article)]
        clock["now"] = 109.0
        within_ttl = publisher.load_indexing_article_summaries(limit=91)
        clock["now"] = 111.0
        after_expiry = publisher.load_indexing_article_summaries(limit=91)

        assert first[0]["slug"] == first_article["slug"]
        assert within_ttl[0]["slug"] == first_article["slug"]
        assert after_expiry[0]["slug"] == expired_article["slug"]
        assert state["connection_calls"] == 2
    finally:
        publisher.clear_indexing_article_summaries_cache()


def test_concurrent_cold_indexing_summary_requests_share_one_database_fetch(
    monkeypatch,
):
    publisher.clear_indexing_article_summaries_cache()
    article = _strong_article()
    row = _indexing_summary_row(article)
    fetch_count = 0
    count_lock = threading.Lock()
    start = threading.Barrier(8)

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query, params=None):
            pass

        def fetchall(self):
            nonlocal fetch_count
            with count_lock:
                fetch_count += 1
            time.sleep(0.05)
            return [row]

    class Connection:
        def cursor(self):
            return Cursor()

    monkeypatch.setattr(publisher, "get_connection", Connection)
    monkeypatch.setattr(publisher, "release_connection", lambda conn: None)

    def load_after_barrier():
        start.wait()
        return publisher.load_indexing_article_summaries(limit=92)

    try:
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(lambda _: load_after_barrier(), range(8)))

        assert fetch_count == 1
        assert [result[0]["slug"] for result in results] == [article["slug"]] * 8
    finally:
        publisher.clear_indexing_article_summaries_cache()


def test_indexing_summary_database_failures_are_not_cached(monkeypatch):
    _clear_indexing_cache_if_available()
    state = _install_fake_connection(
        monkeypatch,
        connection_error=RuntimeError("indexing summary database unavailable"),
    )

    for _ in range(2):
        with pytest.raises(
            RuntimeError,
            match="indexing summary database unavailable",
        ):
            publisher.load_indexing_article_summaries()

    assert state["connection_calls"] == 2
