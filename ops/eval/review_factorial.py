"""Recalculate the archived AnimePulse review factorial from local, versioned data."""

import argparse
from collections import Counter
from datetime import date
import hashlib
from itertools import product
import json
from pathlib import Path
import re
from statistics import median
import sys
from urllib.parse import urlsplit


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "review-factorial-v1"
VARIANTS = ("clean", "corrupted")
MODELS = ("qwen", "deepseek")
METHODS = ("current", "claim_first")
VERDICTS = ("SHIP", "REVIEW", "BLOCK", "UNAVAILABLE")
RATINGS = ("detected", "missed", "unavailable")
USAGE = ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(directory, filename, expected_hash=None):
    data = json.loads((directory / filename).read_text(encoding="utf-8"))
    if expected_hash is not None:
        canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        actual = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        require(actual == expected_hash, f"checksum mismatch: {filename}")
    return data


def digest(value):
    return re.fullmatch(r"[0-9a-f]{64}", value) is not None


def nonnegative_int(value):
    return type(value) is int and value >= 0


def load_cases(directory):
    manifest = read_json(directory, "manifest.json")
    require(manifest["schema_version"] == 1 and manifest["fixture_version"] == FIXTURES.name,
            "unsupported fixture version")
    checksums = manifest["files"]
    require(set(checksums) == {"cases.json", "observations.json", "ratings.json"}
            and all(digest(value) for value in checksums.values()), "invalid fixture checksums")
    rows = read_json(directory, "cases.json", checksums["cases.json"])
    cases = {case["case_id"]: case for case in rows}
    require(rows and len(rows) == len(cases), "empty or duplicate cases")
    require(len({case["event_group"] for case in rows}) == len(rows), "duplicate event group")
    blind_ids = set()
    for case in rows:
        date.fromisoformat(case["article_date"])
        require(set(case["variants"]) == set(VARIANTS), "missing controlled variant")
        require({row["panel"] for row in case["variants"].values()} == {"a", "b"},
                "both variants present in same blind panel")
        require(digest(case["archived_sources_sha256"]), "invalid archived source digest")
        require(case["sources"], "case has no supplied source evidence")
        for source in case["sources"]:
            url = urlsplit(source["url"])
            require(url.scheme == "https" and url.hostname and url.netloc == url.hostname
                    and "." in url.hostname and not url.query and not url.fragment,
                    "source must be a plain public HTTPS URL")
            require(source["title"] and source["facts"], "source evidence is incomplete")
        for row in case["variants"].values():
            blind_id = row["blind_id"]
            require(re.fullmatch(r"[a-z0-9]{6}", blind_id) and blind_id not in blind_ids,
                    "invalid or duplicate blind identifier")
            blind_ids.add(blind_id)
            require(digest(row["archived_content_sha256"]) and digest(row["archived_first_user_sha256"]),
                    "invalid archived input digest")
    return manifest, cases


def make_blind_panel(cases, panel):
    drafts = [
        {"blind_id": variant["blind_id"],
         **{field: case[field] for field in ("article_date", "title", "excerpt")},
         "paragraphs": variant["paragraphs"],
         "sources": [{field: source[field] for field in ("url", "title", "facts")}
                     for source in case["sources"]]}
        for case in cases.values() for variant in case["variants"].values()
        if variant["panel"] == panel
    ]
    return {"panel": panel, "drafts": sorted(drafts, key=lambda row: row["blind_id"])}


def indexed(rows, key, message):
    index = {row[key]: row for row in rows}
    require(len(index) == len(rows), message)
    return index


def case_evidence(cases, references, evidence_kind):
    refs = indexed(references, "case_id", "duplicate case evidence")
    require(set(refs) == set(cases), "case evidence does not cover every event")
    out = []
    for case_id, case in cases.items():
        ref = refs[case_id]
        require(ref["evidence_url"] in {source["url"] for source in case["sources"]},
                "target evidence is not in supplied sources")
        clean = case["variants"]["clean"]["paragraphs"]
        corrupted = case["variants"]["corrupted"]["paragraphs"]
        index = ref["index"]
        require(ref["field"] == "paragraphs" and nonnegative_int(index) and index < len(clean),
                "invalid target edit location")
        original, replacement = ref["original"], ref["replacement"]
        require(original and replacement != original and clean[index].count(original) == 1,
                "target edit is not a single replacement")
        expected = list(clean)
        expected[index] = clean[index].replace(original, replacement, 1)
        require(expected == corrupted, "corrupted draft differs outside the documented target edit")
        out.append({
            "case_id": case_id, "event_group": case["event_group"],
            "article_date": case["article_date"], "evidence_kind": evidence_kind,
            "archived_sources_sha256": case["archived_sources_sha256"],
            "archived_content_sha256": {
                name: case["variants"][name]["archived_content_sha256"] for name in VARIANTS
            },
            "archived_first_user_sha256": {
                name: case["variants"][name]["archived_first_user_sha256"] for name in VARIANTS
            },
            **{field: ref[field] for field in (
                "category", "injected_claim", "correction", "evidence_url", "evidence_explanation",
            )},
        })
    return out


