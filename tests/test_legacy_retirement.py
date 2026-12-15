"""Retired business heuristics cannot become a fallback for the Agent pipeline."""
import ast
import inspect
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "automation"))
import generation_policy as policy


@pytest.mark.parametrize("module", [
    "content_quality_score", "article_quality_screen", "editorial_admission",
    "quality_check", "researcher", "auto_gap_generator",
])
def test_old_business_modules_are_removed(module):
    assert not (ROOT / "automation" / f"{module}.py").exists()


@pytest.mark.parametrize("symbol", [
    "assess_article_quality_gate", "enforce_article_quality_gate", "build_editorial_brief",
])
def test_old_policy_entry_points_are_removed(symbol):
    assert not hasattr(policy, symbol)


def test_generator_has_no_legacy_writer_or_research_import():
    tree = ast.parse((ROOT / "automation" / "generator.py").read_text(encoding="utf-8"))
    assert not any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and node.name == "_generate_article_legacy" for node in ast.walk(tree))
    assert not any(isinstance(node, ast.ImportFrom) and node.module == "researcher"
                   for node in ast.walk(tree))


def test_publisher_has_no_legacy_same_event_compatibility_import():
    tree = ast.parse((ROOT / "automation" / "publisher.py").read_text(encoding="utf-8"))
    assert not any(isinstance(node, ast.ImportFrom) and node.module == "generation_policy"
                   and any(name.name == "find_existing_event_match" for name in node.names)
                   for node in ast.walk(tree))


def test_missing_dossier_fails_closed_instead_of_using_old_writer_prompt():
    with pytest.raises(policy.GenerationAuditError, match="research_dossier"):
        policy.build_generation_prompts("Seed", "新闻资讯", "Clue", {})


def test_writer_uses_dossier_without_retired_admission_context():
    assert "editorial_admission" not in inspect.signature(policy.build_generation_prompts).parameters
    system, user = policy.build_generation_prompts(
        "Seed", "新闻资讯", "Clue", {}, research_dossier={"topic": "Verified topic"},
    )
    request = json.loads(user)
    assert request["research_dossier"] == {"topic": "Verified topic"}
    assert "editorial_admission_reference" not in request
    from agent_prompts import WRITER_SYSTEM_PROMPT
    assert system == WRITER_SYSTEM_PROMPT


def test_retirement_retains_source_and_unsafe_html_validation():
    payload = {"translations": {lang: {"title": "Title", "meta_description": "Description",
               "html_content": '<p onclick="steal()">Visible text</p>'}
               for lang in ("en", "zh")}}
    with pytest.raises(policy.GenerationAuditError, match="unsafe HTML"):
        policy.parse_generated_payload(json.dumps(payload), agentic=True)
    with pytest.raises(policy.GenerationAuditError, match="outside the supplied sources"):
        policy.validate_claim_evidence_sources(
            {"claim_evidence": [{"claim": "Fact", "status": "confirmed",
                                  "evidence": "https://example.com/invented"}]},
            "https://example.com/source", allowed_source_urls={"https://example.com/source"},
        )
