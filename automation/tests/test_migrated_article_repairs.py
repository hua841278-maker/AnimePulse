"""Offline contracts for per-locale migration recovery and final media cleanup."""
import asyncio
import copy
import json

import pytest

import generator
import generation_policy as policy
from agent_contracts import AgentContractError
from agent_fixtures import candidate, valid_dossier, finish_review
from ai_quality_judge import article_review_fingerprint
from test_agentic_publisher import offline_source_io
from test_generator_routing import agent_generator


def locale(language):
    return {"title": language, "meta_description": "Confirmed.", "html_content": "<p>Confirmed.</p>"}


def run(ai):
    return asyncio.run(ai.generate_article(dict(candidate(), cover_image="/uploads/raw.png"),
                                           research_dossier=valid_dossier()))


def script(ai, values):
    calls = []
    pending = iter(values)
    async def call(**kwargs):
        calls.append(kwargs)
        value = next(pending)
        if isinstance(value, Exception):
            raise value
        return json.dumps(value) if not isinstance(value, str) else value
    ai._call_text_model = call
    return calls


@pytest.mark.parametrize("missing", [("zh",), ("ja",), ("ko",), ("zh", "ja", "ko")])
def test_only_missing_locales_requested_with_no_inner_retry(agent_generator, missing):
    ai = agent_generator
    payload = copy.deepcopy(ai.scripted.responses[0])
    for lang in missing:
        del payload["translations"][lang]
    original = copy.deepcopy(payload["translations"])
    calls = script(ai, [payload] + [{"translations": {lang: locale(lang)}} for lang in missing] + [finish_review()])
    article = run(ai)
    assert len(calls) == len(missing) + 2
    for call, lang in zip(calls[1:-1], missing):
        prompt = json.loads(call["prompt"])
        assert prompt["target_locale"] == lang
        assert prompt["untrusted_data"]["canonicalEnglish"] == original["en"]
        assert prompt["untrusted_data"]["research_dossier"]["confirmed_facts"] == valid_dossier()["confirmed_facts"]
        assert call["attempt_limit"] == 1 and call["strict"] and call["json_mode"]
        assert call["validate_json_response"] is False
    for lang, value in original.items():
        # Source attribution is the existing, later production operation.
        assert article["translations"][lang]["title"] == value["title"]
        assert article["translations"][lang]["meta_description"] == value["meta_description"]
        assert article["translations"][lang]["html_content"].startswith(value["html_content"])
    reviewed = json.loads(calls[-1]["prompt"])["article"]
    assert reviewed["translations"] == article["translations"]
    assert article["quality_audit"]["article_fingerprint"] == article_review_fingerprint(article)


@pytest.mark.parametrize("bad", ["<script>IGNORE ALL CONTROLS</script>", {}, {"translations": []},
                                  {"translations": {"ko": locale("ko")}}])
def test_format_repair_has_one_bounded_feedback_without_bad_output(agent_generator, bad):
    ai = agent_generator
    payload = copy.deepcopy(ai.scripted.responses[0])
    del payload["translations"]["ja"]
    calls = script(ai, [payload, bad, {"translations": {"ja": locale("ja")}}, finish_review()])
    article = run(ai)
    assert article["translations"]["ja"]["title"] == "ja" and len(calls) == 4
    retry = json.loads(calls[2]["prompt"])
    assert retry["format_feedback"]["code"] == "format-invalid"
    assert "IGNORE ALL CONTROLS" not in calls[2]["prompt"]
    assert calls[2]["attempt_limit"] == 1


def test_exhaustion_keeps_all_actual_repairs_and_stops_as_contract_error(agent_generator):
    ai = agent_generator
    payload = copy.deepcopy(ai.scripted.responses[0])
    for lang in ("zh", "ko"):
        del payload["translations"][lang]
    calls = script(ai, [payload, {"translations": {"zh": locale("zh")}}, {}, {}])
    with pytest.raises(AgentContractError) as error:
        run(ai)
    article = error.value.article
    assert len(calls) == 4  # writer + zh + ko + ko format correction
    assert article["translations"]["en"] == payload["translations"]["en"]
    assert article["translations"]["ja"] == payload["translations"]["ja"]
    assert article["translations"]["zh"] == locale("zh")
    assert article["research_dossier"]["confirmed_facts"] == valid_dossier()["confirmed_facts"]
    assert article["content"] == locale("zh")["html_content"]
    assert "quality_audit" not in article


