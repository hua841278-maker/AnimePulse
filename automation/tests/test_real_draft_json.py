"""Format failures must preserve actual text in strict-JSON database drafts."""
import asyncio
import copy
import json
import pytest

import publisher
from agent_fixtures import candidate, valid_dossier
from generation_policy import GenerationAuditError, parse_generated_payload
from test_generator_routing import agent_generator
from test_agentic_publisher import setup, Cursor, review


def strict_json(text):
    def reject(value):
        raise ValueError("PostgreSQL JSONB rejects " + value)
    return json.loads(text, parse_constant=reject)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf")])
def test_invalid_optional_json_writer_recovers_real_locale_text(agent_generator, bad):
    payload = agent_generator.scripted.responses[0]
    original = copy.deepcopy(payload["translations"])
    payload["schema_data"] = {"bad": bad}
    payload["translations"]["en"]["unknown_metadata"] = bad
    with pytest.raises(GenerationAuditError) as error:
        asyncio.run(agent_generator.generate_article(dict(candidate(), cover_image="/uploads/raw.png"),
                                                      research_dossier=valid_dossier()))
    article = error.value.article
    strict_json(json.dumps(article, allow_nan=False))
    for lang in ("en", "zh"):
        assert article["translations"][lang]["html_content"] == original[lang]["html_content"]
    assert article["content"] == original["zh"]["html_content"]
    assert article["status"] == "draft" and "quality_audit" not in article
    assert len(agent_generator.scripted.prompts) == 1


@pytest.mark.parametrize("field,value", [("schema_data", "not-an-object"),
                                         ("translations", {"en": {"extra": float("nan")}})])
def test_publisher_recovers_bad_optional_json_before_real_stateful_db(setup, field, value):
    article, conn, pushes = setup
    review(article)
    if field == "translations":
        article[field]["en"].update(value["en"])
    else:
        article[field] = value
    original_body = article["content"]
    execute = conn.cur.execute
    def strict_execute(sql, params=None):
        if "INSERT INTO articles" in sql:
            for index in (7, 8):
                strict_json(params[index])
        if "INSERT INTO article_quality_audits" in sql:
            strict_json(params[-1])
        return execute(sql, params)
    conn.cur.execute = strict_execute
    saved = publisher.publish_article(article)
    assert saved["status"] == "draft" and saved["content"] == original_body
    assert saved["quality_audit"]["score"] is None
    assert saved["quality_audit"]["verdict"] == "UNAVAILABLE"
    assert saved["quality_audit"]["review_available"] is False
    assert "invalid_optional_json" in saved["quality_audit"]["technical_blockers"]
    assert conn.commits == 1 and not pushes


def test_direct_persistence_serialization_never_emits_nan():
    article = {"schema_data": {"bad": float("nan")}}
    values = dict(zip(publisher._PERSISTED_FIELDS, publisher._persistence_values(article)))
    assert strict_json(values["schema_data"]) == {"bad": None}


def test_private_audit_payload_is_strict_json_before_database_binding():
    captured = []

    class Cursor:
        def execute(self, sql, params):
            assert 'RETURNING id' in sql
            captured.append(params)

        def fetchone(self):
            return (71,)

    audit = {"score": None, "verdict": "UNAVAILABLE", "dimensions": {"x": float("nan")},
             "vetoes": [], "reasons": [], "top_fixes": [], "judge_evidence": {"x": float("inf")},
             "required_changes": [], "audit_private": -float("inf")}
    assert publisher.save_quality_audit(Cursor(), "draft", audit) == 71
    assert captured and strict_json(captured[0][-1])["audit_private"] is None


def test_valid_optional_schema_and_locale_fields_preserve_fidelity(agent_generator):
    payload = agent_generator.scripted.responses[0]
    payload["schema_data"] = {"@type": "Article", "nested": [{"n": 1, "ok": True}]}
    payload["translations"]["en"]["excerpt"] = "Exact short summary."
    parsed = parse_generated_payload(json.dumps(payload), agentic=True)
    assert parsed["schema_data"] == payload["schema_data"]
    assert parsed["translations"]["en"]["excerpt"] == "Exact short summary."


def test_malformed_required_body_does_not_manufacture_recovery_body(agent_generator):
    payload = agent_generator.scripted.responses[0]
    payload["translations"]["en"]["html_content"] = {"not": "body"}
    payload["translations"]["zh"]["html_content"] = 9
    with pytest.raises(GenerationAuditError) as error:
        asyncio.run(agent_generator.generate_article(candidate(), research_dossier=valid_dossier()))
    assert error.value.article["content"] == ""
    assert all("html_content" not in error.value.article["translations"][lang] for lang in ("en", "zh"))
