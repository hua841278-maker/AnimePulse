"""Writer transport keeps identities intact, peers small, and body access explicit."""

import copy
from datetime import date
import json

import pytest

import article_history
import generation_policy


def context(peers, **kwargs):
    builder = getattr(article_history, "build_history_context", None)
    assert callable(builder), "bounded history context builder missing"
    return builder(peers, **kwargs)


def size(value):
    return len(json.dumps(value, ensure_ascii=False))


def rows(count=347):
    return [{"slug": "old-%d" % i, "title": "动画" * 300, "date": date(2026, 1, 1),
             "category": "news" * 100, "excerpt": "摘要" * 400,
             "content": "PRIVATE" * 10000,
             "translations": {code: {"html_content": "PRIVATE" * 1000} for code in ("en", "zh", "ja", "ko")}}
            for i in range(count)]


def assert_bounded(result):
    assert len(result["related_articles"]) <= 10
    assert size(result["related_articles"]) <= 8000
    assert size(result.get("update_target")) <= 12000
    assert size(result) <= 24000
    meta = result["related_articles_context"]
    assert meta["included_count"] == len(result["related_articles"])
    assert meta["included_count"] + meta["omitted_count"] == meta["total_count"]
    assert meta["summary_chars"] == size(result["related_articles"])
    assert meta["target_chars"] == (size(result["update_target"]) if "update_target" in result else 0)
    assert "not complete" in meta["note"].lower()


def test_huge_multilingual_history_is_detached_and_summary_only():
    peers = rows()
    original = copy.deepcopy(peers)
    result = context(peers)
    assert_bounded(result)
    assert result["related_articles_context"]["total_count"] == 347
    assert "PRIVATE" not in json.dumps(result)
    assert "update_target" not in result
    for peer in result["related_articles"]:
        assert len(peer["excerpt"]) <= 240 and len(peer["title"]) <= 200 and len(peer["category"]) <= 80
    assert peers == original


def test_unknown_non_json_bodies_are_not_inspected_or_serialized():
    poison = object()
    result = context([{"slug": "real", "title": "Title", "content": poison,
                       "translations": poison, "unknown": poison}])
    assert result["related_articles"][0]["excerpt"] == ""
    assert_bounded(result)


def test_repeated_real_identity_is_included_once_and_counted_as_omitted():
    result = context([{"slug": "same", "title": "First"}, {"slug": "same", "title": "Repeated"}])
    assert result["related_articles"] == [{"slug": "same", "title": "First", "excerpt": ""}]
    assert result["related_articles_context"]["omitted_count"] == 1


def test_necessary_public_field_invalid_json_still_fails():
    with pytest.raises((TypeError, ValueError)):
        context([{"slug": "real", "date": object()}])


def test_oversized_identity_omits_entire_peer_without_clipping():
    slug = "a" * 9000
    result = context([{"slug": slug, "url": "https://site/" + slug}, {"slug": "real"}])
    assert [peer["slug"] for peer in result["related_articles"]] == ["real"]
    assert result["related_articles_context"]["omitted_count"] == 1
    assert_bounded(result)


@pytest.mark.parametrize("body", ["动画" * 30000, '\\"\n\t\x00' * 10000], ids=["unicode", "escaped"])
def test_explicit_target_body_is_fit_by_serialized_size_not_raw_characters(body):
    target = {"slug": "old-346", "title": "Selected", "content": body,
              "updated_at": object(), "translations": object()}
    result = context(rows(), target=target)
    assert_bounded(result)
    public = result["update_target"]
    assert public["slug"] == "old-346" and public["content"] == body[:len(public["content"]) ]
    assert public["truncated"] is True
    assert result["related_articles_context"]["target_truncated"] is True
    assert "updated_at" not in public and "translations" not in public
    assert target["content"] == body


def test_target_none_or_oversized_identity_never_uses_recent_body():
    for target in (None, {"slug": "x" * 13000, "content": "explicit"}):
        result = context(rows(1), target=target)
        assert "update_target" not in result
        assert "PRIVATE" not in json.dumps(result)
        assert_bounded(result)
    assert context([], target={"slug": "x" * 13000})["related_articles_context"]["target_truncated"]


def test_unclipped_slug_and_url_survive_unicode_escaping_budgets():
    peers = [{"slug": "long-" + "x" * 400, "url": "https://site/a%20b", "title": '\\"\n动画' * 300,
              "excerpt": '\\"\n摘要' * 300} for _ in range(30)]
    result = context(peers)
    assert_bounded(result)
    assert result["related_articles"][0]["slug"] == peers[0]["slug"]
    assert result["related_articles"][0]["url"] == peers[0]["url"]


def test_dossier_context_filters_trace_not_current_facts_and_is_detached():
    builder = getattr(generation_policy, "writer_dossier_context", None)
    assert callable(builder), "writer dossier projection missing"
    dossier = {"decision": "WRITE_NEW", "topic": "Topic", "confirmed_facts": ["Fact" * 3000],
               "sources": [{"url": "https://official/", "text": "Evidence"}],
               "uncertainties": ["Unknown"], "research_actions": object(), "unknown": object(),
               "prompt_version": "research-v5", "research_model": "model"}
    result = builder(dossier)
    assert result["confirmed_facts"] == dossier["confirmed_facts"]
    assert "research_actions" not in result and "unknown" not in result
    assert result["prompt_version"] == "research-v5" and result["research_model"] == "model"
    result["confirmed_facts"].append("mutation")
    assert len(dossier["confirmed_facts"]) == 1
    with pytest.raises((TypeError, ValueError)):
        builder({"confirmed_facts": [object()]})