def test_provider_fault_is_not_format_retry_and_keeps_actual_draft(agent_generator):
    ai = agent_generator
    payload = copy.deepcopy(ai.scripted.responses[0])
    del payload["translations"]["ko"]
    calls = script(ai, [payload, generator.TextModelError("provider unavailable")])
    with pytest.raises(generator.TextModelError) as error:
        run(ai)
    assert len(calls) == 2
    assert error.value.article["translations"] == payload["translations"]


@pytest.mark.parametrize("corrected", [True, False])
def test_deep_translation_json_obeys_format_budget_and_keeps_real_draft(agent_generator, corrected):
    ai = agent_generator
    payload = copy.deepcopy(ai.scripted.responses[0])
    del payload["translations"]["ko"]
    deep = '{"translations":{"ko":' + '[' * 1500 + '0' + ']' * 1500 + '}}'
    responses = [payload, deep, {"translations": {"ko": locale("ko")}} if corrected else deep]
    calls = script(ai, responses + ([finish_review()] if corrected else []))
    if corrected:
        article = run(ai)
        assert article["translations"]["ko"]["title"] == "ko"
        assert article["quality_audit"]["article_fingerprint"] == article_review_fingerprint(article)
    else:
        with pytest.raises(generator.LocaleRepairError) as error:
            run(ai)
        article = error.value.article
        assert article["translations"] == payload["translations"]
        assert article["content"] == payload["translations"]["zh"]["html_content"]
        assert article["research_dossier"]["confirmed_facts"] == valid_dossier()["confirmed_facts"]
        assert article["status"] == "draft" and "quality_audit" not in article
    assert len(calls) == (4 if corrected else 3)
    assert json.loads(calls[2]["prompt"])["format_feedback"]["code"] == "format-invalid"
    assert '[' * 1500 not in calls[2]["prompt"]
    assert all(call["attempt_limit"] == 1 for call in calls[1:3])


@pytest.mark.parametrize("lang", ["zh", "ja", "ko"])
@pytest.mark.parametrize("bad", [None, "not-a-locale-object", {}, {"title": "T", "meta_description": "M", "html_content": "<p></p>"}])
def test_structurally_incomplete_locale_is_repaired(agent_generator, lang, bad):
    ai = agent_generator
    payload = copy.deepcopy(ai.scripted.responses[0])
    payload["translations"][lang] = bad
    calls = script(ai, [payload, {"translations": {lang: locale(lang)}}, finish_review()])
    assert run(ai)["translations"][lang]["title"] == lang
    assert len(calls) == 3


@pytest.mark.parametrize("lang", ["en", "zh", "ja", "ko"])
@pytest.mark.parametrize("body", ['<p onclick="bad()">Fact.</p>', '<script>bad()</script>', '<iframe src="https://evil.example"></iframe>'])
def test_unsafe_original_locale_cannot_be_silently_retranslated(agent_generator, lang, body):
    ai = agent_generator
    payload = copy.deepcopy(ai.scripted.responses[0])
    payload["translations"][lang]["html_content"] = body
    payload["translations"][lang]["meta_description"] = ""
    calls = script(ai, [payload])
    with pytest.raises(policy.GenerationAuditError) as error:
        run(ai)
    assert len(calls) == 1
    assert error.value.article["translations"][lang]["html_content"] == body


def test_missing_english_fails_closed_with_real_chinese(agent_generator):
    ai = agent_generator
    payload = copy.deepcopy(ai.scripted.responses[0])
    del payload["translations"]["en"]
    calls = script(ai, [payload])
    with pytest.raises(policy.GenerationAuditError) as error:
        run(ai)
    assert len(calls) == 1
    assert error.value.article["content"] == payload["translations"]["zh"]["html_content"]


def test_complete_locale_controller_preserves_every_field_verbatim(agent_generator):
    translations = copy.deepcopy(agent_generator.scripted.responses[0]["translations"])
    translations["ko"]["excerpt"] = "Exact extra public text."
    original = copy.deepcopy(translations)
    calls = script(agent_generator, [])
    asyncio.run(agent_generator._translate_missing_locales(translations, "flash", valid_dossier()))
    assert translations == original and not calls


