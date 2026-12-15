"""Backend lifecycle tests for Obsidian plugin integration (M9.6.2 / M9.6.4)."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.queries import AuthenticatedPrincipal, get_authenticated_principal
from src.database import get_db
from src.ingestion.chunking import CHUNKING_VERSION
from src.ingestion.derived_activation import activate_derived_set
from src.ingestion.derived_build import build_chunk_derived_set
from src.ingestion.frontmatter import validate_markdown_document
from src.ingestion.lifecycle import ingest_validated_document
from src.ingestion import reindex_worker
from src.ingestion.reindex_worker import process_next_chunk_reindex_item
from src.ingestion.review import submit_review_decision
from src.main import app
from src.models.storage import (
    DerivedConfiguration,
    DerivedSet,
    Document,
    DocumentVersion,
    Organization,
    Principal,
    ReindexJob,
    ReindexJobItem,
)
from tests.support import grant_capability
from tests.test_document_review_decisions import _seed


ORG_DOCUMENT = (
    Path(__file__).parent.parent
    / "data"
    / "sample-vault"
    / "payment-service"
    / "services"
    / "fraud-service.md"
)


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


def _scope_worker_to_job(monkeypatch: pytest.MonkeyPatch, job_id: UUID) -> None:
    """Scope worker claims to the exact fixture job_id."""
    original_claim = reindex_worker.claim_next_chunk_reindex_item

    async def scoped_claim(session: AsyncSession, **kwargs):
        kwargs["job_id"] = job_id
        return await original_claim(session, **kwargs)

    monkeypatch.setattr(reindex_worker, "claim_next_chunk_reindex_item", scoped_claim)


@pytest.mark.asyncio
async def test_e02_bad_token_returns_401_across_obsidian_endpoints(
    migration_database_engine,
):
    async with migration_database_engine.connect() as connection:
        tx = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            async def fake_db():
                yield session

            app.dependency_overrides[get_db] = fake_db
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                headers = {"Authorization": "Bearer invalid-obsidian-token"}
                doc_resp = await client.get("/api/v1/documents/fraud-service", headers=headers)
                post_resp = await client.post(
                    "/api/v1/reindex-jobs",
                    headers={**headers, "Idempotency-Key": str(uuid4())},
                    json={
                        "scope": {"type": "documents", "document_ids": ["fraud-service"]},
                        "targets": ["chunks"],
                        "reason": "Test",
                    },
                )
                get_resp = await client.get(
                    f"/api/v1/reindex-jobs/{uuid4()}",
                    headers=headers,
                )

            assert doc_resp.status_code == 401
            assert post_resp.status_code == 401
            assert get_resp.status_code == 401
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await tx.rollback()


@pytest.mark.asyncio
async def test_f05_deprecated_document_reports_not_eligible(
    migration_database_engine,
):
    async with migration_database_engine.connect() as connection:
        tx = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            org_id, _, reviewer_id, ingested, _ = await _seed(session)
            await grant_capability(
                session,
                organization_id=org_id,
                principal_id=reviewer_id,
                capability="document:read_state",
                role_key=f"state-reader-{uuid4()}",
            )
            document = await session.get(Document, ingested.document_pk)
            current_ver = await session.get(DocumentVersion, ingested.document_version_id)
            deprecated_ver = DocumentVersion(
                id=uuid4(),
                organization_id=org_id,
                document_pk=document.id,
                parent_version_id=current_ver.id,
                version_number=current_ver.version_number + 1,
                schema_version=current_ver.schema_version,
                canonicalization_version=current_ver.canonicalization_version,
                hash_algorithm=current_ver.hash_algorithm,
                content_hash=current_ver.content_hash,
                title=current_ver.title,
                owner_team=current_ver.owner_team,
                source_uri=current_ver.source_uri,
                source_refs=list(current_ver.source_refs),
                tags=list(current_ver.tags),
                markdown_body=current_ver.markdown_body,
                frontmatter_snapshot={
                    **current_ver.frontmatter_snapshot,
                    "document_status": "deprecated",
                    "review_state": "approved",
                },
                document_status="deprecated",
                review_state="approved",
                provenance_type=current_ver.provenance_type,
                access_scope=current_ver.access_scope,
                effective_from=None,
                effective_until=None,
                change_kind="content_update",
                created_by_principal_id=reviewer_id,
            )
            session.add(deprecated_ver)
            await session.flush()
            document.current_version_id = deprecated_ver.id
            await session.flush()

            principal = await session.get(Principal, reviewer_id)
            _configure_endpoint(session, principal=principal)
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.get(
                    "/api/v1/documents/fraud-service",
                    headers={"Authorization": "Bearer ignored"},
                )

            assert resp.status_code == 200
            doc = resp.json()["document"]
            assert doc["document_status"] == "deprecated"
            assert doc["retrieval_eligible"] is False
            assert doc["index_status"] == "not_eligible"
            assert doc["query_ready"] is False
            assert "document_not_active" in doc["ineligibility_reasons"]
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await tx.rollback()


@pytest.mark.asyncio
async def test_e10_f13_f14_f15_reindex_queued_without_worker_then_skips_already_current(
    migration_database_engine,
    monkeypatch: pytest.MonkeyPatch,
):
    async with migration_database_engine.connect() as connection:
        tx = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            org_id, _, reviewer_id, ingested, configuration = await _seed(session)
            configuration.chunking_version = CHUNKING_VERSION
            configuration.configuration_payload = {"max_characters": 1200}
            configuration.is_active = True
            await session.flush()

            # Approve and activate derived set for chunks (already current)
            approval = await submit_review_decision(
                session,
                organization_id=org_id,
                document_pk=ingested.document_pk,
                expected_version_id=ingested.document_version_id,
                reviewer_principal_id=reviewer_id,
                decision="approve",
                reason="Approve for M9 lifecycle test",
                request_id=f"req-approve-{uuid4()}",
                idempotency_key=f"approve-key-{uuid4()}",
                selected_configuration_id=configuration.id,
            )
            # Clear approval's own queued job so only our API-created job is queued
            approval_job = await session.get(
                type(approval).__annotations__.get("reindex_job_id", object)
                if False
                else __import__("src.models.storage", fromlist=["ReindexJob"]).ReindexJob,
                approval.reindex_job_id,
            )
            approval_job.status = "completed"
            approval_job.started_at = datetime.now(timezone.utc)
            approval_job.completed_at = datetime.now(timezone.utc)
            await session.flush()

            derived_set = await build_chunk_derived_set(
                session,
                organization_id=org_id,
                document_pk=ingested.document_pk,
                document_version_id=approval.resulting_version.id,
                configuration_id=configuration.id,
            )
            await activate_derived_set(
                session,
                organization_id=org_id,
                derived_set_id=derived_set.id,
            )

            for cap in ("document:read_state", "index:rebuild", "index:read"):
                await grant_capability(
                    session,
                    organization_id=org_id,
                    principal_id=reviewer_id,
                    capability=cap,
                    role_key=f"op-{cap}-{uuid4()}",
                )
            principal = await session.get(Principal, reviewer_id)
            _configure_endpoint(session, principal=principal)

            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                post_resp = await client.post(
                    "/api/v1/reindex-jobs",
                    headers={
                        "Authorization": "Bearer ignored",
                        "Idempotency-Key": str(uuid4()),
                    },
                    json={
                        "scope": {"type": "documents", "document_ids": ["fraud-service"]},
                        "targets": ["chunks"],
                        "reason": "Manual reindex from Obsidian",
                    },
                )
                assert post_resp.status_code == 202
                job_id = post_resp.json()["job_id"]
                assert post_resp.json()["status"] == "queued"

                # E10: without worker running, GET stays queued
                queued_resp = await client.get(
                    f"/api/v1/reindex-jobs/{job_id}",
                    headers={"Authorization": "Bearer ignored"},
                )
                assert queued_resp.status_code == 200
                assert queued_resp.json()["status"] == "queued"

                # Run worker -> F15 already-current -> skipped
                _scope_worker_to_job(monkeypatch, UUID(job_id))
                processed_item_id = await process_next_chunk_reindex_item(session)
                assert processed_item_id is not None
                processed_item = await session.get(ReindexJobItem, processed_item_id)
                assert processed_item is not None
                assert processed_item.reindex_job_id == UUID(job_id)
                assert processed_item.processing_status == "succeeded"
                assert processed_item.outcome == "skipped"

                done_resp = await client.get(
                    f"/api/v1/reindex-jobs/{job_id}",
                    headers={"Authorization": "Bearer ignored"},
                )
                assert done_resp.status_code == 200
                done_body = done_resp.json()
                assert done_body["status"] == "completed"
                assert done_body["summary"] == {
                    "requested": 1,
                    "rebuilt": 0,
                    "skipped": 1,
                    "failed": 0,
                }

                # F14: document state remains query_ready
                doc_resp = await client.get(
                    "/api/v1/documents/fraud-service",
                    headers={"Authorization": "Bearer ignored"},
                )
                assert doc_resp.status_code == 200
                assert doc_resp.json()["document"]["query_ready"] is True
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await tx.rollback()


@pytest.mark.asyncio
async def test_e15_version_change_during_rebuild_does_not_activate_old_version(
    migration_database_engine,
    monkeypatch: pytest.MonkeyPatch,
):
    async with migration_database_engine.connect() as connection:
        tx = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            org_id, _, reviewer_id, ingested, configuration = await _seed(session)
            configuration.chunking_version = CHUNKING_VERSION
            configuration.configuration_payload = {"max_characters": 1200}
            configuration.is_active = True
            await session.flush()

            # Approve v1 (creates a queued reindex job for v1)
            approval = await submit_review_decision(
                session,
                organization_id=org_id,
                document_pk=ingested.document_pk,
                expected_version_id=ingested.document_version_id,
                reviewer_principal_id=reviewer_id,
                decision="approve",
                reason="Approve v1",
                request_id=f"req-v1-{uuid4()}",
                idempotency_key=f"v1-key-{uuid4()}",
                selected_configuration_id=configuration.id,
            )
            v1 = approval.resulting_version

            # Document advances to v2 before worker executes v1 job
            document = await session.get(Document, ingested.document_pk)
            v2 = DocumentVersion(
                id=uuid4(),
                organization_id=org_id,
                document_pk=document.id,
                parent_version_id=v1.id,
                version_number=v1.version_number + 1,
                schema_version=v1.schema_version,
                canonicalization_version=v1.canonicalization_version,
                hash_algorithm=v1.hash_algorithm,
                content_hash="e" * 64,
                title=v1.title,
                owner_team=v1.owner_team,
                source_uri=v1.source_uri,
                source_refs=list(v1.source_refs),
                tags=list(v1.tags),
                markdown_body=v1.markdown_body + "\nUpdated v2",
                frontmatter_snapshot=dict(v1.frontmatter_snapshot),
                document_status="active",
                review_state="approved",
                provenance_type=v1.provenance_type,
                access_scope=v1.access_scope,
                effective_from=None,
                effective_until=None,
                change_kind="content_update",
                created_by_principal_id=reviewer_id,
            )
            session.add(v2)
            await session.flush()
            document.current_version_id = v2.id
            await session.flush()

            _scope_worker_to_job(monkeypatch, approval.reindex_job_id)
            processed_item_id = await process_next_chunk_reindex_item(session)
            assert processed_item_id is not None
            processed_item = await session.get(ReindexJobItem, processed_item_id)
            assert processed_item is not None
            assert processed_item.reindex_job_id == approval.reindex_job_id
            assert processed_item.processing_status == "succeeded"
            assert processed_item.outcome == "skipped"
            assert processed_item.skip_code == "source_version_changed"

            active_v1_sets = await session.scalar(
                select(func.count())
                .select_from(DerivedSet)
                .where(
                    DerivedSet.organization_id == org_id,
                    DerivedSet.document_version_id == v1.id,
                    DerivedSet.is_active.is_(True),
                )
            )
            assert active_v1_sets == 0
            await session.refresh(document)
            assert document.current_version_id == v2.id
        finally:
            await session.close()
            await tx.rollback()
