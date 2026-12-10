"""Tests for Milestone 7 document relationships, RLS, bounded traversal, and hybrid_graph API."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.api import queries
from src.api.queries import AuthenticatedPrincipal, get_authenticated_principal
from src.authorization.rls import set_rls_context
from src.database import get_db
from src.ingestion.derived_activation import activate_derived_set
from src.ingestion.derived_build import build_chunk_derived_set
from src.ingestion.embedding_build import persist_chunk_embeddings
from src.ingestion.full_text_build import persist_chunk_full_text_indexes
from src.ingestion.ollama_embeddings import OllamaEmbeddingClient
from src.ingestion.reindex_worker import process_next_relationship_reindex_item
from src.ingestion.relationship_build import persist_document_relationships
from src.main import app
from src.models.storage import (
    DerivedConfiguration,
    Document,
    DocumentRelationship,
    DocumentVersion,
    DocumentVersionAclEntry,
    Organization,
    Principal,
    PrincipalRoleMembership,
    ReindexJobItem,
    Role,
    RoleCapability,
)
from src.retrieval.graph import bounded_expand
from tests.test_full_text_reindex import _FakeEmbeddingClient, _enqueue_reindex_job, _seed_approved_doc


VAULT_ROOT = Path(__file__).parents[1] / "data" / "sample-vault" / "payment-service"
PAYMENT_SERVICE_DOC = VAULT_ROOT / "services" / "payment-service.md"
FRAUD_SERVICE_DOC = VAULT_ROOT / "services" / "fraud-service.md"
CHECKOUT_SERVICE_DOC = VAULT_ROOT / "services" / "checkout-service.md"


def _make_config(
    *,
    organization_id,
    actor_id,
    relationship_extractor_version: str = "frontmatter-v1",
    embedding_model: str | None = None,
    embedding_model_revision: str | None = None,
    embedding_dimensions: int | None = None,
    full_text_configuration: str | None = None,
    extra_payload: dict | None = None,
) -> DerivedConfiguration:
    payload = {"max_characters": 300, **(extra_payload or {})}
    return DerivedConfiguration(
        id=uuid4(),
        organization_id=organization_id,
        configuration_key=f"rel-cfg-{uuid4()}",
        chunking_version="chunk-v1",
        embedding_model=embedding_model,
        embedding_model_revision=embedding_model_revision,
        embedding_dimensions=embedding_dimensions,
        full_text_configuration=full_text_configuration,
        relationship_extractor_version=relationship_extractor_version,
        configuration_payload=payload,
        configuration_hash=sha256(str(payload).encode("utf-8")).hexdigest(),
        status="active",
        created_by_principal_id=actor_id,
    )


def test_relationship_model_declares_derived_provenance() -> None:
    columns = DocumentRelationship.__table__.c
    assert {
        "organization_id",
        "derived_set_id",
        "source_document_version_id",
        "target_document_pk",
        "resolved_target_version_id",
    } <= set(columns.keys())


@pytest.mark.asyncio
async def test_document_relationships_provenance_immutability_and_rls(
    migration_database_engine,
) -> None:
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection, expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            org_id, actor_id, target_doc, target_ver, _ = await _seed_approved_doc(
                session, source_path=FRAUD_SERVICE_DOC,
            )
            _, _, source_doc, _, _ = await _seed_approved_doc(
                session,
                organization_id=org_id,
                principal_id=actor_id,
                source_path=PAYMENT_SERVICE_DOC,
            )
            config = _make_config(organization_id=org_id, actor_id=actor_id)
            session.add(config)
            await session.flush()

            source_set = await build_chunk_derived_set(
                session,
                organization_id=org_id,
                document_pk=source_doc.id,
                configuration_id=config.id,
            )
            edges = await persist_document_relationships(
                session,
                organization_id=org_id,
                derived_set_id=source_set.id,
            )
            assert len(edges) == 1
            edge = edges[0]

            # 1. Provenance trigger rejects mismatched source version
            savepoint = await session.begin_nested()
            session.add(DocumentRelationship(
                organization_id=org_id,
                derived_set_id=source_set.id,
                relationship_key="bad-provenance",
                source_document_pk=source_doc.id,
                source_document_version_id=target_ver.id,
                target_document_pk=target_doc.id,
                resolved_target_version_id=target_ver.id,
                source_field="dependency_refs",
                relationship_type="depends_on",
                reference_index=0,
            ))
            with pytest.raises((DBAPIError, IntegrityError)):
                await session.flush()
            await savepoint.rollback()

            # 2. Immutability trigger blocks UPDATE and DELETE even as owner
            savepoint = await session.begin_nested()
            with pytest.raises(DBAPIError):
                await session.execute(
                    text("UPDATE document_relationships SET source_field = 'tampered' WHERE id = :id"),
                    {"id": edge.id},
                )
            await savepoint.rollback()
            savepoint = await session.begin_nested()
            with pytest.raises(DBAPIError):
                await session.execute(
                    text("DELETE FROM document_relationships WHERE id = :id"),
                    {"id": edge.id},
                )
            await savepoint.rollback()

            # 3. Cross-organization target FK is rejected (same-org source/set passes provenance trigger)
            other_org_id, other_actor_id, other_target_doc, other_target_ver, _ = await _seed_approved_doc(
                session, source_path=FRAUD_SERVICE_DOC,
            )
            savepoint = await session.begin_nested()
            session.add(DocumentRelationship(
                organization_id=org_id,
                derived_set_id=source_set.id,
                relationship_key="cross-org-edge",
                source_document_pk=source_doc.id,
                source_document_version_id=edge.source_document_version_id,
                target_document_pk=other_target_doc.id,
                resolved_target_version_id=other_target_ver.id,
                source_field="dependency_refs",
                relationship_type="depends_on",
                reference_index=0,
            ))
            with pytest.raises(IntegrityError):
                await session.flush()
            await savepoint.rollback()

            # 4. RLS hides edge for opsbrain_app when target switches to restricted version without grant
            savepoint = await session.begin_nested()
            await session.execute(text("SET LOCAL ROLE opsbrain_app"))
            await set_rls_context(session, organization_id=org_id, principal_id=actor_id)
            visible_count = await session.scalar(
                select(text("count(*)")).select_from(DocumentRelationship)
            )
            assert visible_count == 1
            delete_result = await session.execute(
                text("DELETE FROM document_relationships WHERE id = :id"),
                {"id": edge.id},
            )
            assert delete_result.rowcount == 0
            with pytest.raises(DBAPIError):
                await session.execute(
                    text(
                        "INSERT INTO document_relationships "
                        "(id, organization_id, derived_set_id, relationship_key, source_document_pk, "
                        "source_document_version_id, target_document_pk, resolved_target_version_id, "
                        "source_field, relationship_type, reference_index) "
                        "VALUES (:id, :org, :ds, 'app-write', :src, :src_ver, :tgt, :tgt_ver, 'dependency_refs', 'depends_on', 1)"
                    ),
                    {
                        "id": uuid4(),
                        "org": org_id,
                        "ds": source_set.id,
                        "src": source_doc.id,
                        "src_ver": edge.source_document_version_id,
                        "tgt": target_doc.id,
                        "tgt_ver": target_ver.id,
                    },
                )
            await savepoint.rollback()

            restricted_role = Role(
                id=uuid4(),
                organization_id=org_id,
                role_key="secret-only",
                display_name="Secret Only",
                status="active",
            )
            session.add(restricted_role)
            await session.flush()
            restricted_ver = DocumentVersion(
                id=uuid4(),
                organization_id=org_id,
                document_pk=target_doc.id,
                parent_version_id=target_ver.id,
                version_number=target_ver.version_number + 1,
                schema_version=target_ver.schema_version,
                canonicalization_version=target_ver.canonicalization_version,
                hash_algorithm=target_ver.hash_algorithm,
                content_hash=target_ver.content_hash,
                title=target_ver.title,
                owner_team=target_ver.owner_team,
                source_uri=target_ver.source_uri,
                source_refs=list(target_ver.source_refs),
                tags=list(target_ver.tags),
                markdown_body=target_ver.markdown_body,
                frontmatter_snapshot={**target_ver.frontmatter_snapshot, "access_scope": "restricted"},
                document_status="active",
                review_state="approved",
                provenance_type=target_ver.provenance_type,
                access_scope="restricted",
                change_kind="metadata_update",
                created_by_principal_id=actor_id,
            )
            session.add(restricted_ver)
            await session.flush()
            session.add(DocumentVersionAclEntry(
                organization_id=org_id,
                document_pk=target_doc.id,
                document_version_id=restricted_ver.id,
                role_id=restricted_role.id,
            ))
            target_doc.current_version_id = restricted_ver.id
            await session.flush()

            savepoint = await session.begin_nested()
            await session.execute(text("SET LOCAL ROLE opsbrain_app"))
            await set_rls_context(session, organization_id=org_id, principal_id=actor_id)
            hidden_count = await session.scalar(
                select(text("count(*)")).select_from(DocumentRelationship)
            )
            assert hidden_count == 0
            await savepoint.rollback()
        finally:
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_persist_document_relationships_is_deterministic_and_skips_deleted_target(
    migration_database_engine,
) -> None:
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection, expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            org_id, actor_id, target_doc, _, _ = await _seed_approved_doc(
                session, source_path=FRAUD_SERVICE_DOC,
            )
            _, _, source_doc, _, _ = await _seed_approved_doc(
                session,
                organization_id=org_id,
                principal_id=actor_id,
                source_path=PAYMENT_SERVICE_DOC,
            )
            config = _make_config(organization_id=org_id, actor_id=actor_id)
            session.add(config)
            await session.flush()

            source_set = await build_chunk_derived_set(
                session,
                organization_id=org_id,
                document_pk=source_doc.id,
                configuration_id=config.id,
            )
            first = await persist_document_relationships(
                session, organization_id=org_id, derived_set_id=source_set.id,
            )
            second = await persist_document_relationships(
                session, organization_id=org_id, derived_set_id=source_set.id,
            )
            assert len(first) == 1
            assert [r.id for r in first] == [r.id for r in second]
            assert first[0].relationship_type == "depends_on"

            # Deleted target is skipped cleanly on a new build without dangling edge
            target_doc.record_state = "deleted"
            target_doc.deleted_at = datetime.now(timezone.utc)
            target_doc.deleted_by_principal_id = actor_id
            await session.flush()

            config2 = _make_config(
                organization_id=org_id,
                actor_id=actor_id,
                relationship_extractor_version="frontmatter-v2",
            )
            session.add(config2)
            await session.flush()
            source_set_2 = await build_chunk_derived_set(
                session,
                organization_id=org_id,
                document_pk=source_doc.id,
                configuration_id=config2.id,
            )
            rebuilt = await persist_document_relationships(
                session, organization_id=org_id, derived_set_id=source_set_2.id,
            )
            assert rebuilt == []
        finally:
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_bounded_expand_enforces_acl_temporal_and_budget_isolation(
    migration_database_engine,
) -> None:
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection, expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            org_id, actor_id, fraud_doc, fraud_ver, _ = await _seed_approved_doc(
                session, source_path=FRAUD_SERVICE_DOC,
            )
            _, _, payment_doc, _, _ = await _seed_approved_doc(
                session, organization_id=org_id, principal_id=actor_id, source_path=PAYMENT_SERVICE_DOC,
            )
            _, _, checkout_doc, _, _ = await _seed_approved_doc(
                session, organization_id=org_id, principal_id=actor_id, source_path=CHECKOUT_SERVICE_DOC,
            )

            config = _make_config(organization_id=org_id, actor_id=actor_id)
            session.add(config)
            await session.flush()

            for doc_pk in (checkout_doc.id, payment_doc.id):
                dset = await build_chunk_derived_set(
                    session, organization_id=org_id, document_pk=doc_pk, configuration_id=config.id,
                )
                await persist_document_relationships(session, organization_id=org_id, derived_set_id=dset.id)
                await activate_derived_set(session, organization_id=org_id, derived_set_id=dset.id)

            # 1. Depth=1 from checkout reaches payment, stops before fraud
            depth1 = await bounded_expand(
                session,
                organization_id=org_id,
                seed_document_pks={checkout_doc.id},
                allowed_document_pks={checkout_doc.id, payment_doc.id, fraud_doc.id},
                max_depth=1,
                max_documents=5,
                relationship_types={"depends_on"},
            )
            assert [p.document_pk for p in depth1] == [payment_doc.id]

            # 2. Depth=2 reaches payment -> fraud
            depth2 = await bounded_expand(
                session,
                organization_id=org_id,
                seed_document_pks={checkout_doc.id},
                allowed_document_pks={checkout_doc.id, payment_doc.id, fraud_doc.id},
                max_depth=2,
                max_documents=5,
                relationship_types={"depends_on"},
            )
            assert [p.document_pk for p in depth2] == [payment_doc.id, fraud_doc.id]

            # Seed order must follow stable document IDs, not UUIDs generated
            # afresh by each corpus load.
            ordered_seeds = await bounded_expand(
                session,
                organization_id=org_id,
                seed_document_pks={checkout_doc.id, payment_doc.id},
                allowed_document_pks={checkout_doc.id, payment_doc.id, fraud_doc.id},
                max_depth=1,
                max_documents=2,
                relationship_types={"depends_on"},
            )
            assert [p.document_id for p in ordered_seeds] == [
                payment_doc.document_id, fraud_doc.document_id,
            ]

            # 3. Expired target is excluded even if allowed
            fraud_ver.effective_until = datetime.now(timezone.utc) - timedelta(minutes=1)
            await session.flush()

            after_expiry = await bounded_expand(
                session,
                organization_id=org_id,
                seed_document_pks={checkout_doc.id},
                allowed_document_pks={checkout_doc.id, payment_doc.id, fraud_doc.id},
                max_depth=2,
                max_documents=5,
                relationship_types={"depends_on"},
            )
            assert [p.document_pk for p in after_expiry] == [payment_doc.id]

            # 4. Forbidden node does not consume max_documents quota
            fraud_ver.effective_until = None
            await session.flush()
            only_fraud_allowed = await bounded_expand(
                session,
                organization_id=org_id,
                seed_document_pks={checkout_doc.id, payment_doc.id},
                allowed_document_pks={checkout_doc.id, payment_doc.id, fraud_doc.id},
                max_depth=1,
                max_documents=1,
                relationship_types={"depends_on"},
            )
            assert len(only_fraud_allowed) == 1

            blocked_payment = await bounded_expand(
                session,
                organization_id=org_id,
                seed_document_pks={checkout_doc.id},
                allowed_document_pks={checkout_doc.id, fraud_doc.id},
                max_depth=2,
                max_documents=1,
                relationship_types={"depends_on"},
            )
            assert blocked_payment == []

            # 5. Competing branch: blocked sibling does not consume max_documents=1 quota
            alert_doc_path = VAULT_ROOT / "alerts" / "payment-service-high-5xx.md"
            _, _, alert_doc, _, _ = await _seed_approved_doc(
                session, organization_id=org_id, principal_id=actor_id, source_path=alert_doc_path,
            )
            alert_set = await build_chunk_derived_set(
                session, organization_id=org_id, document_pk=alert_doc.id, configuration_id=config.id,
            )
            await persist_document_relationships(session, organization_id=org_id, derived_set_id=alert_set.id)
            await activate_derived_set(session, organization_id=org_id, derived_set_id=alert_set.id)

            competing = await bounded_expand(
                session,
                organization_id=org_id,
                seed_document_pks={checkout_doc.id, alert_doc.id},
                allowed_document_pks={checkout_doc.id, alert_doc.id, payment_doc.id},
                max_depth=2,
                max_documents=1,
                relationship_types={"depends_on", "monitors"},
            )
            assert [p.document_pk for p in competing] == [payment_doc.id]

            # Block payment_doc; valid sibling via another seed still gets the 1-doc quota
            runbook_path = VAULT_ROOT / "runbooks" / "payment-service-503-diagnosis.md"
            _, _, runbook_doc, _, _ = await _seed_approved_doc(
                session, organization_id=org_id, principal_id=actor_id, source_path=runbook_path,
            )
            competing_with_blocked = await bounded_expand(
                session,
                organization_id=org_id,
                seed_document_pks={checkout_doc.id, alert_doc.id},
                allowed_document_pks={checkout_doc.id, alert_doc.id, payment_doc.id, runbook_doc.id},
                max_depth=1,
                max_documents=1,
                relationship_types={"depends_on", "monitors"},
            )
            assert len(competing_with_blocked) == 1
        finally:
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_hybrid_graph_query_api_expands_authorized_targets_and_returns_contract_paths(
    migration_database_engine,
    monkeypatch,
) -> None:
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection, expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            org_id, actor_id, fraud_doc, _, fraud_config = await _seed_approved_doc(
                session,
                source_path=FRAUD_SERVICE_DOC,
                embedding_model="nomic-embed-text",
                embedding_dimensions=4,
            )
            _, _, payment_doc, _, payment_config = await _seed_approved_doc(
                session,
                organization_id=org_id,
                principal_id=actor_id,
                source_path=PAYMENT_SERVICE_DOC,
                embedding_model="nomic-embed-text",
                embedding_dimensions=4,
            )
            fraud_config.status = "retired"
            payment_config.status = "retired"

            role = await session.scalar(
                select(Role).where(Role.organization_id == org_id, Role.role_key == "payments-admin")
            )
            session.add_all([
                PrincipalRoleMembership(organization_id=org_id, principal_id=actor_id, role_id=role.id, status="active"),
                RoleCapability(
                    organization_id=org_id,
                    role_id=role.id,
                    capability_key="query:execute",
                    status="active",
                    granted_by_principal_id=actor_id,
                    granted_at=datetime.now(timezone.utc),
                ),
            ])

            config = _make_config(
                organization_id=org_id,
                actor_id=actor_id,
                embedding_model="nomic-embed-text",
                embedding_model_revision="latest",
                embedding_dimensions=4,
                full_text_configuration="english",
                relationship_extractor_version="frontmatter-v1",
                extra_payload={"graph_max_depth": 1, "graph_max_documents": 3},
            )
            session.add(config)
            await session.flush()

            client_embed = _FakeEmbeddingClient(dimensions=4)
            for doc_pk in (payment_doc.id, fraud_doc.id):
                dset = await build_chunk_derived_set(
                    session, organization_id=org_id, document_pk=doc_pk, configuration_id=config.id,
                )
                await persist_chunk_embeddings(
                    session, organization_id=org_id, derived_set_id=dset.id, embedding_client=client_embed,
                )
                await persist_chunk_full_text_indexes(
                    session, organization_id=org_id, derived_set_id=dset.id,
                )
                await persist_document_relationships(
                    session, organization_id=org_id, derived_set_id=dset.id,
                )
                await activate_derived_set(session, organization_id=org_id, derived_set_id=dset.id)

            async def _fake_get_db():
                yield session

            async def _fake_principal():
                return AuthenticatedPrincipal(id=actor_id, organization_id=org_id)

            async def _fake_embed_client(_config) -> OllamaEmbeddingClient:
                return _FakeEmbeddingClient(dimensions=4)

            app.dependency_overrides[get_db] = _fake_get_db
            app.dependency_overrides[get_authenticated_principal] = _fake_principal
            monkeypatch.setattr(queries, "get_embedding_client", _fake_embed_client)

            try:
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
                    resp = await http.post(
                        "/api/v1/queries",
                        json={
                            "question": "payment authorization",
                            "strategy": "hybrid_graph",
                            "response_mode": "evidence_only",
                            "top_k": 5,
                        },
                    )
                assert resp.status_code == 200
                body = resp.json()
                assert body["strategy_used"] == "hybrid_graph"
                doc_ids = [item["document_id"] for item in body["evidence"]]
                assert "payment-service" in doc_ids
                assert "fraud-service" in doc_ids
                fraud_item = next(item for item in body["evidence"] if item["document_id"] == "fraud-service")
                assert fraud_item["relationship_path"] == [
                    {
                        "from_document_id": "payment-service",
                        "relationship_type": "depends_on",
                        "to_document_id": "fraud-service",
                        "depth": 1,
                    }
                ]
            finally:
                app.dependency_overrides.clear()
        finally:
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_relationship_reindex_worker_and_activation_gate(
    migration_database_engine,
) -> None:
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            org_id, actor_id, _, _, _ = await _seed_approved_doc(
                session, source_path=FRAUD_SERVICE_DOC,
            )
            _, _, payment_doc, payment_ver, _ = await _seed_approved_doc(
                session,
                organization_id=org_id,
                principal_id=actor_id,
                source_path=PAYMENT_SERVICE_DOC,
            )
            config = _make_config(organization_id=org_id, actor_id=actor_id)
            session.add(config)
            await session.flush()
            await build_chunk_derived_set(
                session,
                organization_id=org_id,
                document_pk=payment_doc.id,
                configuration_id=config.id,
            )

            _, item = await _enqueue_reindex_job(
                session,
                organization_id=org_id,
                principal_id=actor_id,
                document_pk=payment_doc.id,
                version_id=payment_ver.id,
                configuration_id=config.id,
                targets=["relationships"],
            )
            processed_item_id = await process_next_relationship_reindex_item(session)
            assert processed_item_id == item.id
            refreshed = await session.get(ReindexJobItem, item.id)
            assert refreshed.processing_status == "succeeded"
            assert refreshed.outcome == "rebuilt"

            active_sets = list((await session.scalars(select(DocumentRelationship).where(
                DocumentRelationship.organization_id == org_id,
                DocumentRelationship.source_document_pk == payment_doc.id,
            ))).all())
            assert len(active_sets) == 1
        finally:
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_relationship_reindex_discards_edges_when_source_becomes_ineligible(
    migration_database_engine, monkeypatch,
) -> None:
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            org_id, actor_id, _, _, _ = await _seed_approved_doc(
                session, source_path=FRAUD_SERVICE_DOC,
            )
            _, _, payment_doc, payment_ver, _ = await _seed_approved_doc(
                session,
                organization_id=org_id,
                principal_id=actor_id,
                source_path=PAYMENT_SERVICE_DOC,
            )
            config = _make_config(organization_id=org_id, actor_id=actor_id)
            session.add(config)
            await session.flush()
            await build_chunk_derived_set(
                session,
                organization_id=org_id,
                document_pk=payment_doc.id,
                configuration_id=config.id,
            )
            _, item = await _enqueue_reindex_job(
                session,
                organization_id=org_id,
                principal_id=actor_id,
                document_pk=payment_doc.id,
                version_id=payment_ver.id,
                configuration_id=config.id,
                targets=["relationships"],
            )

            from src.ingestion import reindex_worker

            original_eligibility = reindex_worker.is_pre_acl_retrieval_eligible
            checks = 0

            def eligibility_after_build(*args):
                nonlocal checks
                checks += 1
                return checks == 1 and original_eligibility(*args)

            monkeypatch.setattr(
                reindex_worker, "is_pre_acl_retrieval_eligible", eligibility_after_build,
            )
            assert await process_next_relationship_reindex_item(session) == item.id
            assert checks >= 2
            refreshed = await session.get(ReindexJobItem, item.id)
            assert refreshed.processing_status == "succeeded"
            assert refreshed.outcome == "skipped"
            edges = (await session.scalars(select(DocumentRelationship).where(
                DocumentRelationship.organization_id == org_id,
                DocumentRelationship.source_document_pk == payment_doc.id,
            ))).all()
            assert edges == []
        finally:
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_hybrid_graph_api_abstains_when_all_blocked_and_returns_503_without_config(
    migration_database_engine,
    monkeypatch,
) -> None:
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            org_id, actor_id, _, _, seed_cfg = await _seed_approved_doc(
                session,
                source_path=FRAUD_SERVICE_DOC,
                embedding_model="nomic-embed-text",
                embedding_dimensions=4,
            )
            role = await session.scalar(
                select(Role).where(Role.organization_id == org_id, Role.role_key == "payments-admin")
            )
            session.add_all([
                PrincipalRoleMembership(organization_id=org_id, principal_id=actor_id, role_id=role.id, status="active"),
                RoleCapability(
                    organization_id=org_id,
                    role_id=role.id,
                    capability_key="query:execute",
                    status="active",
                    granted_by_principal_id=actor_id,
                    granted_at=datetime.now(timezone.utc),
                ),
            ])
            await session.flush()

            async def _fake_get_db():
                yield session

            async def _fake_principal():
                return AuthenticatedPrincipal(id=actor_id, organization_id=org_id)

            async def _fake_embed_client(_config) -> OllamaEmbeddingClient:
                return _FakeEmbeddingClient(dimensions=4)

            app.dependency_overrides[get_db] = _fake_get_db
            app.dependency_overrides[get_authenticated_principal] = _fake_principal
            monkeypatch.setattr(queries, "get_embedding_client", _fake_embed_client)

            try:
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
                    # 1. Config from _seed_approved_doc has relationship_extractor_version=None -> 503
                    missing_cfg_resp = await http.post(
                        "/api/v1/queries",
                        json={
                            "question": "fraud service",
                            "strategy": "hybrid_graph",
                            "response_mode": "evidence_only",
                        },
                    )
                    assert missing_cfg_resp.status_code == 503
                    assert missing_cfg_resp.json()["error"]["code"] == "retrieval_unavailable"

                    # 2. Retire initial config, enable single active graph config without active derived set -> abstains
                    seed_cfg.status = "retired"
                    graph_cfg = _make_config(
                        organization_id=org_id,
                        actor_id=actor_id,
                        embedding_model="nomic-embed-text",
                        embedding_model_revision="latest",
                        embedding_dimensions=4,
                        full_text_configuration="english",
                        relationship_extractor_version="frontmatter-v1",
                    )
                    session.add(graph_cfg)
                    await session.flush()

                    abstain_resp = await http.post(
                        "/api/v1/queries",
                        json={
                            "question": "fraud service",
                            "strategy": "hybrid_graph",
                            "response_mode": "evidence_only",
                        },
                    )
                    assert abstain_resp.status_code == 200
                    abstain_body = abstain_resp.json()
                    assert abstain_body["abstained"] is True
                    assert abstain_body["evidence"] == []
            finally:
                app.dependency_overrides.clear()
        finally:
            await session.close()
            await transaction.rollback()
