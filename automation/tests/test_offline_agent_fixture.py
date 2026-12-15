import json

import offline_agent_fixture as fixture


def test_offline_fixture_report_is_strict_and_has_ship_and_fail_draft(tmp_path):
    path = tmp_path / "dry-run.json"
    assert fixture.main(["--output", str(path)]) == 0
    data = json.loads(path.read_text(encoding="utf-8"), parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    assert data["offline_fixture"] is True
    assert data["external_writes"] is False
    assert data["publication_claim"].startswith("SIMULATED_ONLY")
    assert data["search_console"] == "NOT_CONFIGURED"
    assert data["scenarios"]["minimum_useful_ship"]["decision"] == "simulated_published"
    assert data["scenarios"]["fail_draft"]["decision"] == "draft"
    assert [item["action"] for item in data["research_actions"]] == [
        "find_similar_articles", "search_web", "fetch_url", "finish_research",
    ]
    assert data["research_actions"][0]["status"] == "ok"
    assert len(data['review_actions']) == 1
    observation = data['review_actions'][0]
    assert observation['action'] == 'fetch_url'
    assert observation['status'] == 'ok'
    assert observation['id'] == 'review-1'
    assert data['quality_audit']['review_actions'] == data['review_actions']
    assert data['quality_audit']['budget_usage']['tool_calls'] == 1
    assert data['quality_audit']['budget_usage']['model_calls'] == 2
    assert data['quality_audit']['verification_refs'][0]['observation_id'] == 'review-1'
    assert "chain_of_thought" not in json.dumps(data)