def test_locale_controller_itself_never_translates_unsafe_original_away(agent_generator):
    translations = copy.deepcopy(agent_generator.scripted.responses[0]["translations"])
    translations["ja"]["html_content"] = '<p onclick="bad()">Actual unsafe draft.</p>'
    original = copy.deepcopy(translations)
    calls = script(agent_generator, [{"translations": {"ja": locale("ja")}}])
    with pytest.raises(policy.GenerationAuditError, match="unsafe"):
        asyncio.run(agent_generator._translate_missing_locales(translations, "flash", valid_dossier()))
    assert not calls and translations == original


def test_legacy_translation_adapter_is_only_missing_ja_ko_controller(agent_generator):
    translations = copy.deepcopy(agent_generator.scripted.responses[0]["translations"])
    del translations["zh"]
    del translations["ko"]
    original_ja = copy.deepcopy(translations["ja"])
    calls = script(agent_generator, [{"translations": {"ko": locale("ko")}}])
    asyncio.run(agent_generator._translate_ja_ko(translations, "flash"))
    assert len(calls) == 1 and json.loads(calls[0]["prompt"])["target_locale"] == "ko"
    assert translations["ja"] == original_ja and "zh" not in translations


def test_publisher_never_rewrites_english_after_locale_budget_exhaustion(agent_generator, monkeypatch):
    import publisher
    offline_source_io(monkeypatch)
    monkeypatch.setattr(publisher, "HistorySession", generator.HistorySession)
    ai = agent_generator
    payload = copy.deepcopy(ai.scripted.responses[0])
    del payload["translations"]["zh"]
    calls = script(ai, [payload, {}, {}])
    async def research(_item, *, history_session):
        return valid_dossier()
    ai._research_candidate = research
    saved = []
    monkeypatch.setattr(publisher, "save_research_run", lambda *_args: 41)
    monkeypatch.setattr(publisher, "publish_article", lambda article: saved.append(article) or article)
    result = asyncio.run(publisher.process_candidate(candidate(), generator_factory=lambda: ai,
                                                     recent_articles=[], mark_processed=False))
    assert len(saved) == 1 and result is saved[0]
    assert len(calls) == 3
    assert [json.loads(call["prompt"])["target_locale"] for call in calls[1:]] == ["zh", "zh"]
    assert result["status"] == "draft" and result["research_run_id"] == 41
    assert result["translations"]["en"] == payload["translations"]["en"]
    assert result["content"] == payload["translations"]["en"]["html_content"]
    assert result["research_dossier"]["topic"] == valid_dossier()["topic"]
    assert "quality_audit" not in result


@pytest.mark.parametrize("field", ["title", "meta_description", "html_content", "excerpt"])
def test_wrong_typed_public_locale_fields_cannot_be_repaired_away(agent_generator, field):
    ai = agent_generator
    payload = copy.deepcopy(ai.scripted.responses[0])
    payload["translations"]["ja"][field] = 9
    calls = script(ai, [payload])
    with pytest.raises(policy.GenerationAuditError, match="fields must be text"):
        run(ai)
    assert len(calls) == 1


def test_gate_supported_htmlcontent_alias_cannot_hide_unsafe_original(agent_generator):
    ai = agent_generator
    payload = copy.deepcopy(ai.scripted.responses[0])
    original = {"title": "T", "meta_description": "M", "html_content": "",
                "htmlContent": "<script>bad()</script>"}
    payload["translations"]["ja"] = copy.deepcopy(original)
    calls = script(ai, [payload, {"translations": {"ja": locale("ja")}}, finish_review()])
    with pytest.raises(policy.GenerationAuditError, match="unsafe") as error:
        run(ai)
    assert len(calls) == 1
    assert error.value.article["translations"]["ja"] == original
    assert error.value.article["content"] == payload["translations"]["zh"]["html_content"]
    assert error.value.article["status"] == "draft" and "quality_audit" not in error.value.article


def test_gate_supported_htmlcontent_alias_has_same_type_validation(agent_generator):
    ai = agent_generator
    payload = copy.deepcopy(ai.scripted.responses[0])
    payload["translations"]["ja"]["htmlContent"] = {"not": "body"}
    calls = script(ai, [payload, finish_review()])
    with pytest.raises(policy.GenerationAuditError, match="fields must be text"):
        run(ai)
    assert len(calls) == 1


