import inspect
import re
from html.entities import html5

import pytest

import publisher
from article_locale_policy import _FAILURE_MARKERS as LOCALE_POLICY_FAILURE_MARKERS


INDEXING_SELECT_OUTPUTS = [
    "slug",
    "title",
    "category",
    "cover_image",
    "updated_at",
    "policy_content",
    "policy_meta_description",
    "status",
    "locale_policy_translations",
    "locale_policy_failure_marker",
]


def _split_top_level_csv(expression):
    items = []
    item_start = 0
    depth = 0
    in_single_quote = False
    index = 0
    while index < len(expression):
        char = expression[index]
        if in_single_quote:
            if char == "'":
                if index + 1 < len(expression) and expression[index + 1] == "'":
                    index += 1
                else:
                    in_single_quote = False
        elif char == "'":
            in_single_quote = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            assert depth >= 0, "unbalanced closing parenthesis in SQL expression"
        elif char == "," and depth == 0:
            items.append(expression[item_start:index].strip())
            item_start = index + 1
        index += 1

    assert not in_single_quote, "unterminated SQL string in SQL expression"
    assert depth == 0, "unbalanced parentheses in SQL expression"
    items.append(expression[item_start:].strip())
    return items


def _top_level_select_items(query):
    match = re.search(
        r"\bSELECT\b(?P<select_list>.*?)\bFROM\s+"
        r"(?:(?:\"[^\"]+\"|[a-z_]\w*)\s*\.\s*)?"
        r"(?:\"articles\"|articles)(?=\s|$)",
        query,
        re.IGNORECASE | re.DOTALL,
    )
    assert match is not None, "expected SELECT ... FROM articles query"
    return _split_top_level_csv(match.group("select_list"))


def _select_output_name(item):
    alias = re.search(
        r"\s+AS\s+(?:\"(?P<quoted>[^\"]+)\"|(?P<plain>[a-z_]\w*))\s*$",
        item,
        re.IGNORECASE,
    )
    if alias is not None:
        return (alias.group("quoted") or alias.group("plain")).lower()

    bare_column = re.fullmatch(
        r"(?:(?:\"[^\"]+\"|[a-z_]\w*)\s*\.\s*)?"
        r"(?:\"(?P<quoted>[^\"]+)\"|(?P<plain>[a-z_]\w*))",
        item.strip(),
        re.IGNORECASE,
    )
    assert bare_column is not None, f"SELECT item requires an explicit alias: {item}"
    return (bare_column.group("quoted") or bare_column.group("plain")).lower()


def _select_expression(item):
    alias = re.search(
        r"\s+AS\s+(?:\"[^\"]+\"|[a-z_]\w*)\s*$",
        item,
        re.IGNORECASE,
    )
    return item[:alias.start()].strip() if alias is not None else item.strip()


def _function_call(expression, function_name):
    match = re.search(
        rf"\b{re.escape(function_name)}\s*\(",
        expression,
        re.IGNORECASE,
    )
    assert match is not None, f"expected {function_name}(...) in: {expression}"
    call_start = match.start()
    opening_parenthesis = expression.find("(", call_start, match.end())
    depth = 0
    in_single_quote = False
    index = opening_parenthesis
    while index < len(expression):
        char = expression[index]
        if in_single_quote:
            if char == "'":
                if index + 1 < len(expression) and expression[index + 1] == "'":
                    index += 1
                else:
                    in_single_quote = False
        elif char == "'":
            in_single_quote = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return (
                    call_start,
                    index + 1,
                    expression[opening_parenthesis + 1:index],
                )
        index += 1
    raise AssertionError(f"unterminated {function_name}(...) call")


def _full_function_arguments(expression, function_name):
    call_start, call_end, arguments = _function_call(expression, function_name)
    assert not expression[:call_start].strip(), expression
    assert not expression[call_end:].strip(), expression
    return _split_top_level_csv(arguments)


def _jsonb_build_object_pairs(expression):
    arguments = _full_function_arguments(expression, "jsonb_build_object")
    assert len(arguments) % 2 == 0, arguments
    pairs = []
    for index in range(0, len(arguments), 2):
        key_expression = arguments[index].strip()
        key_match = re.fullmatch(r"'(?P<key>(?:''|[^'])*)'", key_expression)
        assert key_match is not None, f"JSON key must be a SQL string: {key_expression}"
        pairs.append((key_match.group("key").replace("''", "'"), arguments[index + 1]))
    return pairs


