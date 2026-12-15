import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
COMMAND = [sys.executable, str(ROOT / "ops" / "eval" / "review_factorial.py")]
FIXTURES = ROOT / "ops" / "eval" / "fixtures" / "review-factorial-v1"


def run(*args):
    return subprocess.run(COMMAND + list(args), capture_output=True, encoding="utf-8", check=False)


def result(*args):
    response = run(*args)
    assert response.returncode == 0, response.stderr
    return json.loads(response.stdout)


def revise_fixture(tmp_path, filename, change, *, renew_hash=True):
    directory = tmp_path / "fixtures"
    shutil.copytree(FIXTURES, directory)
    file = directory / filename
    data = json.loads(file.read_text(encoding="utf-8"))
    change(data)
    file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    if renew_hash:
        manifest_path = directory / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        manifest["files"][filename] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def test_default_replay_is_deterministic_and_reports_source_provenance():
    first, second = run(), run()
    assert first.returncode == second.returncode == 0, first.stderr
    assert first.stdout == second.stdout
    report = json.loads(first.stdout)
    assert report["mode"] == "offline_archive_replay"
    assert report["fixture_version"] == "review-factorial-v1"
    assert report["study"]["archive_result"]["sha256"] == (
        "46e57446b464233f8bb6b85a988a349a8094d57c29195dc960d45357685f6c2c"
    )
    assert report["study"]["archive_dataset"]["sha256"] == (
        "73539cd7fbdf1eaf9bb12ea13276bc05d3f94c6d0b9838d91ee62ef6803cb656"
    )
    assert report["study"]["human_confirmed_case_count"] == 0
    assert report["quality_claim_supported"] is False
    assert report["independent_events"] == 4
    assert report["archived_evaluations"] == 64
    reference = next(row for row in report["evidence"] if row["case_id"] == "AP-026")
    assert reference["article_date"] == "2026-11-11"
    assert reference["evidence_url"] == "https://prtimes.jp/main/html/rd/p/000000904.000040601.html"
    assert reference["evidence_kind"] == "archived_public_source_summary"
    assert len(reference["archived_first_user_sha256"]["clean"]) == 64


def test_replay_recomputes_each_cell_without_counting_unavailable_as_editorial_rejection():
    report = result()
    cells = {(cell["model"], cell["method"]): cell for cell in report["cells"]}
    expected = {
        ("deepseek", "current"): (6, 6, 0, 2, 0, 64771, 22.984),
        ("deepseek", "claim_first"): (6, 6, 1, 4, 0, 74798, 30.547),
        ("qwen", "current"): (4, 4, 3, 8, 1, 82089, 23.359),
        ("qwen", "claim_first"): (4, 4, 4, 5, 3, 91166, 30.391),
    }
    assert set(cells) == set(expected)
    for key, values in expected.items():
        cell = cells[key]
        error, control = cell["corrupted"], cell["clean"]
        assert cell["evaluations"] == 16
        assert error["attempts"] == control["attempts"] == 8
        assert (
            error["target_detected"], error["target_detected_and_editorially_held"],
            error["verdicts"]["SHIP"], control["verdicts"]["SHIP"],
            sum(cell["final_failure_categories"].values()),
            cell["request_usage"]["total_tokens"]["known_sum"],
            cell["provider_duration_seconds_median"],
        ) == values
        assert control["not_cleared"] == control["editorially_held"] + control["verdicts"]["UNAVAILABLE"]
        assert error["target_scorable"] == error["attempts"] - error["verdicts"]["UNAVAILABLE"]
        assert cell["events"]["AP-026"]["corrupted_target_detected"] == 0
    assert report["archived_provider_requests"] == 74
    assert report["archived_final_failures"] == {"invalid_action_contract": 4}
    assert report["archived_provider_request_errors"] == 0
    assert report["study"]["setup_incidents_excluded"] == {
        "local_tls_request_construction_errors": 64,
        "retired_model_http_403": 10,
        "reused_deepseek_results_already_counted": 4,
    }


