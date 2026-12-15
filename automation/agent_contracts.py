"""Validation contracts shared by the research and quality-review agents."""

from __future__ import annotations

import copy
import datetime as _datetime
import json
import math
import re
from collections.abc import Mapping
from typing import Any, Dict


DIMENSION_WEIGHTS = {
    "evidence": 25,
    "intent": 15,
    "originality": 15,
    "depth": 15,
    "structure": 10,
    "on_page": 10,
    "localization_media": 10,
}

RESEARCH_DECISIONS = frozenset({"WRITE_NEW", "UPDATE_EXISTING", "ABANDON"})
QUALITY_VERDICTS = frozenset({"SHIP", "REVIEW", "BLOCK"})
RECOMMENDED_ACTIONS = frozenset(
    {"PUBLISH", "REVISE", "UPDATE_EXISTING", "ABANDON"}
)
MODEL_VERSION = "ai-indexing-judge-v1"

_JSON_FENCE_RE = re.compile(r"\A\s*```json\s*\r?\n(?P<body>.*?)\r?\n```\s*\Z", re.I | re.S)
_SITE_SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_DOSSIER_TEXT_FIELDS = (
    "topic",
    "primary_search_intent",
    "audience",
    "unique_angle",
    "reasoning_summary",
)
_DOSSIER_LIST_FIELDS = ("confirmed_facts", "uncertainties", "sources")


class AgentContractError(ValueError):
    """Raised when an agent response does not satisfy its public contract."""


def _reject_json_constant(value: str) -> None:
    raise AgentContractError(f"non-standard JSON number is not allowed: {value}")


def _reject_duplicate_keys(pairs: list) -> Dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise AgentContractError(f"duplicate JSON key is not allowed: {key}")
        result[key] = value
    return result