def _unwrapped_jsonb_object_pairs(expression):
    wrapper_arguments = _full_function_arguments(expression, "jsonb_strip_nulls")
    assert len(wrapper_arguments) == 1, wrapper_arguments
    return _jsonb_build_object_pairs(wrapper_arguments[0])


def _compact_sql(expression):
    compacted = []
    in_single_quote = False
    index = 0
    while index < len(expression):
        char = expression[index]
        if char == "'":
            compacted.append(char)
            if in_single_quote and index + 1 < len(expression):
                if expression[index + 1] == "'":
                    compacted.append("'")
                    index += 1
                else:
                    in_single_quote = False
            elif not in_single_quote:
                in_single_quote = True
        elif not char.isspace() or in_single_quote:
            compacted.append(char)
        index += 1
    return "".join(compacted).lower()


def test_compact_sql_preserves_whitespace_inside_string_literals():
    with_space_replacement = "REGEXP_REPLACE(value, '<[^>]+>', ' ', 'g')"
    with_empty_replacement = "REGEXP_REPLACE(value, '<[^>]+>', '', 'g')"

    assert _compact_sql(with_space_replacement) != _compact_sql(
        with_empty_replacement
    )


def _normalized_bounded_sql(source_expression, limit):
    max_named_token_length = max(len(f"&{name}") for name in html5)
    invalid_barrier = "<i>"
    source_unit_limit = max_named_token_length + len(invalid_barrier)
    entity_source_limit = (
        (limit * source_unit_limit) + source_unit_limit - 1
        if limit
        else 0
    )
    stripped = (
        "REGEXP_REPLACE("
        f"{source_expression}, '<[^>]+>', ' ', 'g'"
        ")"
    )
    without_entities = (
        "REGEXP_REPLACE("
        f"{stripped}, '[[:space:]]+', ' ', 'g'"
        ")"
    )
    common_invalid_barriered = (
        "CASE WHEN "
        f"STRPOS({stripped}, '&#1;') = 0 THEN {stripped} "
        f"ELSE REPLACE({stripped}, '&#1;', '{invalid_barrier}') END"
    )
    invalid_barriered = (
        "CASE WHEN "
        f"{common_invalid_barriered} ~ entity_patterns.invalid_numeric "
        "THEN REGEXP_REPLACE("
        f"{common_invalid_barriered}, entity_patterns.invalid_numeric, "
        f"'{invalid_barrier}', 'g'"
        ") ELSE "
        f"{common_invalid_barriered} END"
    )
    def whitespace_entity_surrogate(expression):
        common_whitespace_replaced = (
            "REPLACE(REPLACE("
            f"{expression}, '&nbsp;', ' '"
            "), '&nbsp', ' ')"
        )
        return (
            "CASE WHEN "
            f"{common_whitespace_replaced} "
            "~ entity_patterns.whitespace_prefilter "
            "THEN REGEXP_REPLACE("
            f"{common_whitespace_replaced}, "
            "entity_patterns.whitespace_entity, ' ', 'g'"
            ") ELSE "
            f"{common_whitespace_replaced} END"
        )

    whitespace_surrogates = whitespace_entity_surrogate(invalid_barriered)
    entity_surrogates = (
        "REGEXP_REPLACE("
        "REPLACE("
        f"{whitespace_surrogates}, '&#69;', 'x'"
        "), entity_patterns.numeric_entity, 'x', 'g'"
        ")"
    )
    barrier_whitespace_collapsed = (
        "REGEXP_REPLACE("
        f"{entity_surrogates}, "
        f"'(?:{invalid_barrier})*[[:space:]]+"
        f"(?:(?:{invalid_barrier})+[[:space:]]+)*"
        f"(?:{invalid_barrier})*', ' ', 'g'"
        ")"
    )
    with_entities = (
        "REGEXP_REPLACE("
        f"{barrier_whitespace_collapsed}, "
        f"'(?:{invalid_barrier})+', '{invalid_barrier}', 'g'"
        ")"
    )
    without_numeric_entities = (
        "REGEXP_REPLACE("
        f"{whitespace_entity_surrogate(stripped)}, "
        "'[[:space:]]+', ' ', 'g'"
        ")"
    )
    return _compact_sql(
        "CASE WHEN STRPOS("
        f"{stripped}, '&'"
        ") = 0 THEN "
        f"LEFT(BTRIM({without_entities}), {limit}) "
        "ELSE "
        "CASE WHEN STRPOS("
        f"{stripped}, '&#'"
        ") = 0 THEN "
        f"LEFT(BTRIM({without_numeric_entities}), {entity_source_limit}) "
        "ELSE "
        f"LEFT(BTRIM({with_entities}), {entity_source_limit}) "
        "END "
        "END"
    )


