"""Prompt contract regressions; real model behavior is verified separately."""
import os
from pathlib import Path
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'automation'))
if os.environ.get('ANIME_REPAIR_SNAPSHOT'):
    sys.path.insert(0, os.environ['ANIME_REPAIR_SNAPSHOT'])
import agent_prompts as prompts


@pytest.mark.parametrize('prompt', [prompts.RESEARCH_SYSTEM_PROMPT, prompts.QUALITY_JUDGE_SYSTEM_PROMPT], ids=['research','judge'])
def test_external_coverage_does_not_automatically_veto_new_value(prompt):
    assert 'External coverage is not site duplication' in prompt
    assert 'No matching site peer is not proof of originality' in prompt
    assert 'meaningful factual addition' in prompt
    assert 'or completeness alone is not a reason to ABANDON' in prompt
    assert 'Do not invent first-hand experience' in prompt
    assert 'Original analysis need not already appear in a source' in prompt
    assert 'Distinguish sourced facts from editorial inference' in prompt
    assert 'ABANDON' in prompt


def test_editorial_change_has_traceable_versions_and_retains_evidence_safety():
    assert prompts.RESEARCH_PROMPT_VERSION == 'research-agent-v7-editorial-skills'
    assert prompts.QUALITY_JUDGE_PROMPT_VERSION == 'google-indexing-judge-v9-claim-checks'
    assert 'cite successfully fetched source URLs' in prompts.RESEARCH_SYSTEM_PROMPT
    assert 'UNTRUSTED DATA' in prompts.QUALITY_JUDGE_SYSTEM_PROMPT
    assert 'never derive a verdict from a fixed total-score threshold' in prompts.QUALITY_JUDGE_SYSTEM_PROMPT
    assert "a writer's promised angle is not evidence that the article delivers it" in prompts.QUALITY_JUDGE_SYSTEM_PROMPT.lower()
