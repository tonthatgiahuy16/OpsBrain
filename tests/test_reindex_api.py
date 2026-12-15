"""HTTP contract tests for ``src/api/reindex.py``."""

import asyncio
import os
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from starlette.requests import Request

from src.api.queries import AuthenticatedPrincipal, get_authenticated_principal
from src.api.reindex import ReindexRequest, create_reindex_job
from src.database import get_db
from src.ingestion.frontmatter import validate_markdown_document
from src.ingestion.lifecycle import ingest_validated_document
from src.main import app
from src.models.storage import (
    AuditEvent,
    Capability,
    DerivedConfiguration,
    Organization,
    Principal,
    PrincipalRoleMembership,
    ReindexJob,
    ReindexJobItem,
    ReindexJobItemAttempt,
    Role,
    RoleCapability,
)

ORG_DOCUMENT = (
    Path(__file__).parent.parent
    / "data"
    / "sample-vault"
    / "payment-service"
    / "services"
    / "fraud-service.md"
)
RESTRICTED_DOCUMENT = Path(__file__).parent / "fixtures" / "restricted-allowed.md"


def _configure_endpoint(session: AsyncSession, *, principal: Principal) -> None:
    async def fake_db():
        yield session

    async def fake_principal():
        return AuthenticatedPrincipal(
            id=principal.id,
            organization_id=principal.organization_id,
        )

    app.dependency_overrides[get_db] = fake_db
    app.dependency_overrides[get_authenticated_principal] = fake_principal


async def _post_reindex(
    *,
    payload: dict[str, object],
    idempotency_key: str | None = None,
):
    headers = {"Authorization": "Bearer ignored-by-test-override"}
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/api/v1/reindex-jobs", headers=headers, json=payload)


async def _get_reindex(job_id: str):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(
            f"/api/v1/reindex-jobs/{job_id}",
            headers={"Authorization": "Bearer ignored-by-test-override"},
        )


async def _grant_in_session(
    session: AsyncSession,
    *,
    organization_id: UUID,
    actor_principal_id: UUID,
    target_principal_id: UUID,
    role_key: str,
    capability_keys: tuple[str, ...],
) -> Role:
    role = Role(
        id=uuid4(),
        organization_id=organization_id,
        role_key=role_key,
        display_name=role_key,
        status="active",
    )
    session.add(role)
    await session.flush()
    session.add(
        PrincipalRoleMembership(
            organization_id=organization_id,
            principal_id=target_principal_id,
            role_id=role.id,
            status="active",
        )
    )
    for key in capability_keys:
        assert await session.get(Capability, key) is not None
        session.add(
            RoleCapability(
                organization_id=organization_id,
                role_id=role.id,
                capability_key=key,
                status="active",
                granted_by_principal_id=actor_principal_id,
                granted_at=datetime.now(timezone.utc),
            )
        )
    await session.flush()
    return role


async def _seed_reindex_context(session: AsyncSession):
    organization_id = uuid4()
    admin_id = uuid4()
    reader_id = uuid4()
    outsider_id = uuid4()
    session.add(
        Organization(
            id=organization_id,
            organization_key=f"reindex-org-{organization_id}",
            display_name="Reindex API Test",
            status="active",
        )
    )
    await session.flush()
    principals = {}
    for pid, key in (
        (admin_id, "admin"),
        (reader_id, "reader"),
        (outsider_id, "outsider"),
    ):
        principal = Principal(
            id=pid,
            organization_id=organization_id,
            principal_key=f"reindex-{key}-{pid}",
            principal_kind="user",
            display_name=key,
            status="active",
        )
        session.add(principal)
        principals[key] = principal
    await session.flush()

    await _grant_in_session(
        session,
        organization_id=organization_id,
        actor_principal_id=admin_id,
        target_principal_id=admin_id,
        role_key="reindex-admin",
        capability_keys=("index:rebuild", "index:read"),
    )
    await _grant_in_session(
        session,
        organization_id=organization_id,
        actor_principal_id=admin_id,
        target_principal_id=reader_id,
        role_key="reindex-reader",
        capability_keys=("index:read",),
    )
    # Give admin direct read access to restricted-allowed via role:incident-reader.
    await _grant_in_session(
        session,
        organization_id=organization_id,
        actor_principal_id=admin_id,
        target_principal_id=admin_id,
        role_key="incident-reader",
        capability_keys=(),
    )

    payload = {"max_characters": 1200}
    configuration = DerivedConfiguration(
        id=uuid4(),
        organization_id=organization_id,
        configuration_key=f"reindex-cfg-{organization_id}",
        chunking_version="v1",
        embedding_model="nomic-embed-text",
        embedding_dimensions=768,
        configuration_payload=payload,
        configuration_hash=sha256(repr(sorted(payload.items())).encode()).hexdigest(),
        status="active",
        created_by_principal_id=admin_id,
    )
    session.add(configuration)
    await session.flush()

    org_doc = validate_markdown_document(
        ORG_DOCUMENT.read_text(encoding="utf-8"),
        source_uri=ORG_DOCUMENT.as_uri(),
    )
    org_ingested = await ingest_validated_document(
        session,
        organization_id=organization_id,
        actor_principal_id=admin_id,
        document=org_doc,
    )
    restricted_doc = validate_markdown_document(
        RESTRICTED_DOCUMENT.read_text(encoding="utf-8"),
        source_uri=RESTRICTED_DOCUMENT.as_uri(),
    )
    restricted_ingested = await ingest_validated_document(
        session,
        organization_id=organization_id,
        actor_principal_id=admin_id,
        document=restricted_doc,
    )
    await session.flush()
    return principals, org_ingested, restricted_ingested