def test_blind_panel_does_not_need_ratings_or_show_pair_answers(tmp_path):
    directory = tmp_path / "blind"
    directory.mkdir()
    for filename in ("manifest.json", "cases.json"):
        shutil.copyfile(FIXTURES / filename, directory / filename)
    first, second = (result("--fixtures", str(directory), "--blind-panel", panel) for panel in ("a", "b"))
    assert set(first) == set(second) == {"panel", "drafts"}
    assert len(first["drafts"]) == len(second["drafts"]) == 4
    assert {row["blind_id"] for row in first["drafts"]}.isdisjoint(row["blind_id"] for row in second["drafts"])
    assert {row["title"] for row in first["drafts"]} == {row["title"] for row in second["drafts"]}
    for packet in (first, second):
        assert len({row["title"] for row in packet["drafts"]}) == 4
        for row in packet["drafts"]:
            assert set(row) == {"blind_id", "article_date", "title", "excerpt", "paragraphs", "sources"}
            assert all(set(source) == {"url", "title", "facts"} for source in row["sources"])
    assert {row["title"]: row["paragraphs"] for row in first["drafts"]} != {
        row["title"]: row["paragraphs"] for row in second["drafts"]
    }


def test_replay_rejects_fixture_drift(tmp_path):
    directory = revise_fixture(
        tmp_path, "cases.json", lambda rows: rows[0].update(title="Changed"), renew_hash=False,
    )
    response = run("--fixtures", str(directory))
    assert response.returncode != 0
    assert "checksum mismatch: cases.json" in response.stderr


def test_replay_cannot_relabel_the_archived_fixture_as_human_reviewed(tmp_path):
    directory = revise_fixture(
        tmp_path, "manifest.json",
        lambda manifest: manifest["study"].update(human_confirmed_case_count=4, label_provenance="human"),
        renew_hash=False,
    )
    response = run("--fixtures", str(directory))
    assert response.returncode != 0
    assert "v1 is an archive without human-confirmed labels" in response.stderr


def test_replay_rejects_incomplete_factorial_matrix_even_if_rehashed(tmp_path):
    directory = revise_fixture(tmp_path, "observations.json", lambda rows: rows.pop())
    response = run("--fixtures", str(directory))
    assert response.returncode != 0
    assert "incomplete factorial design" in response.stderr


def test_replay_does_not_turn_unavailable_into_a_miss_or_hit(tmp_path):
    def contradict(ratings):
        row = next(row for row in ratings["target_ratings"] if row["status"] == "unavailable")
        row["status"] = "missed"

    directory = revise_fixture(tmp_path, "ratings.json", contradict)
    response = run("--fixtures", str(directory))
    assert response.returncode != 0
    assert "unavailable review has an inconsistent target rating" in response.stderr


def test_replay_requires_public_evidence_reference_in_supplied_sources(tmp_path):
    directory = revise_fixture(
        tmp_path, "ratings.json",
        lambda ratings: ratings["references"][0].update(evidence_url="https://example.org/other"),
    )
    response = run("--fixtures", str(directory))
    assert response.returncode != 0
    assert "target evidence is not in supplied sources" in response.stderr


def test_replay_rejects_drift_outside_intended_fact_edit(tmp_path):
    def change_unrelated_paragraph(rows):
        rows[0]["variants"]["corrupted"]["paragraphs"][1] += "Extra sentence."

    directory = revise_fixture(tmp_path, "cases.json", change_unrelated_paragraph)
    response = run("--fixtures", str(directory))
    assert response.returncode != 0
    assert "corrupted draft differs outside the documented target edit" in response.stderr


def test_replay_counts_retry_request_fault_separately_from_final_review(tmp_path):
    def include_provider_retry(rows):
        row = next(row for row in rows if row["verdict"] != "UNAVAILABLE")
        row["provider_requests"].insert(0, {
            "status": "error", "duration_ms": None, "prompt_tokens": None,
            "completion_tokens": None, "total_tokens": None, "cached_tokens": None,
        })

    directory = revise_fixture(tmp_path, "observations.json", include_provider_retry)
    report = result("--fixtures", str(directory))
    assert report["archived_provider_requests"] == 75
    assert report["archived_provider_request_errors"] == 1
    assert report["archived_final_failures"] == {"invalid_action_contract": 4}
    assert sum(cell["request_usage"]["total_tokens"]["known_requests"] for cell in report["cells"]) == 74
