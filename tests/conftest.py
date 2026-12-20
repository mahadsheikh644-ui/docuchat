import json

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.embeddings import HashEmbedder
from app.main import create_app

ADMIN = {"X-Admin-Key": "test-admin-key"}


class FakeAnswerer:
    """Stands in for Claude: records what it was given and replies with a fixed answer."""

    def __init__(self):
        self.calls = []

    async def stream(self, **kwargs):
        self.calls.append(kwargs)
        yield "Whitening costs PKR 25,000 "
        yield "[1]"


def make_settings(tmp_path, **overrides) -> Settings:
    values = dict(
        admin_api_key="test-admin-key",
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        qdrant_url="",
        qdrant_path=":memory:",
        embedder="hash",
        min_score=0.2,
        seed_demo=False,
        chat_rate_limit_per_minute=1000,
    )
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def answerer():
    return FakeAnswerer()


@pytest.fixture
def make_client(tmp_path, answerer):
    def factory(**overrides):
        app = create_app(make_settings(tmp_path, **overrides), embedder=HashEmbedder(),
                         answerer=answerer)
        return TestClient(app)
    return factory


@pytest.fixture
def client(make_client):
    return make_client()


def parse_sse(text: str) -> list[tuple[str, object]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def new_bot(client, **fields) -> dict:
    body = {"name": "Test Clinic", "fallback_contact": "Call 0300 1234567"} | fields
    res = client.post("/api/admin/bots", json=body, headers=ADMIN)
    assert res.status_code == 201, res.text
    return res.json()


def upload(client, bot_id, *files: tuple[str, str]):
    res = client.post(
        f"/api/admin/bots/{bot_id}/documents",
        files=[("files", (name, content.encode(), "text/plain")) for name, content in files],
        headers=ADMIN,
    )
    return res
