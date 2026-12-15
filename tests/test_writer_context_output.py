"""Regressions for the real oversized writer request and misplaced locale bodies."""
import copy
from datetime import date
import json
import os
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'automation'))
if os.environ.get('ANIME_REPAIR_SNAPSHOT'):
    sys.path.insert(0, os.environ['ANIME_REPAIR_SNAPSHOT'])
from generation_policy import (build_generation_prompts, parse_generated_payload,
                               validate_claim_evidence_sources, GenerationAuditError)


def prompts(peers=None, dossier=None, feedback='', **kwargs):
    return build_generation_prompts(
        'Release dates', '新闻资讯', 'Official source facts remain intact.', {},
        recent_articles=peers, source_url='https://example.com/official',
        research_dossier=dossier or {'topic': 'Release dates', 'confirmed_facts': ['January 16–19']},
        generation_feedback=feedback,
        **kwargs,
    )


def history(count=347):
    return [{'slug': f'old-{i}', 'title': f'Old article {i}', 'date': date(2026, 10, 8),
             'category': '新闻资讯', 'excerpt': 'Summary ' * 100,
             'content': '<p>' + 'Historical body ' * 1000 + '</p>',
             'translations': {locale: {'title': 'Translated title', 'html_content': '全文' * 4000}
                              for locale in ('en', 'zh', 'ja', 'ko')}} for i in range(count)]


def test_huge_history_is_bounded_at_writer_boundary_without_mutation():
    peers = history()
    original = copy.deepcopy(peers)
    _, raw = prompts(peers)
    request = json.loads(raw)
    assert len(json.dumps(request['related_articles'], ensure_ascii=False)) <= 8000
    assert len(request['related_articles']) <= 10
    assert len(raw) < 65000
    assert all('content' not in p and 'translations' not in p for p in request['related_articles'])
    assert request['related_articles_context']['omitted_count'] > 0
    assert request['research_dossier']['confirmed_facts'] == ['January 16–19']
    assert request['seed_clue']['text_content'] == 'Official source facts remain intact.'
    assert peers == original


def test_research_selected_old_article_is_prioritized_and_bounded():
    _, raw = prompts(history(), {'topic': 'Release dates', 'existing_article_slug': 'old-346'},
                     update_target={'slug': 'old-346', 'content': 'Historical body ' * 1000,
                                    'date': date(2026, 10, 8)})
    request = json.loads(raw)
    selected = request['related_articles'][0]
    assert selected['slug'] == 'old-346'
    assert 'content_excerpt' not in selected and 'content' not in selected
    assert request['update_target']['content'].startswith('Historical body')
    assert request['update_target']['truncated'] is True
    assert selected['date'] == '2026-10-08'
    assert len(json.dumps(request['related_articles'], ensure_ascii=False)) <= 8000
    assert len(json.dumps(request['update_target'], ensure_ascii=False)) <= 12000


def test_serialized_budget_counts_escaping_and_unicode():
    peers = [{'slug': f'old-{i}', 'title': '"\\\n动画' * 200,
              'excerpt': '"\\\n摘要' * 200} for i in range(500)]
    request = json.loads(prompts(peers)[1])
    assert len(json.dumps(request['related_articles'], ensure_ascii=False)) <= 8000
    context = request['related_articles_context']
    assert context['included_count'] == len(request['related_articles'])
    assert context['included_count'] + context['omitted_count'] == 500


def test_empty_history_has_explicit_context_metadata():
    request = json.loads(prompts()[1])
    assert request['related_articles'] == []
    assert request['related_articles_context']['total_count'] == 0


def test_legacy_recent_rows_are_not_lookup_proof_or_implicit_body_authorization():
    peers = history(1)
    peers[0]['unknown'] = object()
    request = json.loads(prompts(peers, {'topic': 'Follow-up', 'existing_article_slug': 'old-0',
                                      'research_actions': object()})[1])
    assert 'update_target' not in request
    assert 'research_actions' not in request['research_dossier']
    assert request['related_articles_context']['status'] == 'not_searched'
    assert 'Historical body' not in json.dumps(request)


