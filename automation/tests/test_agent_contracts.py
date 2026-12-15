import asyncio
import copy
import json
import re

import pytest

from agent_contracts import (
    AgentContractError,
    DIMENSION_WEIGHTS,
    parse_json_object,
    validate_quality_judgment,
    validate_research_dossier,
)
from agent_fixtures import (
    FakeResearchTools,
    FakeResponse,
    FakeSession,
    ScriptedModel,
    candidate,
    short_complete_article,
    valid_dossier,
    valid_judgment,
)


EXPECTED_WEIGHTS = {
    "evidence": 25,
    "intent": 15,
    "originality": 15,
    "depth": 15,
    "structure": 10,
    "on_page": 10,
    "localization_media": 10,
}


def _dossier(**overrides):
    payload = valid_dossier()
    payload.update(overrides)
    return payload


def _judgment(**overrides):
    payload = valid_judgment()
    payload.update(overrides)
    return payload


def test_dimension_weights_are_the_public_seven_dimension_contract():
    assert DIMENSION_WEIGHTS == EXPECTED_WEIGHTS


def test_valid_dossier_accepts_agent_selected_sources():
    dossier = _dossier(
        sources=[
            {
                "url": "https://agent-selected.example/news",
                "title": "Agent-selected primary source",
            }
        ]
    )

    result = validate_research_dossier(dossier)

    assert result["decision"] == "WRITE_NEW"
    assert result["sources"] == dossier["sources"]
    assert result["existing_article_slug"] is None


def test_parse_json_object_accepts_mapping_and_fenced_json():
    mapping = {"decision": "ABANDON"}

    assert parse_json_object(mapping) == mapping
    assert parse_json_object('```json\n{"decision": "ABANDON"}\n```') == mapping


@pytest.mark.parametrize("payload", ['[1, 2]', '{bad json}', 'answer: {"ok": true}'])
def test_parse_json_object_rejects_non_object_or_non_json(payload):
    with pytest.raises(AgentContractError):
        parse_json_object(payload)


@pytest.mark.parametrize(
    "payload",
    [
        '{"score": NaN}',
        '{"score": Infinity}',
        '{"score": -Infinity}',
        '{"decision": "WRITE_NEW", "decision": "ABANDON"}',
    ],
)
def test_parse_json_object_rejects_non_standard_numbers_and_duplicate_keys(payload):
    with pytest.raises(AgentContractError):
        parse_json_object(payload)


@pytest.mark.parametrize("slug", ["  ", "/   /"])
def test_update_existing_dossier_requires_a_non_empty_slug(slug):
    with pytest.raises(AgentContractError, match="existing_article_slug"):
        validate_research_dossier(
            _dossier(decision="UPDATE_EXISTING", existing_article_slug=slug)
        )


@pytest.mark.parametrize(
    "slug",
    [
        ".",
        "..",
        "/anime-title/",
        "anime/title",
        "https://example.com/anime-title",
        "anime-title?draft=1",
        "anime-title#section",
        "anime title",
        "Anime-Title",
        "anime--title",
        "-anime-title",
        "anime-title-",
    ],
)
def test_update_existing_dossier_rejects_non_site_slugs(slug):
    with pytest.raises(AgentContractError, match="existing_article_slug"):
        validate_research_dossier(
            _dossier(decision="UPDATE_EXISTING", existing_article_slug=slug)
        )


def test_update_existing_dossier_normalizes_outer_whitespace_on_valid_slug():
    result = validate_research_dossier(
        _dossier(
            decision="UPDATE_EXISTING", existing_article_slug="  anime-title-2  "
        )
    )

    assert result["existing_article_slug"] == "anime-title-2"


def test_non_abandon_dossier_requires_at_least_one_source():
    with pytest.raises(AgentContractError, match="source"):
        validate_research_dossier(_dossier(sources=[]))


def test_complete_seven_dimension_judgment_scores_eighty():
    judgment = _judgment()
    result = validate_quality_judgment(judgment)

    assert result["score"] == 80
    assert result["verdict"] == "SHIP"
    assert result["recommended_action"] == "PUBLISH"
    assert result["required_changes"] == []
    assert result["model_version"] == "ai-indexing-judge-v1"
    assert result["cap_applied"] is False
    assert set(result["dimensions"]) == set(EXPECTED_WEIGHTS)
    assert all(
        dimension["score"] == 80
        and dimension["max"] == EXPECTED_WEIGHTS[name]
        for name, dimension in result["dimensions"].items()
    )
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z", result["evaluated_at"])
    assert result["top_fixes"] == []
    assert result["vetoes"] == []
    assert result["reasons"] == [judgment["indexing_value_summary"]]
    assert result["judge_evidence"] == {
        name: dimension["evidence"]
        for name, dimension in result["dimensions"].items()
    }


def test_weighted_score_is_floored_and_dimension_scores_are_normalized_to_ints():
    judgment = _judgment(verdict="REVIEW", recommended_action="REVISE")
    judgment["dimensions"]["evidence"]["score"] = 99.9

    result = validate_quality_judgment(judgment)

    assert result["score"] == 84
    assert result["dimensions"]["evidence"]["score"] == 99


def test_weighted_score_uses_normalized_integer_dimension_scores():
    judgment = _judgment(verdict="REVIEW", recommended_action="REVISE")
    for dimension in judgment["dimensions"].values():
        dimension["score"] = 0
    judgment["dimensions"]["evidence"]["score"] = 99.9
    judgment["dimensions"]["intent"]["score"] = 0.9

    result = validate_quality_judgment(judgment)

    assert result["dimensions"]["evidence"]["score"] == 99
    assert result["dimensions"]["intent"]["score"] == 0
    assert result["score"] == 24