def test_normalized_policy_sql_has_no_entity_fast_path_after_tag_stripping():
    expression = publisher._normalized_policy_sql("source_column", 123)
    compact = _compact_sql(expression)

    assert compact.startswith("casewhenstrpos(")
    assert _compact_sql(
        "STRPOS("
        "REGEXP_REPLACE(source_column, '<[^>]+>', ' ', 'g'), "
        "'&'"
        ") = 0"
    ) in compact
    fast_path, entity_path = compact.split("else", 1)
    assert "thenleft(btrim(regexp_replace(" in fast_path
    assert "entity_patterns." not in fast_path
    assert _compact_sql(
        "STRPOS("
        "REGEXP_REPLACE(source_column, '<[^>]+>', ' ', 'g'), "
        "'&#'"
        ") = 0"
    ) in entity_path
    named_path, numeric_path = entity_path.split("else", 1)
    assert named_path.count("entity_patterns.") == 2
    assert "entity_patterns.whitespace_entity" in named_path
    assert numeric_path.count("entity_patterns.") == 9
    assert "entity_patterns.whitespace_prefilter" in numeric_path
    assert "'&nbsp',' '" in numeric_path
    assert "entity_patterns.numeric_entity" in entity_path
    assert "'&#69;','x'" in numeric_path
    assert "entity_patterns.two_char_entity" not in entity_path
    assert "entity_patterns.one_char_entity" not in entity_path
    assert "'&#1;','<i>'" in numeric_path
    assert (
        "entity_patterns.invalid_numeric,'<i>','g'"
        in numeric_path
    )
    assert (
        "'(?:<i>)+','<i>','g'"
        in numeric_path
    )
    assert f",{(123 * (33 + 3)) + (33 + 3) - 1})" in entity_path


def test_policy_source_bound_accounts_for_one_barrier_per_output_character():
    assert len("<i>") == 3
    assert max(len(f"&{name}") for name in html5) == 33
    assert publisher.HTML_POLICY_SOURCE_UNIT_MAX_LENGTH == 36


def _assert_normalized_failure_marker_sql(failure_marker_expression):
    compact = _compact_sql(failure_marker_expression)
    assert "concat_ws(" not in compact
    assert "left(" not in compact
    assert "like any" not in failure_marker_expression.lower()
    assert "~*any(entity_patterns.marker_patterns)" not in compact
    assert compact.count("~any(entity_patterns.marker_patterns)") == 5
    assert compact.count("~entity_patterns.marker_prefilter") == 5
    assert "entity_patterns.invalid_numeric" not in compact
    for source in (
        "title",
        "excerpt",
        "meta_description",
        "content",
        "translations::text",
    ):
        normalized = (
            "REGEXP_REPLACE("
            "REGEXP_REPLACE("
            f"COALESCE({source}, ''), '<[^>]+>', ' ', 'g'"
            "), '[[:space:]]+', ' ', 'g'"
            ")"
        )
        expected = _compact_sql(
            "(CASE WHEN "
            f"{normalized} ~ entity_patterns.marker_prefilter "
            "THEN "
            f"{normalized} ~ ANY(entity_patterns.marker_patterns) "
            "ELSE FALSE END)"
        )
        assert expected in compact


