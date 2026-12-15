import asyncio
import publisher


def test_agent_abandon_marks_material_processed_without_writing(monkeypatch):
    from test_agentic_publisher import dossier,offline_source_io
    from source_catalog import valid_evidence
    offline_source_io(monkeypatch)
    processed = []
    events = []
    item = {"id": 42, "text_content": "A derivative opinion list.", "link": "https://www.cbr.com/list/"}
    def archive(candidate, research_dossier):
        assert {key:candidate[key] for key in item} == item and research_dossier == dossier("ABANDON")
        assert valid_evidence(candidate)
        events.append("archived")
        return 42

    def mark_processed(item_id, expected_hash):
        events.append("processed")
        processed.append(item_id)
    class Generator:
        async def _research_candidate(self, candidate, recent=None, *, history_session):
            assert {key:candidate[key] for key in item} == item
            assert valid_evidence(candidate)
            return dossier("ABANDON")
        async def generate_article(self, *args, **kwargs):
            raise AssertionError("ABANDON must not write an article")
    monkeypatch.setenv("AUTO_PUBLISH_ENABLED", "1")
    monkeypatch.setattr(publisher, "scrape_all_news", lambda: None)
    monkeypatch.setattr(publisher, "get_unprocessed_scraped_item", lambda: dict(item))
    monkeypatch.setattr(publisher, "get_connection", lambda: _Connection())
    monkeypatch.setattr(publisher, "release_connection", lambda conn: None)
    monkeypatch.setattr(publisher, "AIGenerator", Generator)
    # Archive transaction semantics are covered by the stateful persistence suite.
    monkeypatch.setattr(publisher, "save_research_run", archive)
    monkeypatch.setattr(publisher, "mark_scraped_item_processed", mark_processed)
    monkeypatch.setattr(publisher.L, "info", lambda *a, **k: None)
    monkeypatch.setattr(publisher.L, "section", lambda *a, **k: None)
    assert asyncio.run(publisher.run_pipeline()) == []
    assert processed == [42]
    assert events == ["archived", "processed"]

class _Cursor:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, *args, **kwargs):
        return None

    def fetchall(self):
        return []


class _Connection:
    def cursor(self):
        return _Cursor()