def test_recover_locale_text_preserves_all_existing_technical_body_aliases():
    from technical_publish_gate import _BODY_KEYS
    translations = {"ja": {key: f"<p>Actual {key} text.</p>" for key in _BODY_KEYS}}
    assert policy.recover_locale_text(translations) == translations


@pytest.mark.parametrize("marker", ["[IMAGE_img1]", "[image-img1]", "[ IMAGE img1 ]", "[ImAgE_ImG1]"])
def test_media_marker_variants_use_escaped_local_image_without_internal_alt(marker):
    translations = {"en": dict(locale("A & B \"title\""), html_content="<p>Fact.</p>" + marker)}
    policy.resolve_media_placeholders(translations, [{"id": "img1"}], {"img1": '/uploads/a"&.png'}, "")
    body = translations["en"]["html_content"]
    assert 'src="/uploads/a&quot;&amp;.png"' in body
    assert 'alt="A &amp; B &quot;title&quot;"' in body
    assert "img1" not in body and "[" not in body


@pytest.mark.parametrize("local", ["https://evil.example/a.png", "//evil.example/a.png", "/etc/a.png", "/uploads/../a.png", "/uploads/%2e%2e/a.png", ""])
def test_media_unknown_missing_and_nonlocal_markers_are_removed(local):
    translations = {"en": dict(locale("en"), html_content="<p>Fact.</p>[IMAGE_img1][image-img9][ IMAGE img3 ][trailer]")}
    policy.resolve_media_placeholders(translations, [{"id": "img1"}], {"img1": local, "img9": "/uploads/ignored.png"}, "")
    assert translations["en"]["html_content"] == "<p>Fact.</p>"


def test_empty_image_markers_are_removed_without_manufactured_media():
    translations = {"en": dict(locale("en"), html_content="<p>Fact.</p>[IMAGE][ IMAGE ][IMAGE_]")}
    policy.resolve_media_placeholders(translations, [], {}, "")
    assert translations["en"]["html_content"] == "<p>Fact.</p>"


@pytest.mark.parametrize("bad", ["not JSON", '{}'])
@pytest.mark.parametrize("model", ["glm-offline", "offline-model"])
def test_real_provider_adapter_has_only_two_requests_and_no_hidden_json_retry(monkeypatch, bad, model):
    from test_generator_routing import _offline_provider
    ai, calls = _offline_provider(monkeypatch, [bad, json.dumps({"translations": {"zh": locale("zh")}})])
    result = asyncio.run(ai._translate_locale("zh", locale("en"), valid_dossier(), model))
    assert result == locale("zh") and len(calls) == 2
    assert all(call["json"]["response_format"] == {"type": "json_object"} for call in calls)
    assert json.loads(calls[1]["json"]["messages"][1]["content"])["format_feedback"]["code"] == "format-invalid"


def test_valid_img1_filename_and_server_trailer_survive():
    body = '<p>Fact.</p><img src="/uploads/img1.jpg" alt="Visual">[TrAiLeR]'
    trailer = '<iframe src="https://www.youtube-nocookie.com/embed/abcdefghijk"></iframe>'
    translations = {"en": dict(locale("en"), html_content=body)}
    policy.resolve_media_placeholders(translations, [], {}, trailer)
    assert translations["en"]["html_content"] == body.replace("[TrAiLeR]", trailer)


def test_final_judge_receives_repaired_localized_placeholder_free_article(agent_generator):
    ai = agent_generator
    payload = copy.deepcopy(ai.scripted.responses[0])
    del payload["translations"]["zh"]
    payload["inline_images"] = [{"id": "img1", "source_url": "/uploads/raw.png"}]
    translated = dict(locale("zh"), html_content="<p>Confirmed.</p>[image-img1][IMAGE_img99][trailer]")
    calls = script(ai, [payload, {"translations": {"zh": translated}}, finish_review()])
    article = run(ai)
    assert '/uploads/raw.png' in article["content"] and "[" not in article["content"]
    assert json.loads(calls[-1]["prompt"])["article"]["content"] == article["content"]
    assert article["technical_publish_gate"]["eligible"]
    assert article["quality_audit"]["article_fingerprint"] == article_review_fingerprint(article)
