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
from src.retrieval.graph import GraphPath, bounded_expand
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
@pytest.mark.parametrize("missing_intermediate", [False, True], ids=["direct", "missing_two_hop_node"])
async def test_hybrid_graph_query_api_expands_authorized_targets_and_returns_contract_paths(
    migration_database_engine,
    monkeypatch,
    missing_intermediate,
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

            expanded = []
            if missing_intermediate:
                # Simulate a node disappearing between expansion and citation assembly.
                missing_pk = uuid4()

                async def expand_with_missing_node(*args, **kwargs):
                    paths = await bounded_expand(*args, **kwargs)
                    expanded.extend(path.document_id for path in paths)
                    return [
                        GraphPath(path.document_pk, path.document_id, (
                            (payment_doc.id, "depends_on", missing_pk),
                            (missing_pk, "depends_on", path.document_pk),
                        ))
                        for path in paths
                    ]

                monkeypatch.setattr(queries, "bounded_expand", expand_with_missing_node)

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
                if missing_intermediate:
                    assert "fraud-service" in expanded
                    assert "fraud-service" not in resp.text
                    assert all(not item["relationship_path"] for item in body["evidence"])
                    return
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


@pytest.mark.asyncio
async def test_hybrid_graph_api_preserves_five_seeds_and_fills_only_empty_slots_with_acl(
    migration_database_engine,
    monkeypatch,
    tmp_path,
) -> None:
    """Graph must not evict full top_k seeds and must respect ACL when filling empty slots."""
    from src.models.storage import Team

    def write_service(doc_id: str, title: str, body: str, *, access_scope: str = "organization", refs: list[str] | None = None, allowed_teams: list[str] | None = None) -> Path:
        lines = [
            "---",
            "schema_version: 1",
            f"document_id: {doc_id}",
            "document_type: service",
            f"title: {title}",
            "document_status: active",
            "review_state: in_review",
            "owner_team: payments-platform",
            "provenance_type: synthetic",
            f"access_scope: {access_scope}",
            "criticality: high",
        ]
        if allowed_teams:
            lines.append("allowed_teams:")
            lines.extend(f"  - {t}" for t in allowed_teams)
        if refs:
            lines.append("dependency_refs:")
            lines.extend(f"  - {r}" for r in refs)
        lines.extend(["tags:", "  - synthetic", "---", "", f"# {title}", "", "## Summary", "", body, ""])
        path = tmp_path / f"{doc_id}.md"
        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    class QueryMatchingEmbeddingClient:
        def __init__(self, vector_by_text: dict[str, list[float]] | None = None) -> None:
            self._map = vector_by_text or {}

        async def embed_texts(self, inputs: list[str]) -> list[list[float]]:
            return [self._map.get(text_item, [1.0, 0.0, 0.0, 0.0]) for text_item in inputs]

    seed_hub = write_service(
        "graph-slot-hub",
        "Graph Slot Hub",
        "Anchor seed service connecting downstream graph targets.",
        refs=["graph-slot-allowed-target", "graph-slot-weak-target", "graph-slot-denied-target"],
    )
    allowed_target = write_service(
        "graph-slot-allowed-target",
        "Allowed Graph Target",
        "Unrelated downstream dependency text.",
    )
    weak_target = write_service(
        "graph-slot-weak-target",
        "Weak Graph Target",
        "Opaque downstream payload.",
    )
    denied_target = write_service(
        "graph-slot-denied-target",
        "Denied Graph Target",
        "Restricted downstream secret dependency.",
        access_scope="restricted",
        allowed_teams=["restricted-only-team"],
    )
    extra_fillers = [
        write_service(
            f"graph-slot-filler-{idx}",
            f"Filler Seed {idx}",
            f"Filler seed service #{idx} for full top-5 coverage.",
        )
        for idx in range(4)
    ]

    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint",
        )
        try:
            org_id, actor_id, allowed_doc, _, allowed_cfg = await _seed_approved_doc(
                session,
                source_path=allowed_target,
                embedding_model="nomic-embed-text",
                embedding_dimensions=4,
            )
            allowed_cfg.status = "retired"
            _, _, weak_doc, _, weak_cfg = await _seed_approved_doc(
                session,
                organization_id=org_id,
                principal_id=actor_id,
                source_path=weak_target,
                embedding_model="nomic-embed-text",
                embedding_dimensions=4,
            )
            weak_cfg.status = "retired"
            session.add(
                Team(
                    organization_id=org_id,
                    team_key="restricted-only-team",
                    display_name="Restricted Only Team",
                    status="active",
                )
            )
            await session.flush()

            _, _, denied_doc, _, denied_cfg = await _seed_approved_doc(
                session,
                organization_id=org_id,
                principal_id=actor_id,
                source_path=denied_target,
                embedding_model="nomic-embed-text",
                embedding_dimensions=4,
            )
            denied_cfg.status = "retired"

            _, _, hub_doc, _, hub_cfg = await _seed_approved_doc(
                session,
                organization_id=org_id,
                principal_id=actor_id,
                source_path=seed_hub,
                embedding_model="nomic-embed-text",
                embedding_dimensions=4,
            )
            hub_cfg.status = "retired"

            filler_docs = []
            for fpath in extra_fillers:
                _, _, fdoc, _, fcfg = await _seed_approved_doc(
                    session,
                    organization_id=org_id,
                    principal_id=actor_id,
                    source_path=fpath,
                    embedding_model="nomic-embed-text",
                    embedding_dimensions=4,
                )
                fcfg.status = "retired"
                filler_docs.append(fdoc)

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
                extra_payload={"graph_max_depth": 1, "graph_max_documents": 5},
            )
            session.add(config)
            await session.flush()

            ortho_client = QueryMatchingEmbeddingClient(
                {
                    "Unrelated downstream dependency text.": [0.30, 0.9539392014, 0.0, 0.0],
                    "Opaque downstream payload.": [0.0, 1.0, 0.0, 0.0],
                    "Restricted downstream secret dependency.": [0.0, 1.0, 0.0, 0.0],
                }
            )
            for doc_pk in (allowed_doc.id, weak_doc.id, denied_doc.id, hub_doc.id):
                dset = await build_chunk_derived_set(
                    session, organization_id=org_id, document_pk=doc_pk, configuration_id=config.id,
                )
                await persist_chunk_embeddings(
                    session, organization_id=org_id, derived_set_id=dset.id, embedding_client=ortho_client,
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

            async def _fake_embed_client(_config):
                return QueryMatchingEmbeddingClient()

            app.dependency_overrides[get_db] = _fake_get_db
            app.dependency_overrides[get_authenticated_principal] = _fake_principal
            monkeypatch.setattr(queries, "get_embedding_client", _fake_embed_client)
            original_vector_top_k = queries.vector_top_k

            async def _seed_vector_without_graph_targets(*args, **kwargs):
                hits = await original_vector_top_k(*args, **kwargs)
                return [
                    hit for hit in hits
                    if hit.document_pk not in (allowed_doc.id, weak_doc.id)
                ]

            # Exercise the graph scorer with a relevant target absent from seed retrieval.
            monkeypatch.setattr(queries, "vector_top_k", _seed_vector_without_graph_targets)

            try:
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
                    sparse_resp = await http.post(
                        "/api/v1/queries",
                        json={
                            "question": "anchor seed service",
                            "strategy": "hybrid_graph",
                            "response_mode": "evidence_only",
                            "top_k": 5,
                        },
                    )
                assert sparse_resp.status_code == 200
                sparse_body = sparse_resp.json()
                sparse_ids = [item["document_id"] for item in sparse_body["evidence"]]
                assert "graph-slot-hub" in sparse_ids
                assert "graph-slot-allowed-target" in sparse_ids
                assert "graph-slot-weak-target" not in sparse_ids
                assert "graph-slot-denied-target" not in sparse_ids

                # Now add 4 filler seeds so hybrid returns 5 full seeds -> graph must NOT evict any seed.
                for fdoc in filler_docs:
                    dset = await build_chunk_derived_set(
                        session, organization_id=org_id, document_pk=fdoc.id, configuration_id=config.id,
                    )
                    await persist_chunk_embeddings(
                        session, organization_id=org_id, derived_set_id=dset.id, embedding_client=ortho_client,
                    )
                    await persist_chunk_full_text_indexes(
                        session, organization_id=org_id, derived_set_id=dset.id,
                    )
                    await activate_derived_set(session, organization_id=org_id, derived_set_id=dset.id)

                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
                    full_resp = await http.post(
                        "/api/v1/queries",
                        json={
                            "question": "anchor seed filler",
                            "strategy": "hybrid_graph",
                            "response_mode": "evidence_only",
                            "top_k": 5,
                        },
                    )
                assert full_resp.status_code == 200
                full_body = full_resp.json()
                full_ids = [item["document_id"] for item in full_body["evidence"]]
                assert len(full_ids) == 5
                assert "graph-slot-allowed-target" not in full_ids
                assert "graph-slot-denied-target" not in full_ids
                assert set(full_ids) == {"graph-slot-hub", *(f"graph-slot-filler-{i}" for i in range(4))}
            finally:
                app.dependency_overrides.clear()
        finally:
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_hybrid_graph_scores_expanded_chunks_competes_tail_slot_with_acl_and_provenance(
    migration_database_engine,
    monkeypatch,
    tmp_path,
) -> None:
    """Expanded graph doc selects its best chunk, competes for tail slot, and obeys ACL/provenance."""
    import math
    from src.ingestion.frontmatter import validate_markdown_document
    from src.ingestion.lifecycle import ingest_validated_document
    from src.models.storage import Chunk, Team

    def vec_with_cos(cos_val: float) -> list[float]:
        return [cos_val, math.sqrt(max(0.0, 1.0 - cos_val * cos_val)), 0.0, 0.0]

    def write_multi_chunk_doc(
        doc_id: str,
        title: str,
        sections: list[tuple[str, str]],
        *,
        access_scope: str = "organization",
        refs: list[str] | None = None,
        allowed_teams: list[str] | None = None,
    ) -> Path:
        lines = [
            "---",
            "schema_version: 1",
            f"document_id: {doc_id}",
            "document_type: service",
            f"title: {title}",
            "document_status: active",
            "review_state: in_review",
            "owner_team: payments-platform",
            "provenance_type: synthetic",
            f"access_scope: {access_scope}",
            "criticality: high",
        ]
        if allowed_teams:
            lines.append("allowed_teams:")
            lines.extend(f"  - {t}" for t in allowed_teams)
        if refs:
            lines.append("dependency_refs:")
            lines.extend(f"  - {r}" for r in refs)
        lines.extend(["tags:", "  - synthetic", "---", "", f"# {title}", ""])
        for heading, body in sections:
            lines.extend([f"## {heading}", "", body, ""])
        path = tmp_path / f"{doc_id}.md"
        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    class VectorMapClient:
        def __init__(self, by_substr: dict[str, list[float]]) -> None:
            self._by_substr = by_substr

        async def embed_texts(self, inputs: list[str]) -> list[list[float]]:
            out = []
            for text_item in inputs:
                matched = [1.0, 0.0, 0.0, 0.0]
                for key, vec in self._by_substr.items():
                    if key in text_item:
                        matched = vec
                        break
                out.append(matched)
            return out

    hub_path = write_multi_chunk_doc(
        "graph-score-hub",
        "Graph Score Hub",
        [("Summary", "alpha beta gamma lock hub anchor")],
        refs=["graph-score-allowed-target", "graph-score-denied-target"],
    )
    allowed_path = write_multi_chunk_doc(
        "graph-score-allowed-target",
        "Graph Score Allowed Target",
        [
            ("Summary", "unrelated summary placeholder zero"),
            ("Middle", "unrelated middle placeholder"),
            ("Operational target", "unrelated deep operational section winner"),
        ],
    )
    denied_path = write_multi_chunk_doc(
        "graph-score-denied-target",
        "Graph Score Denied Target",
        [("Summary", "alpha beta gamma lock restricted secret")],
        access_scope="restricted",
        allowed_teams=["restricted-only-team"],
    )
    filler_paths = [
        write_multi_chunk_doc(
            f"graph-score-filler-{idx}",
            f"Filler {idx}",
            [("Summary", "alpha beta gamma lock match" if idx < 2 else f"orthogonal filler token {idx}")],
        )
        for idx in range(4)
    ]

    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint",
        )
        try:
            org_id, actor_id, allowed_doc, _, allowed_cfg = await _seed_approved_doc(
                session,
                source_path=allowed_path,
                embedding_model="nomic-embed-text",
                embedding_dimensions=4,
            )
            allowed_cfg.status = "retired"
            session.add(
                Team(
                    organization_id=org_id,
                    team_key="restricted-only-team",
                    display_name="Restricted Only Team",
                    status="active",
                )
            )
            await session.flush()

            _, _, denied_doc, _, denied_cfg = await _seed_approved_doc(
                session,
                organization_id=org_id,
                principal_id=actor_id,
                source_path=denied_path,
                embedding_model="nomic-embed-text",
                embedding_dimensions=4,
            )
            denied_cfg.status = "retired"

            _, _, hub_doc, _, hub_cfg = await _seed_approved_doc(
                session,
                organization_id=org_id,
                principal_id=actor_id,
                source_path=hub_path,
                embedding_model="nomic-embed-text",
                embedding_dimensions=4,
            )
            hub_cfg.status = "retired"

            filler_docs = []
            for fpath in filler_paths:
                _, _, fdoc, _, fcfg = await _seed_approved_doc(
                    session,
                    organization_id=org_id,
                    principal_id=actor_id,
                    source_path=fpath,
                    embedding_model="nomic-embed-text",
                    embedding_dimensions=4,
                )
                fcfg.status = "retired"
                filler_docs.append(fdoc)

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
                extra_payload={"graph_max_depth": 1, "graph_max_documents": 5},
            )
            session.add(config)
            await session.flush()

            full_map_client = VectorMapClient({
                "hub anchor": vec_with_cos(0.99),
                "unrelated summary placeholder zero": vec_with_cos(0.20),
                "unrelated middle placeholder": vec_with_cos(0.50),
                "unrelated deep operational section winner": vec_with_cos(0.91),
                "restricted secret": vec_with_cos(0.995),
                "orthogonal filler token 2": vec_with_cos(0.94),
                "orthogonal filler token 3": vec_with_cos(0.93),
            })
            # Differentiate filler-0 vs filler-1 vector scores deterministically.
            orig_embed = full_map_client.embed_texts

            async def _custom_embed(inputs: list[str]) -> list[list[float]]:
                res = await orig_embed(inputs)
                for idx, txt in enumerate(inputs):
                    if "alpha beta gamma lock match" in txt:
                        res[idx] = vec_with_cos(0.97)
                return res

            full_map_client.embed_texts = _custom_embed  # type: ignore[method-assign]

            # Build stale inactive derived set on v1 under config, then advance to v2;
            # provenance filters must ignore v1's stale/inactive chunks despite vec=0.999.
            stale_set = await build_chunk_derived_set(
                session, organization_id=org_id, document_pk=allowed_doc.id, configuration_id=config.id,
            )
            await persist_chunk_embeddings(
                session, organization_id=org_id, derived_set_id=stale_set.id,
                embedding_client=VectorMapClient({"unrelated": vec_with_cos(0.999)}),
            )
            await persist_chunk_full_text_indexes(
                session, organization_id=org_id, derived_set_id=stale_set.id,
            )
            stale_chunk_ids = set(
                (await session.scalars(select(Chunk.id).where(Chunk.derived_set_id == stale_set.id))).all()
            )
            stale_set.is_active = False
            allowed_v2_path = write_multi_chunk_doc(
                "graph-score-allowed-target",
                "Graph Score Allowed Target",
                [
                    ("Summary", "unrelated summary placeholder zero"),
                    ("Middle", "unrelated middle placeholder"),
                    ("Operational target", "unrelated deep operational section winner"),
                ],
                refs=None,
            )
            allowed_v2_path.write_text(
                allowed_v2_path.read_text(encoding="utf-8").replace(
                    "unrelated middle placeholder",
                    "unrelated middle placeholder v2",
                ),
                encoding="utf-8",
            )
            v2_doc = validate_markdown_document(
                allowed_v2_path.read_text(encoding="utf-8"),
                source_uri=allowed_v2_path.as_uri(),
            )
            await ingest_validated_document(
                session,
                organization_id=org_id,
                actor_principal_id=actor_id,
                document=v2_doc,
            )
            await session.refresh(allowed_doc)
            allowed_v2 = await session.get(DocumentVersion, allowed_doc.current_version_id)
            allowed_v2.review_state = "approved"
            allowed_v2.document_status = "active"
            await session.flush()

            for idx, doc_pk in enumerate((allowed_doc.id, denied_doc.id, hub_doc.id, *(d.id for d in filler_docs))):
                client_for_doc = full_map_client
                if doc_pk == filler_docs[1].id:
                    client_for_doc = VectorMapClient({"alpha beta gamma lock match": vec_with_cos(0.96)})
                dset = await build_chunk_derived_set(
                    session, organization_id=org_id, document_pk=doc_pk, configuration_id=config.id,
                )
                await persist_chunk_embeddings(
                    session, organization_id=org_id, derived_set_id=dset.id, embedding_client=client_for_doc,
                )
                await persist_chunk_full_text_indexes(
                    session, organization_id=org_id, derived_set_id=dset.id,
                )
                if doc_pk in (allowed_doc.id, denied_doc.id, hub_doc.id):
                    await persist_document_relationships(
                        session, organization_id=org_id, derived_set_id=dset.id,
                    )
                await activate_derived_set(session, organization_id=org_id, derived_set_id=dset.id)

            async def _fake_get_db():
                yield session

            async def _fake_principal():
                return AuthenticatedPrincipal(id=actor_id, organization_id=org_id)

            async def _fake_embed_client(_config):
                return VectorMapClient({"alpha beta gamma lock": [1.0, 0.0, 0.0, 0.0]})

            app.dependency_overrides[get_db] = _fake_get_db
            app.dependency_overrides[get_authenticated_principal] = _fake_principal
            monkeypatch.setattr(queries, "get_embedding_client", _fake_embed_client)

            try:
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
                    resp = await http.post(
                        "/api/v1/queries",
                        json={
                            "question": "alpha beta gamma lock",
                            "strategy": "hybrid_graph",
                            "response_mode": "evidence_only",
                            "top_k": 5,
                        },
                    )
                assert resp.status_code == 200
                body = resp.json()
                evidence = body["evidence"]
                assert len(evidence) == 5
                doc_ids = [item["document_id"] for item in evidence]
                assert "graph-score-denied-target" not in doc_ids
                assert "graph-score-hub" in doc_ids
                assert "graph-score-filler-0" in doc_ids
                assert "graph-score-filler-1" in doc_ids
                assert "graph-score-filler-2" in doc_ids
                # Tail seed filler-3 is replaced by higher-scoring expanded doc chunk_index=2.
                assert "graph-score-filler-3" not in doc_ids
                assert "graph-score-allowed-target" in doc_ids

                graph_item = next(
                    item for item in evidence if item["document_id"] == "graph-score-allowed-target"
                )
                assert "deep operational section winner" in graph_item["excerpt"]
                assert graph_item["chunk_id"] not in {str(cid) for cid in stale_chunk_ids}
                assert graph_item["scores"]["vector"] == pytest.approx(0.91, abs=1e-4)
                assert graph_item["scores"]["full_text"] is None
                assert graph_item["scores"]["rrf"] > 0.016
                assert graph_item["relationship_path"] == [
                    {
                        "from_document_id": "graph-score-hub",
                        "relationship_type": "depends_on",
                        "to_document_id": "graph-score-allowed-target",
                        "depth": 1,
                    }
                ]
            finally:
                app.dependency_overrides.clear()
        finally:
            await session.close()
            await transaction.rollback()
