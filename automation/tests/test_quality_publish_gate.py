import publisher
import asyncio
from test_agentic_publisher import setup, review
from test_manual_agent_publish import manual_setup, state_setup, model_result


def test_publish_keeps_review_article_as_draft_and_saves_audit(setup):
    article, conn, pushes = setup
    original = review(article, "REVIEW", 99)
    saved = publisher.publish_article(article)
    assert saved["status"] == "draft"
    assert saved["quality_audit"]["verdict"] == "REVIEW"
    params = [params for sql, params in conn.cur.queries if "INSERT INTO article_quality_audits" in sql][0]
    assert original["score"] == params[1]
    assert original["verdict"] == params[2]
    assert pushes == []


def test_publish_allows_ship_article_and_writes_quality_audit(setup):
    article, conn, pushes = setup
    original = review(article, "SHIP", 12)
    saved = publisher.publish_article(article)
    assert saved["status"] == "published"
    assert saved["quality_audit"]["score"] == original["score"]
    assert saved["quality_audit"]["score"] < 20
    assert saved["indexableLangs"] == ["en", "zh"]
    assert len(pushes) == 1


def test_admin_publish_api_reports_quality_blocked_draft(monkeypatch, manual_setup):
    import api_server

    _, _, _, generator = manual_setup
    async def model_call(system, user):
        return model_result("REVIEW")
    generator._agent_model_call = model_call

    class BackgroundTasks:
        def __init__(self):
            self.calls = []

        def add_task(self, *args, **kwargs):
            self.calls.append((args, kwargs))

    background = BackgroundTasks()
    monkeypatch.setattr(api_server, "AIGenerator", lambda: generator)
    monkeypatch.setattr(api_server, "_clear_articles_cache", lambda: None)

    result = asyncio.run(api_server.api_publish("revision", background, _admin={"role": "admin"}))

    assert result["success"] is False
    assert result["article"]["status"] == "draft"
    assert result["quality_audit"]["verdict"] == "REVIEW"
    assert background.calls == []