def parse_json_object(payload: Any) -> Dict[str, Any]:
    """Return a detached JSON object from a mapping or a pure JSON response."""

    if isinstance(payload, Mapping):
        return copy.deepcopy(dict(payload))
    if not isinstance(payload, str):
        raise AgentContractError("agent response must be a JSON object")

    text = payload.strip()
    fence = _JSON_FENCE_RE.fullmatch(text)
    if fence:
        text = fence.group("body").strip()
    try:
        parsed = json.loads(
            text,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_reject_duplicate_keys,
        )
    except AgentContractError:
        raise
    except (TypeError, ValueError) as exc:
        raise AgentContractError("agent response is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise AgentContractError("agent response must be a JSON object")
    return parsed


def _required_text(data: Mapping[str, Any], field: str) -> str:
    value = data.get(field)
    if not isinstance(value, str) or not value.strip():
        raise AgentContractError(f"{field} must be a non-empty string")
    return value.strip()


def _required_list(data: Mapping[str, Any], field: str) -> list:
    value = data.get(field)
    if not isinstance(value, list):
        raise AgentContractError(f"{field} must be a list")
    return copy.deepcopy(value)


def _normalize_slug(value: Any) -> Any:
    if value is None:
        return None
    if not isinstance(value, str):
        raise AgentContractError("existing_article_slug must be a string or null")
    normalized = value.strip()
    return normalized or None


def validate_research_dossier(payload: Any) -> Dict[str, Any]:
    """Validate and normalize a research-agent dossier."""

    dossier = parse_json_object(payload)
    decision = _required_text(dossier, "decision")
    if decision not in RESEARCH_DECISIONS:
        raise AgentContractError(
            "decision must be WRITE_NEW, UPDATE_EXISTING, or ABANDON"
        )

    result = copy.deepcopy(dossier)
    result["decision"] = decision
    for field in _DOSSIER_TEXT_FIELDS:
        result[field] = _required_text(dossier, field)
    for field in _DOSSIER_LIST_FIELDS:
        result[field] = _required_list(dossier, field)

    result["existing_article_slug"] = _normalize_slug(
        dossier.get("existing_article_slug")
    )
    if decision == "UPDATE_EXISTING" and not result["existing_article_slug"]:
        raise AgentContractError(
            "UPDATE_EXISTING requires a non-empty existing_article_slug"
        )
    if decision == "UPDATE_EXISTING" and not _SITE_SLUG_RE.fullmatch(
        result["existing_article_slug"]
    ):
        raise AgentContractError(
            "existing_article_slug must be a lowercase site slug"
        )
    if decision != "ABANDON" and not result["sources"]:
        raise AgentContractError("non-ABANDON dossiers require at least one source")
    return result


def _validate_dimension(name: str, value: Any) -> Dict[str, Any]:
    if not isinstance(value, Mapping):
        raise AgentContractError(f"dimension {name} must be an object")

    score = value.get("score")
    if (
        isinstance(score, bool)
        or not isinstance(score, (int, float))
        or score < 0
        or score > 100
        or not math.isfinite(score)
    ):
        raise AgentContractError(f"dimension {name} score must be a number from 0 to 100")

    reason = value.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise AgentContractError(f"dimension {name} reason must be a non-empty string")

    evidence = value.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        raise AgentContractError(f"dimension {name} evidence must be a non-empty list")

    return {
        "score": int(score),
        "max": DIMENSION_WEIGHTS[name],
        "reason": reason.strip(),
        "evidence": copy.deepcopy(evidence),
    }


def _utc_iso_z() -> str:
    return (
        _datetime.datetime.now(_datetime.timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def validate_quality_judgment(payload: Any) -> Dict[str, Any]:
    """Validate a quality-agent judgment and emit the legacy score shape."""

    judgment = parse_json_object(payload)
    verdict = _required_text(judgment, "verdict")
    if verdict not in QUALITY_VERDICTS:
        raise AgentContractError("verdict must be SHIP, REVIEW, or BLOCK")

    action = _required_text(judgment, "recommended_action")
    if action not in RECOMMENDED_ACTIONS:
        raise AgentContractError(
            "recommended_action must be PUBLISH, REVISE, UPDATE_EXISTING, or ABANDON"
        )

    raw_dimensions = judgment.get("dimensions")
    if not isinstance(raw_dimensions, Mapping):
        raise AgentContractError("dimensions must be an object")
    if any(not isinstance(name, str) for name in raw_dimensions):
        raise AgentContractError("dimensions keys must be strings")
    expected = set(DIMENSION_WEIGHTS)
    actual = set(raw_dimensions)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        details = []
        if missing:
            details.append("missing " + ", ".join(missing))
        if extra:
            details.append("extra " + ", ".join(extra))
        raise AgentContractError("dimensions must contain exactly seven keys: " + "; ".join(details))

    dimensions = {
        name: _validate_dimension(name, raw_dimensions[name])
        for name in DIMENSION_WEIGHTS
    }
    required_changes = _required_list(judgment, "required_changes")

    if verdict == "SHIP" and (required_changes or action != "PUBLISH"):
        raise AgentContractError(
            "SHIP requires no required_changes and recommended_action PUBLISH"
        )
    if verdict == "REVIEW" and action != "REVISE":
        raise AgentContractError("REVIEW requires recommended_action REVISE")
    if verdict == "BLOCK" and action not in {"UPDATE_EXISTING", "ABANDON"}:
        raise AgentContractError(
            "BLOCK requires recommended_action UPDATE_EXISTING or ABANDON"
        )

    indexing_value_summary = _required_text(judgment, "indexing_value_summary")
    weighted_total = sum(
        dimensions[name]["score"] * weight / 100
        for name, weight in DIMENSION_WEIGHTS.items()
    )

    return {
        "score": math.floor(weighted_total),
        "verdict": verdict,
        "dimensions": dimensions,
        "vetoes": [],
        "reasons": [indexing_value_summary],
        "top_fixes": [str(item) for item in required_changes],
        "model_version": MODEL_VERSION,
        "evaluated_at": _utc_iso_z(),
        "cap_applied": False,
        "required_changes": required_changes,
        "indexing_value_summary": indexing_value_summary,
        "recommended_action": action,
        "judge_evidence": {
            name: copy.deepcopy(value["evidence"])
            for name, value in dimensions.items()
        },
    }


__all__ = [
    "AgentContractError",
    "DIMENSION_WEIGHTS",
    "MODEL_VERSION",
    "parse_json_object",
    "validate_quality_judgment",
    "validate_research_dossier",
]