def _assert_entity_pattern_source(query):
    compact = _compact_sql(query)
    assert compact.count("crossjoin(values(") == 1
    assert (
        ")asentity_patterns(invalid_numeric,whitespace_entity,whitespace_prefilter,"
        "numeric_entity,two_char_entity,one_char_entity,marker_patterns,"
        "marker_prefilter)"
    ) in compact
    assert compact.index("fromarticles") < compact.index("crossjoin(values(")
    for pattern in (
        publisher.HTML_INVALID_NUMERIC_ENTITY_PATTERN,
        publisher.HTML_WHITESPACE_ENTITY_PATTERN,
        publisher.HTML_WHITESPACE_ENTITY_PREFILTER_PATTERN,
        publisher.HTML_NUMERIC_ENTITY_PATTERN,
        publisher.HTML_TWO_CHAR_ENTITY_PATTERN,
        publisher.HTML_ONE_CHAR_ENTITY_PATTERN,
    ):
        assert query.count(f"$html_entity${pattern}$html_entity$") == 1

    assert publisher.FAILURE_MARKERS is LOCALE_POLICY_FAILURE_MARKERS
    assert len(publisher.ENTITY_AWARE_FAILURE_MARKER_PATTERNS) == len(
        LOCALE_POLICY_FAILURE_MARKERS
    )
    assert query.count(
        f"$html_entity${publisher.FAILURE_MARKER_PREFILTER_PATTERN}$html_entity$"
    ) == 1


def test_sql_marker_patterns_keep_real_whitespace_when_invalid_numeric_is_inside_run():
    query = publisher._MARKER_PATTERN_SQL_ARRAY

    for marker, pattern in zip(
        LOCALE_POLICY_FAILURE_MARKERS,
        publisher.ENTITY_AWARE_FAILURE_MARKER_PATTERNS,
    ):
        assert f"$html_entity${pattern}$html_entity$" in query
        if " " not in marker:
            continue
        compiled = re.compile(pattern.replace("[[:space:]]", r"\s"))
        assert compiled.search(marker.replace(" ", "&#1; "))
        assert compiled.search(marker.replace(" ", " &#1;"))
        assert compiled.search(marker.replace(" ", " &#1; "))
        assert compiled.search(marker.replace(" ", "&nbsp;&#1;&nbsp;"))
        assert compiled.search(marker.replace(" ", "&#1;")) is None


def _install_query_capture(monkeypatch):
    calls = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query, params=None):
            calls.append((query, params))

        def fetchall(self):
            return []

    class Connection:
        def cursor(self):
            return Cursor()

    monkeypatch.setattr(publisher, "get_connection", lambda: Connection())
    monkeypatch.setattr(publisher, "release_connection", lambda conn: None)
    return calls


def test_summary_sql_uses_bounded_policy_fields(monkeypatch):
    calls = _install_query_capture(monkeypatch)

    publisher.load_article_summaries()

    query, params = calls[0]
    assert params == (60, 0)
    assert "translations AS locale_translations" not in query
    _assert_entity_pattern_source(query)
    top_level_items = _top_level_select_items(query)
    output_names = [_select_output_name(item) for item in top_level_items]
    assert output_names == publisher.ARTICLE_SUMMARY_COLUMNS
    items_by_output = dict(zip(output_names, top_level_items))
    assert _compact_sql(items_by_output["policy_content"]) == (
        _normalized_bounded_sql("COALESCE(content, '')", 2000)
        + "aspolicy_content"
    )
    assert _compact_sql(items_by_output["policy_meta_description"]) == (
        _normalized_bounded_sql(
            "COALESCE("
            "NULLIF(meta_description, ''),"
            "NULLIF(excerpt, ''),"
            "''"
            ")",
            400,
        ) + "aspolicy_meta_description"
    )
    _assert_normalized_failure_marker_sql(
        _select_expression(items_by_output["locale_policy_failure_marker"])
    )


