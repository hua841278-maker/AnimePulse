"""Database-shaped writer context must survive strict JSON encoding."""
import copy
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'automation'))
if os.environ.get('ANIME_REPAIR_SNAPSHOT'):
    sys.path.insert(0, os.environ['ANIME_REPAIR_SNAPSHOT'])
from generation_policy import build_generation_prompts


def writer_request(recent):
    return build_generation_prompts(
        title='New trailer and staff', category='new_anime', text_content='A source clue',
        settings={}, recent_articles=recent, source_url='https://example.com/news',
        research_dossier={'topic': 'Trailer and staff announcement'},
        now=lambda: datetime(2026, 10, 9, 6, 0, tzinfo=timezone.utc),
    )[1]


@pytest.mark.parametrize('value', [
    date(2026, 10, 8),
    datetime(2026, 10, 8, 12, 34, 56),
    datetime(2026, 10, 8, 12, 34, 56, tzinfo=timezone.utc),
])
def test_related_article_database_dates_are_iso_strings(value):
    recent = [{'slug': 'old-news', 'date': value, 'title': '旧报道', 'content': '<p>Facts</p>'}]
    original = copy.deepcopy(recent)
    request = json.loads(writer_request(recent))
    assert request['related_articles'][0]['date'] == value.isoformat()
    assert request['related_articles'][0]['slug'] == 'old-news'
    assert request['related_articles'][0]['title'] == '旧报道'
    assert 'content' not in request['related_articles'][0]
    assert recent == original
    assert recent[0]['date'] is value


def test_string_dates_survive_compaction_and_input_json_values_are_not_mutated():
    recent = [{'date': '2026-10-08', 'count': 2, 'enabled': True, 'missing': None}]
    original = copy.deepcopy(recent)
    assert json.loads(writer_request(recent))['related_articles'][0]['date'] == '2026-10-08'
    assert recent == original


def test_unsupported_objects_in_retained_fields_still_raise_type_error():
    with pytest.raises(TypeError, match='history public data must be JSON serializable'):
        writer_request([{'date': object()}])


def test_unrecognized_history_metadata_is_not_sent_to_the_writer():
    request = json.loads(writer_request([{'title': 'Verified title', 'invalid': object()}]))
    assert request['related_articles'][0]['title'] == 'Verified title'
    assert 'invalid' not in request['related_articles'][0]
