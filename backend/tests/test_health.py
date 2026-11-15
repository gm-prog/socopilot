"""Health endpoint tests."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.v1 import health
from app.main import app


@pytest.mark.asyncio
async def test_health_endpoint(monkeypatch):
    async def ok_check() -> str:
        return "ok"

    monkeypatch.setattr(health, "_check_database", ok_check)
    monkeypatch.setattr(health, "_check_redis", ok_check)
    monkeypatch.setattr(health, "_check_celery", ok_check)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["checks"] == {
        "database": "ok",
        "redis": "ok",
        "celery": "ok",
    }
    assert data["version"]

@pytest.mark.asyncio
async def test_health_and_readiness_return_503_when_dependency_is_unavailable(
    monkeypatch,
):
    async def failed_check() -> str:
        raise RuntimeError("database unavailable")

    async def ok_check() -> str:
        return "ok"

    monkeypatch.setattr(health, "_check_database", failed_check)
    monkeypatch.setattr(health, "_check_redis", ok_check)
    monkeypatch.setattr(health, "_check_celery", ok_check)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for endpoint in ("/api/v1/health", "/api/v1/ready"):
            response = await client.get(endpoint)
            assert response.status_code == 503
            assert response.json()["status"] == "down"