def test_compatibility_fields_are_derived_and_ignore_model_overrides():
    judgment = _judgment(
        verdict="REVIEW",
        recommended_action="REVISE",
        required_changes=["Add source", 42],
        judge_evidence={"malicious": ["override"]},
        reasons=["override"],
        top_fixes=["override"],
        vetoes=["override"],
        model_version="override",
        cap_applied=True,
    )

    result = validate_quality_judgment(judgment)

    assert result["judge_evidence"] == {
        name: dimension["evidence"]
        for name, dimension in result["dimensions"].items()
    }
    assert result["reasons"] == [judgment["indexing_value_summary"]]
    assert result["top_fixes"] == ["Add source", "42"]
    assert result["vetoes"] == []
    assert result["model_version"] == "ai-indexing-judge-v1"
    assert result["cap_applied"] is False


def test_ship_with_required_changes_is_rejected():
    with pytest.raises(AgentContractError, match="SHIP"):
        validate_quality_judgment(
            _judgment(required_changes=["Add a primary-source link."])
        )


def test_missing_originality_dimension_is_rejected():
    judgment = _judgment()
    judgment["dimensions"].pop("originality")

    with pytest.raises(AgentContractError, match="originality"):
        validate_quality_judgment(judgment)


def test_extra_dimension_is_rejected():
    judgment = _judgment()
    judgment["dimensions"]["style"] = {
        "score": 80,
        "reason": "Readable prose.",
        "evidence": ["Short paragraphs."],
    }

    with pytest.raises(AgentContractError, match="style"):
        validate_quality_judgment(judgment)


def test_mixed_type_extra_dimension_keys_raise_contract_error():
    judgment = _judgment()
    judgment["dimensions"]["style"] = copy.deepcopy(
        judgment["dimensions"]["evidence"]
    )
    judgment["dimensions"][1] = copy.deepcopy(
        judgment["dimensions"]["evidence"]
    )

    with pytest.raises(AgentContractError, match="dimensions"):
        validate_quality_judgment(judgment)


@pytest.mark.parametrize("sign", [1, -1], ids=["positive", "negative"])
def test_json_huge_integer_dimension_score_raises_contract_error(sign):
    judgment = _judgment()
    judgment["dimensions"]["evidence"]["score"] = sign * int("9" * 400)
    payload = json.dumps(judgment)

    with pytest.raises(AgentContractError, match="score"):
        validate_quality_judgment(payload)


def test_boolean_dimension_score_is_rejected():
    judgment = _judgment()
    judgment["dimensions"]["evidence"]["score"] = True

    with pytest.raises(AgentContractError, match="score"):
        validate_quality_judgment(judgment)


@pytest.mark.parametrize(
    ("verdict", "action", "changes"),
    [
        ("REVIEW", "PUBLISH", ["Clarify sourcing."]),
        ("BLOCK", "REVISE", ["Replace unsupported claims."]),
        ("SHIP", "REVISE", []),
    ],
)
def test_verdict_action_combinations_are_enforced(verdict, action, changes):
    with pytest.raises(AgentContractError):
        validate_quality_judgment(
            _judgment(
                verdict=verdict,
                recommended_action=action,
                required_changes=changes,
            )
        )


def test_validation_does_not_mutate_agent_payload():
    judgment = _judgment(verdict="REVIEW", recommended_action="REVISE")
    judgment["required_changes"] = ["Tighten the lead."]
    before = copy.deepcopy(judgment)

    validate_quality_judgment(judgment)

    assert judgment == before


def test_scripted_model_matches_planned_async_interface():
    model = ScriptedModel([{"topic": "动画"}, "plain response"])

    first = asyncio.run(model.call("system one", "user one"))
    second = asyncio.run(model.call("system two", "user two"))

    assert first == json.dumps({"topic": "动画"}, ensure_ascii=False)
    assert second == "plain response"
    assert model.calls == 2
    assert model.prompts == [
        {"system": "system one", "user": "user one"},
        {"system": "system two", "user": "user two"},
    ]


def test_fake_response_and_session_match_planned_http_interface():
    get_response = FakeResponse(200, {"content-type": "text/html"}, b"abcdef")
    post_response = FakeResponse(201, {}, b"", {"ok": True})
    session = FakeSession([get_response, post_response])
    request_json = {"nested": {"value": 1}}

    assert list(session.get("https://example.com").iter_content(2)) == [
        b"ab",
        b"cd",
        b"ef",
    ]
    returned = session.post("https://example.com/api", json=request_json)
    request_json["nested"]["value"] = 2

    assert returned.json() == {"ok": True}
    assert session.last_url == "https://example.com/api"
    assert session.last_json == {"nested": {"value": 1}}


def test_research_tools_and_payload_factories_match_downstream_contracts():
    tools = FakeResearchTools()

    search_results = tools.search_web("anime premiere")
    fetched = tools.fetch_url("https://example.com/official")
    similar = tools.find_similar_articles("Anime title")

    assert tools.search_queries == ["anime premiere"]
    assert tools.fetched_urls == ["https://example.com/official"]
    assert search_results[0]["url"] == "https://example.com/official"
    assert fetched["final_url"] == "https://example.com/official"
    assert similar[0]["slug"] == "existing-release-guide"
    assert set(candidate()) >= {"id", "title", "link", "text_content"}
    article = short_complete_article()
    assert set(article) >= {
        "slug",
        "title",
        "content",
        "cover_image",
        "translations",
        "claim_evidence",
    }
    assert set(article["translations"]) >= {"en", "zh"}
