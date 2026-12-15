"""Fixed-input character measurements and update-preservation prompt contract."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import generation_policy
from agent_prompts import QUALITY_JUDGE_SYSTEM_PROMPT


def test_update_contract_preserves_correct_valuable_old_content():
    system,_=generation_policy.build_generation_prompts('Series','News','Source',{},
        research_dossier={'decision':'UPDATE_EXISTING','topic':'Series'})
    assert 'preserve still-correct, valuable existing content' in system
    assert 'preserve still-correct, valuable existing content' in QUALITY_JUDGE_SYSTEM_PROMPT
    assert 'zero tool' in QUALITY_JUDGE_SYSTEM_PROMPT


def test_measurement_uses_same_fixed_inputs_and_real_bounded_session(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'ops'))
    import measure_history_context as measurement

    # Exact Git blob c87d2c071fc1db8d92ce78bab4dd081043262291 from
    # 62e8ba0:automation/generation_policy.py. Stub only Git's transport so a
    # shallow checkout or Git-free image still executes both writers.
    baseline = Path(__file__).with_name('fixtures') / 'history_generation_policy_62e8ba0.py.txt'
    source = baseline.read_text(encoding='utf-8')  # git text mode also normalizes line endings
    assert hashlib.sha256(source.encode('utf-8')).hexdigest() == (
        'c4a2d0236cd079ea3db26a256bd39fba8b63da5dc5e9c2138e62e326686c06a6'
    )

    def git_show(args, *, cwd, capture_output, check, text, encoding):
        assert args == ['git', 'show', '62e8ba0:automation/generation_policy.py']
        assert Path(cwd) == measurement.ROOT and capture_output and check and text
        assert encoding == 'utf-8'
        return SimpleNamespace(stdout=source)

    monkeypatch.setattr(measurement, 'subprocess', SimpleNamespace(run=git_show))
    report=measurement.measure('62e8ba0')
    assert report['baseline_ref'] == '62e8ba0'
    assert report['units']=='characters' and report['inputs']['article_count']==347
    assert report['inputs']['target_body_chars']==100000
    assert report['inputs']['as_of']=='2026-10-31T12:00:00+00:00'
    for case in report['scenarios'].values():
        before,after=case['before'],case['after']
        assert before['history_rows_supplied']==347 and after['history_rows_supplied']==5
        assert after['search_count']==1 and after['candidate_count']<=10
        assert after['summary_json_chars']<=8000 and after['target_json_chars']<=12000
        for value in (before,after):
            assert value['total_chars']==value['system_chars']+value['user_chars']
    update=report['scenarios']['large_update']
    assert update['after']['target_truncated'] and update['after']['automatic_update_allowed'] is False
    assert update['before']['target_body_chars']==100000
    assert report==json.loads(json.dumps(report,ensure_ascii=False))
