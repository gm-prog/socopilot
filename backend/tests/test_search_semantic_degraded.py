"""Regression: semantic search must not fake results when Ollama is down.

The endpoint used to swallow any embedding error, substitute a 768-dimension
zero vector, and still run the pgvector cosine-distance query. Cosine distance
against a zero vector is undefined, so a broken embedding service silently
returned arbitrary alerts — reported as "SUCCESS".

Why this file patches ``app.api.v1.search.OllamaClient`` instead of relying on
the autouse ``mock_ollama_service`` fixture: that fixture patches
``app.services.ollama_client.OllamaClient``, but search.py does
``from app.services.ollama_client import OllamaClient`` at import time, so it
holds its own reference to the class and never sees the patch. Tests that lean
on the fixture alone reach the *real* httpx client and only "pass" because DNS
for http://ollama fails. Patch the name the module actually uses.
"""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest


def _install_ollama_client(monkeypatch, *, embedding=None, error=None):
    """Bind a stub OllamaClient into search.py's namespace."""
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)

    if error is not None:
        client.get_embedding = AsyncMock(side_effect=error)
    else:
        client.get_embedding = AsyncMock(return_value=embedding)

    monkeypatch.setattr("app.api.v1.search.OllamaClient", lambda *args, **kwargs: client)
    return client


@pytest.mark.asyncio
async def test_embedding_failure_is_reported_not_masked(auth_client, mock_db_session, monkeypatch):
    mock_db_session.execute = AsyncMock()
    _install_ollama_client(monkeypatch, error=RuntimeError("ollama unreachable"))

    response = await auth_client.post(
        "/api/v1/search/semantic", json={"query": "ransomware", "limit": 5}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["results"] == []
    assert body["message"] == "EMBEDDING_SERVICE_UNAVAILABLE"

    # The key assertion: no vector query runs against a bogus zero vector.
    mock_db_session.execute.assert_not_called()


@pytest.mark.asyncio
async def test_empty_embedding_is_reported_not_masked(auth_client, mock_db_session, monkeypatch):
    mock_db_session.execute = AsyncMock()
    _install_ollama_client(monkeypatch, embedding=[])

    response = await auth_client.post(
        "/api/v1/search/semantic", json={"query": "ransomware", "limit": 5}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["results"] == []
    assert body["message"] == "EMBEDDING_SERVICE_UNAVAILABLE"
    mock_db_session.execute.assert_not_called()


@pytest.mark.asyncio
async def test_successful_search_still_returns_ranked_results(auth_client, mock_db_session, monkeypatch):
    alert_id = uuid4()
    row = MagicMock()
    row.alert_id = alert_id
    row.distance = 0.25

    result = MagicMock()
    result.all.return_value = [row]
    mock_db_session.execute = AsyncMock(return_value=result)

    _install_ollama_client(monkeypatch, embedding=[0.1] * 768)

    response = await auth_client.post(
        "/api/v1/search/semantic", json={"query": "ransomware", "limit": 5}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["message"] == "SUCCESS"
    assert body["results"] == [{"alert_id": str(alert_id), "score": 0.75}]
