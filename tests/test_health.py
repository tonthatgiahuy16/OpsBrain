from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient, ASGITransport

from src.main import app


@pytest.mark.asyncio
async def test_root_endpoint():
    """Verify that root endpoint returns application metadata."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/")
        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "OpsBrain API"
        assert data["status"] == "running"


@pytest.mark.asyncio
async def test_liveness_endpoint():
    """Verify that liveness probe returns alive status."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health/liveness")
        assert response.status_code == 200
        assert response.json() == {"status": "alive"}


@pytest.mark.asyncio
async def test_health_endpoint_healthy():
    """Verify /health returns HTTP 200 when database and pgvector are ready."""
    mock_db_status = {
        "connected": True,
        "pgvector_ready": True,
        "error": None,
    }
    with patch("src.main.check_database_readiness", new=AsyncMock(return_value=mock_db_status)):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health")
            assert response.status_code == 200
            data = response.json()
            assert data["status"] == "healthy"
            assert data["components"]["database"]["connected"] is True
            assert data["components"]["database"]["pgvector_ready"] is True
            assert data["components"]["database"]["error"] is None


@pytest.mark.asyncio
async def test_health_endpoint_db_disconnected():
    """Verify /health returns HTTP 503 when database connection is down."""
    mock_db_status = {
        "connected": False,
        "pgvector_ready": False,
        "error": "database_unavailable",
    }
    with patch("src.main.check_database_readiness", new=AsyncMock(return_value=mock_db_status)):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health")
            assert response.status_code == 503
            data = response.json()
            assert data["status"] == "unhealthy"
            assert data["components"]["database"]["connected"] is False
            assert data["components"]["database"]["pgvector_ready"] is False
            assert data["components"]["database"]["error"] == "database_unavailable"


@pytest.mark.asyncio
async def test_health_endpoint_does_not_expose_database_exception():
    """A failed connection may carry host or credential details."""

    class FailedConnection:
        async def __aenter__(self):
            raise RuntimeError("private-db.internal password=synthetic-secret")

        async def __aexit__(self, *_args):
            return None

    with patch("src.database.engine", SimpleNamespace(connect=FailedConnection)):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health")

    assert response.status_code == 503
    assert response.json()["components"]["database"]["error"] == "database_unavailable"
    assert "private-db.internal" not in response.text
    assert "synthetic-secret" not in response.text


@pytest.mark.asyncio
async def test_health_endpoint_missing_pgvector():
    """Verify /health returns HTTP 503 when connected to DB but pgvector is not installed."""
    mock_db_status = {
        "connected": True,
        "pgvector_ready": False,
        "error": "pgvector extension is not activated in database",
    }
    with patch("src.main.check_database_readiness", new=AsyncMock(return_value=mock_db_status)):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health")
            assert response.status_code == 503
            data = response.json()
            assert data["status"] == "unhealthy"
            assert data["components"]["database"]["connected"] is True
            assert data["components"]["database"]["pgvector_ready"] is False
            assert "pgvector extension is not activated" in data["components"]["database"]["error"]