def test_load_article_summaries_escapes_like_markers_for_parameter_interpolation(monkeypatch):
    queries = []
    row = (
        "1",
        "summary-param-safe",
        "中文标题",
        "中文摘要",
        "新闻资讯",
        "/uploads/cover.jpg",
        "2026-07-28",
        5,
        {"en": {"title": "English title", "excerpt": "English excerpt"}},
        12,
        "中文正文内容",
        "中文摘要",
        "published",
        {},
        False,
    )

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query, params=None):
            rendered = query % params if params is not None else query
            queries.append((rendered, params))

        def fetchall(self):
            return [row]

    class Connection:
        def cursor(self):
            return Cursor()

    monkeypatch.setattr(publisher, "get_connection", lambda: Connection())
    monkeypatch.setattr(publisher, "release_connection", lambda conn: None)

    summaries = publisher.load_article_summaries(limit=1, offset=2)

    assert summaries[0]["slug"] == "summary-param-safe"
    assert summaries[0]["indexableLangs"] == []
    rendered_query, params = queries[0]
    assert params == (1, 2)
    assert "%s" not in rendered_query
    assert "~ ANY(entity_patterns.marker_patterns)" in rendered_query
    assert "~* ANY(entity_patterns.marker_patterns)" not in rendered_query
    assert all(
        f"$html_entity${pattern}$html_entity$" in rendered_query
        for pattern in publisher.ENTITY_AWARE_FAILURE_MARKER_PATTERNS
    )


def test_indexing_summary_sql_is_bounded_and_uses_limit_parameter(monkeypatch):
    calls = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, query, params=None):
            calls.append((query, params))

        def fetchall(self):
            return []

    class Connection:
        def cursor(self):
            return Cursor()

    clear_cache = getattr(
        publisher,
        "clear_indexing_article_summaries_cache",
        None,
    )
    if clear_cache is not None:
        clear_cache()
    monkeypatch.setattr(publisher, "get_connection", lambda: Connection())
    monkeypatch.setattr(publisher, "release_connection", lambda conn: None)

    loader = publisher.load_indexing_article_summaries
    assert inspect.signature(loader).parameters["limit"].default == 45000

    assert loader(limit=123) == []

    assert len(calls) == 1
    query, params = calls[0]
    assert params == (123,)
    assert "schema_data" not in query.lower()
    assert "ORDER BY date DESC" in query
    assert "ORDER BY updated_at DESC" not in query
    _assert_entity_pattern_source(query)

    top_level_items = _top_level_select_items(query)
    output_names = [_select_output_name(item) for item in top_level_items]
    assert output_names == INDEXING_SELECT_OUTPUTS
    assert publisher.INDEXING_ARTICLE_SUMMARY_COLUMNS == INDEXING_SELECT_OUTPUTS
    items_by_output = dict(zip(output_names, top_level_items))

    assert _compact_sql(items_by_output["policy_content"]) == (
        _normalized_bounded_sql("COALESCE(content, '')", 2000)
        + "aspolicy_content"
    )
    assert _compact_sql(items_by_output["policy_meta_description"]) == (
        _normalized_bounded_sql(
            "COALESCE("
            "NULLIF(meta_description, ''),"
            "NULLIF(excerpt, ''),"
            "''"
            ")",
            400,
        ) + "aspolicy_meta_description"
    )

    locale_policy_expression = _select_expression(
        items_by_output["locale_policy_translations"]
    )
    locale_pairs = _unwrapped_jsonb_object_pairs(locale_policy_expression)
    assert [key for key, _ in locale_pairs] == ["en", "zh", "ja", "ko"]
    locales = dict(locale_pairs)

    for lang, body_limit in (("en", 1600), ("ja", 1000), ("ko", 1000)):
        field_pairs = _unwrapped_jsonb_object_pairs(locales[lang])
        expected_keys = ["title", "html_content", "meta_description"]
        expected_keys.append("seo_reviewed")
        assert [key for key, _ in field_pairs] == expected_keys
        fields = dict(field_pairs)
        assert _compact_sql(fields["title"]) == f"translations#>'{{{lang},title}}'"
        assert _compact_sql(fields["html_content"]) == (
            _normalized_bounded_sql(
                f"COALESCE("
                f"NULLIF(translations #>> '{{{lang},html_content}}', ''),"
                f"NULLIF(translations #>> '{{{lang},content}}', ''),"
                f"NULLIF(translations #>> '{{{lang},body}}', ''),"
                f"''"
                f")",
                body_limit,
            )
        )
        assert _compact_sql(fields["meta_description"]) == (
            _normalized_bounded_sql(
                f"COALESCE("
                f"NULLIF(translations #>> '{{{lang},meta_description}}', ''),"
                f"NULLIF(translations #>> '{{{lang},metaDescription}}', ''),"
                f"NULLIF(translations #>> '{{{lang},description}}', ''),"
                f"NULLIF(translations #>> '{{{lang},excerpt}}', ''),"
                f"''"
                f")",
                240,
            )
        )
        assert (
            f"translations #>> '{{{lang},metaDescription}}'"
            in fields["meta_description"]
        )
        assert _compact_sql(fields["seo_reviewed"]) == (
            f"translations#>'{{{lang},seo_reviewed}}'"
        )

    zh_field_pairs = _unwrapped_jsonb_object_pairs(locales["zh"])
    assert [key for key, _ in zh_field_pairs] == [
        "title",
        "html_content",
        "meta_description",
        "seo_reviewed",
    ]
    zh_fields = dict(zh_field_pairs)
    assert _compact_sql(zh_fields["seo_reviewed"]) == "translations#>'{zh,seo_reviewed}'"
    assert _compact_sql(zh_fields["title"]) == "title"
    assert _compact_sql(zh_fields["html_content"]) == (
        _normalized_bounded_sql("COALESCE(content, '')", 2000)
    )
    assert _compact_sql(zh_fields["meta_description"]) == (
        _normalized_bounded_sql(
            "COALESCE("
            "NULLIF(meta_description, ''),"
            "NULLIF(excerpt, ''),"
            "''"
            ")",
            240,
        )
    )

    failure_marker_item = items_by_output["locale_policy_failure_marker"]
    failure_marker_expression = _select_expression(failure_marker_item)
    _assert_normalized_failure_marker_sql(failure_marker_expression)