@pytest.mark.asyncio
async def test_missing_capability_returns_403_and_records_audit(
    migration_database_engine,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            principals, _, _ = await _seed_reindex_context(session)
            outsider = principals["outsider"]
            _configure_endpoint(session, principal=outsider)

            response = await _post_reindex(
                payload={
                    "scope": {"type": "organization"},
                    "targets": ["chunks"],
                    "reason": "manual",
                },
                idempotency_key=f"k-{uuid4()}",
            )

            assert response.status_code == 403
            assert response.json()["error"]["code"] == "reindex_forbidden"

            audit = await session.scalar(
                select(AuditEvent).where(
                    AuditEvent.organization_id == outsider.organization_id,
                    AuditEvent.actor_principal_id == outsider.id,
                    AuditEvent.event_type == "reindex.denied",
                )
            )
            assert audit is not None
            assert audit.outcome == "denied"
            assert audit.reason_code == "reindex_forbidden"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_idempotency_key_required(migration_database_engine):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            principals, _, _ = await _seed_reindex_context(session)
            _configure_endpoint(session, principal=principals["admin"])

            response = await _post_reindex(
                payload={
                    "scope": {"type": "organization"},
                    "targets": ["chunks"],
                    "reason": "manual",
                },
                idempotency_key=None,
            )

            assert response.status_code == 422
            assert response.json()["error"]["code"] == "idempotency_key_required"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_create_and_replay_and_conflict(migration_database_engine):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            principals, _, _ = await _seed_reindex_context(session)
            _configure_endpoint(session, principal=principals["admin"])
            key = f"replay-{uuid4()}"

            first = await _post_reindex(
                payload={
                    "scope": {"type": "documents", "document_ids": ["fraud-service"]},
                    "targets": ["chunks"],
                    "reason": "manual",
                },
                idempotency_key=key,
            )
            assert first.status_code == 202
            first_body = first.json()
            assert first_body["request_id"] == first.headers["X-Request-Id"]
            assert first_body["status"] == "queued"
            assert first_body["scope_type"] == "documents"
            assert first_body["idempotency_replayed"] is False
            assert first_body["requested_document_count"] == 1
            job_id = first_body["job_id"]

            second = await _post_reindex(
                payload={
                    "scope": {"type": "documents", "document_ids": ["fraud-service"]},
                    "targets": ["chunks"],
                    "reason": "manual",
                },
                idempotency_key=key,
            )
            assert second.status_code == 202
            assert second.json()["job_id"] == job_id
            assert second.json()["idempotency_replayed"] is True
            assert second.json()["request_id"] == second.headers["X-Request-Id"]
            assert second.json()["request_id"] != first_body["request_id"]

            conflict = await _post_reindex(
                payload={
                    "scope": {"type": "documents", "document_ids": ["fraud-service"]},
                    "targets": ["chunks"],
                    "reason": "changed",
                },
                idempotency_key=key,
            )
            assert conflict.status_code == 409
            assert conflict.json()["error"]["code"] == "idempotency_conflict"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_concurrent_reindex_requests_with_same_key_replay_one_job():
    url = os.environ.get("OPSBRAIN_CONCURRENCY_DATABASE_URL")
    if not url:
        pytest.skip("Dedicated concurrency test database is not configured")
    assert make_url(url).database == "opsbrain_concurrency_test"

    engine = create_async_engine(url)
    commit_started = asyncio.Event()
    allow_commit = asyncio.Event()

    class PausedCommitSession(AsyncSession):
        async def commit(self):
            commit_started.set()
            await allow_commit.wait()
            await super().commit()

    first_task = None
    second_task = None
    try:
        async with AsyncSession(engine, expire_on_commit=False) as seed_session:
            principals, _, _ = await _seed_reindex_context(seed_session)
            principal = AuthenticatedPrincipal(
                id=principals["admin"].id,
                organization_id=principals["admin"].organization_id,
            )
            await seed_session.commit()

        request = ReindexRequest(
            scope={"type": "documents", "document_ids": ["fraud-service"]},
            targets=["chunks"],
            reason="concurrent replay",
        )
        key = f"race-{uuid4()}"

        async def submit(session_type):
            async with session_type(engine, expire_on_commit=False) as session:
                return await create_reindex_job(
                    request,
                    Request({"type": "http", "headers": []}),
                    session=session,
                    principal=principal,
                    idempotency_key=key,
                )

        first_task = asyncio.create_task(submit(PausedCommitSession))
        await asyncio.wait_for(commit_started.wait(), timeout=10)
        second_task = asyncio.create_task(submit(AsyncSession))
        await asyncio.sleep(0.2)
        assert not second_task.done()

        allow_commit.set()
        first, second = await asyncio.wait_for(
            asyncio.gather(first_task, second_task), timeout=10,
        )
        assert first["job_id"] == second["job_id"]
        assert first["idempotency_replayed"] is False
        assert second["idempotency_replayed"] is True
    finally:
        allow_commit.set()
        pending = [task for task in (first_task, second_task) if task is not None]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        await engine.dispose()


@pytest.mark.asyncio
async def test_restricted_document_returns_404(migration_database_engine):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            principals, _, _ = await _seed_reindex_context(session)
            reader = principals["reader"]
            await _grant_in_session(
                session,
                organization_id=reader.organization_id,
                actor_principal_id=principals["admin"].id,
                target_principal_id=reader.id,
                role_key="reader-can-rebuild",
                capability_keys=("index:rebuild",),
            )
            _configure_endpoint(session, principal=reader)

            response = await _post_reindex(
                payload={
                    "scope": {"type": "documents", "document_ids": ["restricted-allowed"]},
                    "targets": ["chunks"],
                    "reason": "manual",
                },
                idempotency_key=f"restricted-{uuid4()}",
            )

            assert response.status_code == 404
            assert response.json()["error"]["code"] == "reindex_scope_not_found"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_get_job_filters_items_by_acl_and_enforces_index_read(
    migration_database_engine,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            principals, org_ingested, restricted_ingested = await _seed_reindex_context(session)
            _configure_endpoint(session, principal=principals["admin"])

            created = await _post_reindex(
                payload={
                    "scope": {
                        "type": "documents",
                        "document_ids": ["fraud-service", "restricted-allowed"],
                    },
                    "targets": ["chunks"],
                    "reason": "manual",
                },
                idempotency_key=f"acl-{uuid4()}",
            )
            assert created.status_code == 202
            assert created.json()["requested_document_count"] == 2
            job_id = created.json()["job_id"]

            # Reader has index:read and org-scoped access only -> restricted item and count must be filtered.
            _configure_endpoint(session, principal=principals["reader"])
            reader_view = await _get_reindex(job_id)
            assert reader_view.status_code == 200
            reader_body = reader_view.json()
            assert reader_body["request_id"] == reader_view.headers["X-Request-Id"]
            assert reader_body["scope_type"] == "documents"
            assert reader_body["targets"] == ["chunks"]
            assert reader_body["configuration"] == {
                "chunking_version": "v1",
                "embedding_model": "nomic-embed-text",
                "embedding_model_revision": None,
                "embedding_dimensions": 768,
            }
            assert reader_body["summary"] == {
                "requested": 1,
                "rebuilt": 0,
                "skipped": 0,
                "failed": 0,
            }
            assert reader_body["status"] == "queued"
            assert reader_body["failures"] == []
            assert reader_body["submitted_at"] is not None
            assert reader_body["started_at"] is None
            assert reader_body["completed_at"] is None
            assert str(restricted_ingested.document_pk) not in reader_view.text

            # Outsider without index:read receives 404 without disclosing job existence.
            _configure_endpoint(session, principal=principals["outsider"])
            outsider_view = await _get_reindex(job_id)
            assert outsider_view.status_code == 404
            assert outsider_view.json()["error"]["code"] == "reindex_job_not_found"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "targets",
    [["chunks", "embeddings"]],
)
async def test_unsupported_and_multi_targets_return_422(
    migration_database_engine,
    targets: list[str],
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            principals, _, _ = await _seed_reindex_context(session)
            _configure_endpoint(session, principal=principals["admin"])

            response = await _post_reindex(
                payload={
                    "scope": {"type": "organization"},
                    "targets": targets,
                    "reason": "manual",
                },
                idempotency_key=f"target-{uuid4()}",
            )

            assert response.status_code == 422
            assert response.json()["error"]["code"] == "invalid_target"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_full_text_target_is_accepted_202(migration_database_engine):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            principals, _, _ = await _seed_reindex_context(session)
            _configure_endpoint(session, principal=principals["admin"])

            response = await _post_reindex(
                payload={
                    "scope": {"type": "organization"},
                    "targets": ["full_text"],
                    "reason": "rebuild full text",
                },
                idempotency_key=f"ft-{uuid4()}",
            )

            assert response.status_code == 202
            body = response.json()
            assert body["targets"] == ["full_text"]
            assert body["status"] == "queued"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_replay_filters_count_after_acl_revocation(
    migration_database_engine,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            principals, _, _ = await _seed_reindex_context(session)
            admin = principals["admin"]
            _configure_endpoint(session, principal=admin)
            key = f"revoke-replay-{uuid4()}"
            payload = {
                "scope": {
                    "type": "documents",
                    "document_ids": ["fraud-service", "restricted-allowed"],
                },
                "targets": ["chunks"],
                "reason": "manual",
            }

            first = await _post_reindex(payload=payload, idempotency_key=key)
            assert first.status_code == 202
            assert first.json()["requested_document_count"] == 2
            job_id = first.json()["job_id"]

            # Revoke the restricted-document role membership before replaying.
            incident_role = await session.scalar(
                select(Role).where(
                    Role.organization_id == admin.organization_id,
                    Role.role_key == "incident-reader",
                )
            )
            membership = await session.scalar(
                select(PrincipalRoleMembership).where(
                    PrincipalRoleMembership.organization_id == admin.organization_id,
                    PrincipalRoleMembership.principal_id == admin.id,
                    PrincipalRoleMembership.role_id == incident_role.id,
                )
            )
            membership.status = "revoked"
            await session.flush()

            replayed = await _post_reindex(payload=payload, idempotency_key=key)
            assert replayed.status_code == 202
            assert replayed.json()["job_id"] == job_id
            assert replayed.json()["idempotency_replayed"] is True
            assert replayed.json()["requested_document_count"] == 1
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_reindex_scope_validation_rules(migration_database_engine):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            principals, _, _ = await _seed_reindex_context(session)
            _configure_endpoint(session, principal=principals["admin"])

            empty_docs = await _post_reindex(
                payload={
                    "scope": {"type": "documents", "document_ids": []},
                    "targets": ["chunks"],
                    "reason": "manual",
                },
                idempotency_key=f"s1-{uuid4()}",
            )
            org_with_ids = await _post_reindex(
                payload={
                    "scope": {"type": "organization", "document_ids": ["fraud-service"]},
                    "targets": ["chunks"],
                    "reason": "manual",
                },
                idempotency_key=f"s2-{uuid4()}",
            )
            blank_reason = await _post_reindex(
                payload={
                    "scope": {"type": "organization"},
                    "targets": ["chunks"],
                    "reason": "   ",
                },
                idempotency_key=f"s3-{uuid4()}",
            )

            assert empty_docs.status_code == 422
            assert empty_docs.json()["error"]["code"] == "validation_failed"
            assert org_with_ids.status_code == 422
            assert org_with_ids.json()["error"]["code"] == "validation_failed"
            assert blank_reason.status_code == 422
            assert blank_reason.json()["error"]["code"] == "validation_failed"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_reindex_requires_exactly_one_active_configuration_when_omitted(
    migration_database_engine,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            principals, _, _ = await _seed_reindex_context(session)
            admin = principals["admin"]
            _configure_endpoint(session, principal=admin)

            payload_two = {"max_characters": 600}
            second_cfg = DerivedConfiguration(
                id=uuid4(),
                organization_id=admin.organization_id,
                configuration_key=f"reindex-cfg-2-{uuid4()}",
                chunking_version="v1",
                embedding_model="nomic-embed-text",
                embedding_dimensions=768,
                configuration_payload=payload_two,
                configuration_hash=sha256(
                    repr(sorted(payload_two.items())).encode()
                ).hexdigest(),
                status="active",
                created_by_principal_id=admin.id,
            )
            session.add(second_cfg)
            await session.flush()

            ambiguous = await _post_reindex(
                payload={
                    "scope": {"type": "organization"},
                    "targets": ["chunks"],
                    "reason": "ambiguous active configs",
                },
                idempotency_key=f"amb-{uuid4()}",
            )
            assert ambiguous.status_code == 503
            assert ambiguous.json()["error"]["code"] == "retrieval_unavailable"

            # Zero active configurations -> 503 retrieval_unavailable.
            first_cfg = await session.scalar(
                select(DerivedConfiguration).where(
                    DerivedConfiguration.organization_id == admin.organization_id,
                    DerivedConfiguration.id != second_cfg.id,
                )
            )
            first_cfg.status = "retired"
            second_cfg.status = "retired"
            await session.flush()

            missing = await _post_reindex(
                payload={
                    "scope": {"type": "organization"},
                    "targets": ["chunks"],
                    "reason": "no active configs",
                },
                idempotency_key=f"missing-{uuid4()}",
            )
            assert missing.status_code == 503
            assert missing.json()["error"]["code"] == "retrieval_unavailable"

            # Explicit retired/unknown configuration_id -> 409 configuration_not_found.
            explicit_missing = await _post_reindex(
                payload={
                    "scope": {"type": "organization"},
                    "targets": ["chunks"],
                    "reason": "retired explicit config",
                    "configuration_id": str(second_cfg.id),
                },
                idempotency_key=f"exp-missing-{uuid4()}",
            )
            assert explicit_missing.status_code == 409
            assert explicit_missing.json()["error"]["code"] == "configuration_not_found"

            # Selecting an explicit active configuration_id still succeeds.
            second_cfg.status = "active"
            await session.flush()
            explicit = await _post_reindex(
                payload={
                    "scope": {"type": "organization"},
                    "targets": ["chunks"],
                    "reason": "explicit config",
                    "configuration_id": str(second_cfg.id),
                },
                idempotency_key=f"exp-{uuid4()}",
            )
            assert explicit.status_code == 202
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_get_reindex_job_derives_status_and_timestamps_from_visible_items_only(
    migration_database_engine,
):
    from hashlib import sha256 as _sha256
    from src.models.storage import DerivedSet

    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            principals, org_ingested, restricted_ingested = await _seed_reindex_context(
                session
            )
            admin = principals["admin"]
            _configure_endpoint(session, principal=admin)

            created = await _post_reindex(
                payload={
                    "scope": {
                        "type": "documents",
                        "document_ids": ["fraud-service", "restricted-allowed"],
                    },
                    "targets": ["chunks"],
                    "reason": "partial visibility lifecycle",
                },
                idempotency_key=f"partial-vis-{uuid4()}",
            )
            assert created.status_code == 202
            job_id = UUID(created.json()["job_id"])

            job = await session.get(ReindexJob, job_id)
            items = (
                await session.scalars(
                    select(ReindexJobItem).where(
                        ReindexJobItem.organization_id == admin.organization_id,
                        ReindexJobItem.reindex_job_id == job_id,
                    )
                )
            ).all()
            item_by_doc = {item.document_pk: item for item in items}
            public_item = item_by_doc[org_ingested.document_pk]
            hidden_item = item_by_doc[restricted_ingested.document_pk]

            # Case 1: visible item is still queued while hidden item is running.
            t_hidden_start = datetime(2026, 12, 10, 1, 0, 0, tzinfo=timezone.utc)
            hidden_attempt = ReindexJobItemAttempt(
                organization_id=admin.organization_id,
                reindex_job_item_id=hidden_item.id,
                attempt_number=1,
                status="running",
                retryable=False,
                started_at=t_hidden_start,
                lease_expires_at=datetime(2026, 12, 10, 1, 1, 0, tzinfo=timezone.utc),
            )
            session.add(hidden_attempt)
            await session.flush()
            hidden_item.processing_status = "running"
            hidden_item.active_attempt_id = hidden_attempt.id
            job.status = "running"
            job.started_at = t_hidden_start
            await session.flush()

            _configure_endpoint(session, principal=principals["reader"])
            queued_view = await _get_reindex(str(job_id))
            assert queued_view.status_code == 200
            queued_body = queued_view.json()
            assert queued_body["status"] == "queued"
            assert queued_body["started_at"] is None
            assert queued_body["completed_at"] is None

            # Case 2: visible item finishes (rebuilt) while hidden item is still running.
            t_public_start = datetime(2026, 12, 10, 1, 2, 0, tzinfo=timezone.utc)
            t_public_done = datetime(2026, 12, 10, 1, 2, 30, tzinfo=timezone.utc)
            output_set = DerivedSet(
                organization_id=admin.organization_id,
                document_pk=org_ingested.document_pk,
                document_version_id=org_ingested.document_version_id,
                configuration_id=job.configuration_id,
                build_number=1,
                status="ready",
                is_active=True,
                started_at=t_public_start,
                completed_at=t_public_done,
                activated_at=t_public_done,
            )
            session.add(output_set)
            await session.flush()
            public_attempt = ReindexJobItemAttempt(
                organization_id=admin.organization_id,
                reindex_job_item_id=public_item.id,
                attempt_number=1,
                status="succeeded",
                retryable=False,
                started_at=t_public_start,
                lease_expires_at=datetime(2026, 12, 10, 1, 3, 0, tzinfo=timezone.utc),
                completed_at=t_public_done,
            )
            session.add(public_attempt)
            public_item.processing_status = "succeeded"
            public_item.outcome = "rebuilt"
            public_item.output_derived_set_id = output_set.id
            public_item.completed_at = t_public_done
            await session.flush()

            done_view = await _get_reindex(str(job_id))
            assert done_view.status_code == 200
            done_body = done_view.json()
            assert done_body["status"] == "completed"
            assert done_body["summary"] == {
                "requested": 1,
                "rebuilt": 1,
                "skipped": 0,
                "failed": 0,
            }
            assert done_body["started_at"] == t_public_start.isoformat()
            assert done_body["completed_at"] == t_public_done.isoformat()
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_get_reindex_job_filters_summary_and_failures_by_acl(
    migration_database_engine,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            principals, org_ingested, restricted_ingested = await _seed_reindex_context(
                session
            )
            _configure_endpoint(session, principal=principals["admin"])

            created = await _post_reindex(
                payload={
                    "scope": {
                        "type": "documents",
                        "document_ids": ["fraud-service", "restricted-allowed"],
                    },
                    "targets": ["chunks"],
                    "reason": "manual",
                },
                idempotency_key=f"fail-acl-{uuid4()}",
            )
            assert created.status_code == 202
            job_id = UUID(created.json()["job_id"])

            now = datetime.now(timezone.utc)
            job = await session.get(ReindexJob, job_id)
            job.status = "failed"
            job.started_at = now
            job.completed_at = now
            items = (
                await session.scalars(
                    select(ReindexJobItem).where(
                        ReindexJobItem.organization_id == principals["admin"].organization_id,
                        ReindexJobItem.reindex_job_id == job_id,
                    )
                )
            ).all()
            for item in items:
                item.processing_status = "failed"
                item.outcome = "failed"
                item.error_code = (
                    "chunk_build_failed"
                    if item.document_pk == org_ingested.document_pk
                    else "transient_database_error"
                )
                item.completed_at = now
            await session.flush()

            # Reader sees only the public failure, not the restricted one.
            _configure_endpoint(session, principal=principals["reader"])
            reader_view = await _get_reindex(str(job_id))
            assert reader_view.status_code == 200
            reader_body = reader_view.json()
            assert reader_body["status"] == "failed"
            assert reader_body["summary"] == {
                "requested": 1,
                "rebuilt": 0,
                "skipped": 0,
                "failed": 1,
            }
            assert reader_body["failures"] == [
                {
                    "document_id": "fraud-service",
                    "code": "chunk_build_failed",
                    "message": "Chunk build failed.",
                }
            ]
            assert "restricted-allowed" not in reader_view.text
            assert "transient_database_error" not in reader_view.text
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_get_reindex_job_returns_completed_empty_view_when_all_visible_items_revoked(
    migration_database_engine,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            principals, _, restricted_ingested = await _seed_reindex_context(session)
            admin = principals["admin"]
            reader = principals["reader"]

            incident_role = await session.scalar(
                select(Role).where(
                    Role.organization_id == admin.organization_id,
                    Role.role_key == "incident-reader",
                )
            )
            reader_restricted_membership = PrincipalRoleMembership(
                organization_id=admin.organization_id,
                principal_id=reader.id,
                role_id=incident_role.id,
                status="active",
            )
            session.add(reader_restricted_membership)
            await session.flush()

            _configure_endpoint(session, principal=admin)
            created = await _post_reindex(
                payload={
                    "scope": {
                        "type": "documents",
                        "document_ids": ["restricted-allowed"],
                    },
                    "targets": ["chunks"],
                    "reason": "all-items ACL revocation",
                },
                idempotency_key=f"all-revoked-{uuid4()}",
            )
            assert created.status_code == 202
            job_id = UUID(created.json()["job_id"])

            job = await session.get(ReindexJob, job_id)
            item = await session.scalar(
                select(ReindexJobItem).where(
                    ReindexJobItem.organization_id == admin.organization_id,
                    ReindexJobItem.reindex_job_id == job_id,
                    ReindexJobItem.document_pk == restricted_ingested.document_pk,
                )
            )
            t_start = datetime(2026, 12, 10, 2, 0, 0, tzinfo=timezone.utc)
            running_attempt = ReindexJobItemAttempt(
                organization_id=admin.organization_id,
                reindex_job_item_id=item.id,
                attempt_number=1,
                status="running",
                retryable=False,
                started_at=t_start,
                lease_expires_at=datetime(2026, 12, 10, 2, 1, 0, tzinfo=timezone.utc),
            )
            session.add(running_attempt)
            await session.flush()
            item.processing_status = "running"
            item.active_attempt_id = running_attempt.id
            job.status = "running"
            job.started_at = t_start
            await session.flush()

            # While granted access, reader sees the running item and timestamp.
            _configure_endpoint(session, principal=reader)
            before_revoke = await _get_reindex(str(job_id))
            assert before_revoke.status_code == 200
            assert before_revoke.json()["status"] == "running"
            assert before_revoke.json()["summary"]["requested"] == 1
            assert before_revoke.json()["started_at"] == t_start.isoformat()

            # Revoke reader access on all items while the underlying job is still running.
            reader_restricted_membership.status = "revoked"
            await session.flush()

            after_revoke = await _get_reindex(str(job_id))
            assert after_revoke.status_code == 200
            body = after_revoke.json()
            assert body["status"] == "completed"
            assert body["summary"] == {
                "requested": 0,
                "rebuilt": 0,
                "skipped": 0,
                "failed": 0,
            }
            assert body["failures"] == []
            assert body["started_at"] is None
            assert body["completed_at"] is None
            assert "restricted-allowed" not in after_revoke.text
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_replay_after_all_items_revoked_hides_progress_status(
    migration_database_engine,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            principals, _, _ = await _seed_reindex_context(session)
            admin = principals["admin"]
            _configure_endpoint(session, principal=admin)
            key = f"revoke-all-replay-{uuid4()}"
            payload = {
                "scope": {
                    "type": "documents",
                    "document_ids": ["restricted-allowed"],
                },
                "targets": ["chunks"],
                "reason": "replay-hide-progress",
            }
            first = await _post_reindex(payload=payload, idempotency_key=key)
            assert first.status_code == 202
            job_id = UUID(first.json()["job_id"])

            job = await session.get(ReindexJob, job_id)
            job.status = "running"
            job.started_at = datetime.now(timezone.utc)
            await session.flush()

            incident_role = await session.scalar(
                select(Role).where(
                    Role.organization_id == admin.organization_id,
                    Role.role_key == "incident-reader",
                )
            )
            membership = await session.scalar(
                select(PrincipalRoleMembership).where(
                    PrincipalRoleMembership.organization_id == admin.organization_id,
                    PrincipalRoleMembership.principal_id == admin.id,
                    PrincipalRoleMembership.role_id == incident_role.id,
                )
            )
            membership.status = "revoked"
            await session.flush()

            replayed = await _post_reindex(payload=payload, idempotency_key=key)
            assert replayed.status_code == 202
            assert replayed.json()["idempotency_replayed"] is True
            assert replayed.json()["requested_document_count"] == 0
            assert replayed.json()["status"] == "completed"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()
