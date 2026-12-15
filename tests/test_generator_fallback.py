import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock

AUTOMATION = Path(__file__).resolve().parents[1] / "automation"
sys.path.insert(0, str(AUTOMATION / "tests"))
sys.path.insert(0, str(AUTOMATION))

from agent_fixtures import candidate, valid_dossier
from test_generator_routing import agent_generator


def test_image_fallback(agent_generator, monkeypatch):
    source_cover = "/uploads/raw.png"
    monkeypatch.setitem(agent_generator.settings, "image_api_key", "offline-test-key")
    image_model = AsyncMock(return_value="")
    monkeypatch.setattr(agent_generator, "_call_image_model", image_model)

    article = asyncio.run(agent_generator.generate_article(
        {**candidate(), "cover_image": source_cover}, research_dossier=valid_dossier(),
    ))

    image_model.assert_awaited_once()
    assert article["cover_image"] == source_cover