def test_explicit_history_context_is_bounded_and_preserves_lookup_state():
    request = json.loads(prompts(history(), history_context={
        'status': 'ok', 'search_count': 1, 'terms': ['Frieren'],
        'articles': [{'slug': 'matched', 'title': 'Frieren', 'excerpt': 'Matched summary'}],
    })[1])
    assert [row['slug'] for row in request['related_articles']] == ['matched']
    assert request['related_articles_context']['status'] == 'ok'
    assert request['related_articles_context']['search_count'] == 1


@pytest.mark.parametrize('metadata', [
    {'status': 'x' * 50000}, {'status': object()}, {'search_count': True},
    {'search_count': -1}, {'search_count': '1'}, {'search_count': 10 ** 100},
])
def test_history_lookup_metadata_cannot_bypass_transport_budget(metadata):
    with pytest.raises((TypeError, ValueError)):
        prompts(history_context=dict({'articles': []}, **metadata))


def test_history_total_serialized_budget_includes_escaped_search_terms():
    _, raw = prompts(history_context={
        'status': 'ok', 'search_count': 1, 'terms': ['\x00' * 80] * 8,
        'articles': [{'slug': 'x' * 7400, 'title': 't' * 200, 'excerpt': 'e' * 240}],
    }, update_target={'slug': 'selected', 'content': 'body' * 5000})
    request = json.loads(raw)
    actual = {key: request[key] for key in ('related_articles', 'related_articles_context', 'update_target')}
    assert len(json.dumps(actual, ensure_ascii=False)) <= 24000
    assert request['related_articles_context']['terms_omitted_count'] > 0


@pytest.mark.parametrize('length', [201, 255])
def test_long_canonical_slug_is_preserved_exactly(length):
    slug = 'a' * length
    request = json.loads(prompts([{'slug': slug, 'title': 'Prior article'}],
                                {'topic': 'Follow-up', 'existing_article_slug': slug})[1])
    assert request['related_articles'][0]['slug'] == slug


def test_writer_contract_contains_parseable_bilingual_example_and_retry_paths():
    system, raw = prompts(feedback='Generated en article is incomplete.')
    example, _ = json.JSONDecoder().raw_decode(system[system.index('{'):])
    parsed = parse_generated_payload(json.dumps(example), agentic=True)
    for locale in ('en', 'zh'):
        assert parsed['translations'][locale]['html_content'].strip()
        assert f'translations.{locale}.html_content' in system
    assert 'Top-level html_content is not a substitute' in system
    assert 'never remove translations on retry' in system
    assert json.loads(raw)['generation_feedback'] == 'Generated en article is incomplete.'


def test_writer_example_demonstrates_exact_evidence_field_not_evidence_url():
    system, _ = prompts()
    example, _ = json.JSONDecoder().raw_decode(system[system.index('{'):])
    assert example['claim_evidence'], 'An empty example leaves evidence field nesting ambiguous'
    claim = example['claim_evidence'][0]
    assert set(claim) == {'claim', 'evidence', 'status'}
    assert isinstance(claim['evidence'], str)
    assert claim['status'] == 'confirmed'
    validate_claim_evidence_sources(example, claim['evidence'], allowed_source_urls={claim['evidence']})
    assert 'claim_evidence[].evidence' in system
    assert 'Do not use evidence_url, source_url or source_urls as output evidence keys' in system


@pytest.mark.parametrize('translations', [None, {'en': {'title': 'Title', 'meta_description': 'Description'},
                                              'zh': {'title': '标题', 'meta_description': '描述'}}])
def test_top_level_body_does_not_bypass_required_locales(translations):
    payload = {'html_content': '<p>Real body in the wrong place.</p>', 'translations': translations}
    with pytest.raises(GenerationAuditError):
        parse_generated_payload(json.dumps(payload), agentic=True)