def test_indexing_summary_failure_marker_normalizes_full_html_before_matching(
    monkeypatch,
):
    publisher.clear_indexing_article_summaries_cache()
    calls = _install_query_capture(monkeypatch)

    publisher.load_indexing_article_summaries(limit=321)

    top_level_items = _top_level_select_items(calls[0][0])
    items_by_output = {
        _select_output_name(item): item
        for item in top_level_items
    }
    _assert_normalized_failure_marker_sql(
        _select_expression(items_by_output["locale_policy_failure_marker"])
    )


def test_indexing_summary_skips_entity_regex_for_clean_plaintext(monkeypatch):
    publisher.clear_indexing_article_summaries_cache()
    calls = _install_query_capture(monkeypatch)
    publisher.load_indexing_article_summaries(limit=321)

    query = _compact_sql(calls[0][0])
    assert "strpos(coalesce(content,''),'&')>0" in query
    assert "strpos(coalesce(translations::text,''),'&')>0" in query
    assert "$html_entity$" in publisher.INDEXING_POLICY_FIELDS
    assert "strpos(coalesce(content,''),'&')>0" not in _compact_sql(publisher.SUMMARY_POLICY_FIELDS)


def test_failure_marker_sql_rejects_truncated_normalized_haystack(monkeypatch):
    publisher.clear_indexing_article_summaries_cache()
    calls = _install_query_capture(monkeypatch)

    publisher.load_indexing_article_summaries(limit=321)

    top_level_items = _top_level_select_items(calls[0][0])
    items_by_output = {
        _select_output_name(item): item
        for item in top_level_items
    }
    expression = _select_expression(
        items_by_output["locale_policy_failure_marker"]
    )
    truncated_expression = f"LEFT({expression}, 2000)"

    with pytest.raises(AssertionError):
        _assert_normalized_failure_marker_sql(truncated_expression)


@pytest.mark.parametrize(
    ("requested_limit", "expected_limit"),
    [(999999, 45000), (0, 1)],
)
def test_indexing_summary_limit_is_clamped(
    requested_limit,
    expected_limit,
    monkeypatch,
):
    clear_cache = getattr(
        publisher,
        "clear_indexing_article_summaries_cache",
        None,
    )
    if clear_cache is not None:
        clear_cache()
    calls = _install_query_capture(monkeypatch)

    publisher.load_indexing_article_summaries(limit=requested_limit)

    assert len(calls) == 1
    assert calls[0][1] == (expected_limit,)