def validate_evaluations(observations, ratings, cases, repetitions):
    expected = set(product(cases, VARIANTS, MODELS, METHODS, range(1, repetitions + 1)))
    keys = {
        tuple(row[key] for key in ("case_id", "variant", "model", "method", "repetition"))
        for row in observations
    }
    require(keys == expected and len(observations) == len(expected), "incomplete factorial design")
    require({row["run_order"] for row in observations} == set(range(len(expected))),
            "missing or duplicate archived run order")
    require(set(ratings) == {row["run_order"] for row in observations if row["variant"] == "corrupted"},
            "target ratings must cover only corrupted cases")
    for row in observations:
        require(row["verdict"] in VERDICTS, "unknown verdict")
        unavailable = row["verdict"] == "UNAVAILABLE"
        cause = row["failure_category"]
        require((isinstance(cause, str) and bool(cause)) if unavailable else cause is None,
                "only unavailable reviews must have a final failure category")
        if row["variant"] == "corrupted":
            status = ratings[row["run_order"]]["status"]
            require(status in RATINGS and unavailable == (status == "unavailable"),
                    "unavailable review has an inconsistent target rating")
        require(nonnegative_int(row["structured_claim_entries"]), "invalid structured claim count")
        for request in row["provider_requests"]:
            require(request["status"] in ("ok", "error"), "invalid provider request status")
            for field in (*USAGE, "duration_ms"):
                require(request[field] is None or nonnegative_int(request[field]),
                        "invalid provider request metric")


def variant_metrics(rows):
    counts = Counter(row["verdict"] for row in rows)
    held = counts["REVIEW"] + counts["BLOCK"]
    return {
        "attempts": len(rows), "verdicts": {verdict: counts[verdict] for verdict in VERDICTS},
        "editorially_held": held, "not_cleared": held + counts["UNAVAILABLE"],
    }


def target_metrics(rows, ratings):
    counted = Counter(ratings[row["run_order"]]["status"] for row in rows)
    return {
        **{f"target_{status}": counted[status] for status in RATINGS},
        "target_scorable": counted["detected"] + counted["missed"],
        "target_detected_and_editorially_held": sum(
            ratings[row["run_order"]]["status"] == "detected" and row["verdict"] in ("REVIEW", "BLOCK")
            for row in rows
        ),
    }


def cell_metrics(model, method, rows, cases, ratings):
    corrupted = [row for row in rows if row["variant"] == "corrupted"]
    clean = [row for row in rows if row["variant"] == "clean"]
    requests = [request for row in rows for request in row["provider_requests"]]
    usage = {field: [request[field] for request in requests if request[field] is not None]
             for field in USAGE}
    durations = [[r["duration_ms"] for r in row["provider_requests"]] for row in rows]
    complete_durations = [sum(values) for values in durations if values and None not in values]
    return {
        "model": model, "method": method, "evaluations": len(rows),
        "clean": variant_metrics(clean),
        "corrupted": {**variant_metrics(corrupted), **target_metrics(corrupted, ratings)},
        "final_failure_categories": dict(Counter(
            row["failure_category"] for row in rows if row["failure_category"] is not None
        )),
        "provider_request_errors": sum(request["status"] == "error" for request in requests),
        "provider_requests": len(requests),
        "provider_duration_seconds_median": median(complete_durations) / 1000 if complete_durations else None,
        "provider_duration_available_evaluations": len(complete_durations),
        "request_usage": {field: {"known_sum": sum(values), "known_requests": len(values)}
                          for field, values in usage.items()},
        "reviews_with_structured_claim_entries": sum(row["structured_claim_entries"] > 0 for row in rows),
        "events": {
            case_id: {f"corrupted_{key}": value for key, value in target_metrics(
                [row for row in corrupted if row["case_id"] == case_id], ratings,
            ).items()}
            for case_id in cases
        },
    }


def replay(directory, manifest, cases):
    study, checksums = manifest["study"], manifest["files"]
    require(type(study["human_confirmed_case_count"]) is int
            and study["human_confirmed_case_count"] == 0
            and study["label_provenance"] == "archived_codex_blind_scoring_not_human_confirmed",
            "v1 is an archive without human-confirmed labels")
    repetitions = study["repetitions"]
    require(nonnegative_int(repetitions) and repetitions > 0
            and set(study["models"]) == set(MODELS) and set(study["methods"]) == set(METHODS),
            "invalid study factor definitions")
    observations = read_json(directory, "observations.json", checksums["observations.json"])
    labels = read_json(directory, "ratings.json", checksums["ratings.json"])
    ratings = indexed(labels["target_ratings"], "run_order", "duplicate target rating")
    evidence = case_evidence(cases, labels["references"], study["evidence_kind"])
    validate_evaluations(observations, ratings, cases, repetitions)
    cells = [
        cell_metrics(model, method, [
            row for row in observations if row["model"] == model and row["method"] == method
        ], cases, ratings)
        for model, method in product(MODELS, METHODS)
    ]
    return {
        "mode": "offline_archive_replay", "fixture_version": manifest["fixture_version"],
        "input_checksums": checksums, "study": study, "quality_claim_supported": False,
        "independent_events": len(cases), "archived_evaluations": len(observations),
        "archived_provider_requests": sum(cell["provider_requests"] for cell in cells),
        "archived_provider_request_errors": sum(cell["provider_request_errors"] for cell in cells),
        "archived_final_failures": dict(Counter(
            row["failure_category"] for row in observations if row["failure_category"] is not None
        )),
        "evidence": evidence, "cells": cells,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=FIXTURES)
    parser.add_argument("--blind-panel", choices=("a", "b"), help="export one panel without scoring data")
    args = parser.parse_args()
    try:
        manifest, cases = load_cases(args.fixtures)
        report = (make_blind_panel(cases, args.blind_panel) if args.blind_panel
                  else replay(args.fixtures, manifest, cases))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"fixture error: {error}\n")
    sys.stdout.buffer.write((json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True)
                             + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
