"""Reliability, logging redaction, readiness, and isolation tests for M10."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from scripts import load_gold_vault
from src import database
from src.api.errors import register_error_handlers
from src.ingestion.ollama_embeddings import OllamaEmbeddingClient, OllamaEmbeddingError
from src.logging_utils import JsonFormatter, SensitiveDataFilter, redact_sensitive
from src.main import app


def test_redact_sensitive_masks_dsn_bearer_and_kv_secrets() -> None:
    raw = (
        "connect postgresql+asyncpg://opsbrain_app:SuperSecret99@127.0.0.1:5432/opsbrain "
        "Authorization: Bearer tok_live_abc12345 password=my_pw_123 "
        '{"token": "tok_json_999"}'
    )
    cleaned = redact_sensitive(raw)
    assert "SuperSecret99" not in cleaned
    assert "tok_live_abc12345" not in cleaned
    assert "my_pw_123" not in cleaned
    assert "tok_json_999" not in cleaned
    assert "[REDACTED]" in cleaned


@pytest.mark.asyncio
async def test_unhandled_exception_does_not_leak_secret_in_http_or_logs(caplog) -> None:
    test_app = FastAPI()
    register_error_handlers(test_app)

    fake_secret = "SecretPassForLogTest_42"
    fake_token = "Bearer fake-bearer-token-987654"

    @test_app.get("/boom")
    async def boom() -> None:
        raise RuntimeError(
            f"postgresql+asyncpg://app:{fake_secret}@db:5432/opsbrain {fake_token}"
        )

    caplog.set_level(logging.ERROR)
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/boom", headers={"X-Request-Id": "req-log-test-1"})

    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "internal_error"
    assert body["request_id"] == "req-log-test-1"
    assert response.headers["X-Request-Id"] == "req-log-test-1"
    assert fake_secret not in response.text
    assert "fake-bearer-token-987654" not in response.text

    formatter = JsonFormatter()
    filt = SensitiveDataFilter()
    rendered_logs = []
    for record in caplog.records:
        filt.filter(record)
        rendered_logs.append(formatter.format(record))
    joined = "\n".join(rendered_logs)
    assert "req-log-test-1" in joined
    assert fake_secret not in joined
    assert "fake-bearer-token-987654" not in joined
    parsed = json.loads(rendered_logs[-1])
    assert parsed["exception_type"] == "RuntimeError"
    assert parsed["request_id"] == "req-log-test-1"


def test_database_echo_disabled_even_when_log_level_debug() -> None:
    assert database.engine.echo is False


def test_worker_engine_requires_explicit_worker_url(monkeypatch) -> None:
    monkeypatch.setattr(database, "_worker_engine", None)
    monkeypatch.setattr(
        database,
        "get_settings",
        lambda: type("S", (), {"WORKER_DATABASE_URL": None, "SQLALCHEMY_ECHO": False})(),
    )
    with pytest.raises(RuntimeError, match="WORKER_DATABASE_URL"):
        database.get_worker_engine()


def test_gold_vault_generates_and_reuses_random_tokens(tmp_path: Path) -> None:
    first = load_gold_vault._load_or_generate_tokens(tmp_path, rotate_tokens=False)
    assert len(first) == len(load_gold_vault.QUERY_PRINCIPALS)
    assert len(set(first.values())) == len(first)
    assert all(len(v) >= 32 for v in first.values())
    assert all("gold-eval-" not in v for v in first.values())

    (tmp_path / "tokens.json").write_text(json.dumps(first), encoding="utf-8")
    reused = load_gold_vault._load_or_generate_tokens(tmp_path, rotate_tokens=False)
    assert reused == first

    rotated = load_gold_vault._load_or_generate_tokens(tmp_path, rotate_tokens=True)
    assert rotated != first


@pytest.mark.asyncio
async def test_health_readiness_checks_db_and_ollama() -> None:
    db_ok = {"connected": True, "pgvector_ready": True, "error": None}
    ollama_ok = {"reachable": True, "error": None}
    ollama_down = {"reachable": False, "error": "ollama_unreachable"}

    with (
        patch("src.main.check_database_readiness", new=AsyncMock(return_value=db_ok)),
        patch("src.main.check_ollama_readiness", new=AsyncMock(return_value=ollama_ok)),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/health/readiness")
            assert resp.status_code == 200
            assert resp.json()["status"] == "ready"

    with (
        patch("src.main.check_database_readiness", new=AsyncMock(return_value=db_ok)),
        patch("src.main.check_ollama_readiness", new=AsyncMock(return_value=ollama_down)),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/health/readiness")
            assert resp.status_code == 503
            assert resp.json()["status"] == "not_ready"


@pytest.mark.asyncio
async def test_request_size_guard_rejects_oversized_content_length_and_stream() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/queries",
            headers={"Content-Length": "99999999", "X-Request-Id": "req-big-1"},
            content=b"{}",
        )
        assert resp.status_code == 413
        data = resp.json()
        assert data["error"]["code"] == "request_too_large"
        assert data["request_id"] == "req-big-1"

        async def oversized_stream():
            yield b"a" * 600_000
            yield b"b" * 448_577

        stream_resp = await client.post(
            "/api/v1/queries",
            headers={"X-Request-Id": "req-stream-big"},
            content=oversized_stream(),
        )
        assert stream_resp.status_code == 413
        stream_data = stream_resp.json()
        assert stream_data["error"]["code"] == "request_too_large"
        assert stream_data["request_id"] == "req-stream-big"

        unsafe_hdr_resp = await client.post(
            "/api/v1/queries",
            headers={"Content-Length": "99999999", "X-Request-Id": "Bearer secret-token-123"},
            content=b"{}",
        )
        assert unsafe_hdr_resp.status_code == 413
        assert "Bearer" not in unsafe_hdr_resp.headers["X-Request-Id"]
        assert "secret-token-123" not in unsafe_hdr_resp.text


@pytest.mark.asyncio
async def test_embedding_client_retries_transient_503_and_stops_on_400() -> None:
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(503, json={"error": "busy"})
        return httpx.Response(200, json={"model": "nomic-embed-text", "embeddings": [[0.1, 0.2]]})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://ollama") as http_client:
        client = OllamaEmbeddingClient(
            base_url="http://ollama",
            model="nomic-embed-text",
            dimensions=2,
            http_client=http_client,
        )
        vectors = await client.embed_texts(["hello"])
    assert attempts["count"] == 2
    assert vectors == [[0.1, 0.2]]

    bad_attempts = {"count": 0}

    def bad_handler(request: httpx.Request) -> httpx.Response:
        bad_attempts["count"] += 1
        return httpx.Response(400, json={"error": "bad model"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(bad_handler), base_url="http://ollama"
    ) as http_client:
        client = OllamaEmbeddingClient(
            base_url="http://ollama",
            model="nomic-embed-text",
            dimensions=2,
            http_client=http_client,
        )
        with pytest.raises(OllamaEmbeddingError, match="ollama_request_rejected"):
            await client.embed_texts(["hello"])
    assert bad_attempts["count"] == 1


def test_backup_and_restore_safety_guards(tmp_path: Path, monkeypatch) -> None:
    from scripts import backup_opsbrain, restore_opsbrain

    parsed = backup_opsbrain._parse_pg_url(
        "postgresql+asyncpg://opsbrain_owner:pw123@127.0.0.1:5433/opsbrain_test"
    )
    assert parsed["database"] == "opsbrain_test"
    assert parsed["port"] == "5433"

    recorded_cmds: list[list[str]] = []

    def fake_run(cmd, env=None, stdout=None, check=True):
        recorded_cmds.append(list(cmd))
        if stdout is not None:
            stdout.write(b"PGDMP")
        return None

    monkeypatch.setattr(backup_opsbrain.shutil, "which", lambda _name: None)
    monkeypatch.setattr(backup_opsbrain.subprocess, "run", fake_run)
    out = tmp_path / "drill.dump"
    res = backup_opsbrain.run_backup(
        database_url="postgresql+asyncpg://opsbrain_owner:SecretPw@127.0.0.1:5433/opsbrain_test",
        output_path=out,
    )
    assert res["size_bytes"] == 5
    assert all("SecretPw" not in " ".join(cmd) for cmd in recorded_cmds)

    with pytest.raises(ValueError, match="Invalid target database name"):
        restore_opsbrain.validate_target_db_name('bad"; DROP DATABASE opsbrain;--')

    monkeypatch.setattr(
        "sys.argv",
        ["restore_opsbrain.py", "--dump", str(out), "--target-db", "opsbrain"],
    )
    with pytest.raises(ValueError, match="Refusing to restore into primary database"):
        restore_opsbrain.main()

    cleaned_sql = restore_opsbrain._sanitize_restore_sql(
        "SET statement_timeout = 0;\nSET transaction_timeout = 0;\nSELECT 1;\n"
    )
    assert "transaction_timeout" not in cleaned_sql
    assert "SET statement_timeout = 0;" in cleaned_sql

    monkeypatch.setattr(restore_opsbrain, "_database_exists", lambda *_args: True)
    monkeypatch.setattr(
        "sys.argv",
        ["restore_opsbrain.py", "--dump", str(out), "--target-db", "opsbrain_test"],
    )
    with pytest.raises(ValueError, match="Refusing to overwrite existing database"):
        restore_opsbrain.main()

    with pytest.raises(RuntimeError, match="RLS disabled"):
        restore_opsbrain.assert_verification_passed(
            {
                "counts": {"organizations": 1, "documents": 1},
                "rls_enabled": {"audit_events": True, "chunks": False, "document_versions": True, "documents": True},
                "restricted_visible_without_rls_context": 0,
            }
        )

    with pytest.raises(RuntimeError, match="restricted rows visible"):
        restore_opsbrain.assert_verification_passed(
            {
                "counts": {"organizations": 1, "documents": 1},
                "rls_enabled": {"audit_events": True, "chunks": True, "document_versions": True, "documents": True},
                "restricted_visible_without_rls_context": 2,
            }
        )

