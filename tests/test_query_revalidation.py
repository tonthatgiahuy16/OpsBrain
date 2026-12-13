"""Authorization, evidence revalidation and transaction boundary tests for /api/v1/queries."""

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from src.api import queries
from src.ingestion.ollama_embeddings import OllamaEmbeddingError
from src.main import app
from src.models.storage import (
    AuditEvent,
    DerivedSet,
    Document,
    DocumentVersion,
    DocumentVersionAclEntry,
    PrincipalRoleMembership,
    Role,
)
from src.retrieval.answer_plan import AnswerPlan, PlanPart
from src.retrieval.generation import GeneratedAnswer, GenerationUnavailable
from tests.test_query_acl import _seed_acl_documents
from tests.test_query_security import (
    _configure_endpoint,
    _delete_query_capability,
    _post,
)


def _plan_for(evidence: list[dict], *, indexes: tuple[int, ...] = (0,)) -> AnswerPlan:
    parts = tuple(
        PlanPart(
            index=i,
            citation_id=evidence[idx]["citation_id"],
            quote=evidence[idx]["excerpt"][:40],
            anchor="evidence",
        )
        for i, idx in enumerate(indexes, start=1)
    )
    return AnswerPlan(parts)


async def _query_audit_events(session: AsyncSession, *, organization_id) -> list[AuditEvent]:
    return list((await session.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.organization_id == organization_id,
            AuditEvent.event_type.like("query.%"),
        )
        .order_by(AuditEvent.occurred_at)
    )).all())


async def _revoke_document_access(session: AsyncSession, *, document_pk) -> None:
    """Revoke read access by revoking active memberships for roles bound to this doc's ACL.

    ``document_version_acl_entries`` is immutable in PostgreSQL; production revokes
    access via role/team membership revocation (not deleting historical ACL snapshots).
    """
    role_ids = select(DocumentVersionAclEntry.role_id).where(
        DocumentVersionAclEntry.document_pk == document_pk,
        DocumentVersionAclEntry.role_id.is_not(None),
    )
    await session.execute(
        update(PrincipalRoleMembership)
        .where(PrincipalRoleMembership.role_id.in_(role_ids))
        .values(status="revoked")
    )
    await session.flush()


async def _cleanup_organization(migration_database_engine, *, org_id) -> None:
    """Delete test rows in FK-safe order using existing repo cleanup convention."""
    statements = (
        "DELETE FROM audit_events WHERE organization_id = :org_id",
        "DELETE FROM document_review_decisions WHERE organization_id = :org_id",
        "DELETE FROM document_relationships WHERE organization_id = :org_id",
        "DELETE FROM chunk_full_text_indexes WHERE organization_id = :org_id",
        "DELETE FROM chunk_embeddings WHERE organization_id = :org_id",
        "DELETE FROM chunks WHERE organization_id = :org_id",
        "DELETE FROM derived_sets WHERE organization_id = :org_id",
        "DELETE FROM derived_configurations WHERE organization_id = :org_id",
        "DELETE FROM document_version_acl_entries WHERE organization_id = :org_id",
        "UPDATE documents SET current_version_id = NULL WHERE organization_id = :org_id",
        "DELETE FROM document_versions WHERE organization_id = :org_id",
        "DELETE FROM documents WHERE organization_id = :org_id",
        "DELETE FROM role_capabilities WHERE organization_id = :org_id",
        "DELETE FROM principal_role_memberships WHERE organization_id = :org_id",
        "DELETE FROM principal_team_memberships WHERE organization_id = :org_id",
        "DELETE FROM roles WHERE organization_id = :org_id",
        "DELETE FROM teams WHERE organization_id = :org_id",
        "DELETE FROM principals WHERE organization_id = :org_id",
        "DELETE FROM organizations WHERE id = :org_id",
    )
    async with migration_database_engine.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        for sql in statements:
            await conn.execute(text(sql), {"org_id": org_id})


@pytest.mark.asyncio
@pytest.mark.parametrize("revoke_stage", ["embedding", "planner", "generator"])
async def test_capability_revoked_mid_request_returns_403_and_single_denied_audit(
    migration_database_engine, monkeypatch, revoke_stage: str,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )

            class RevokingEmbeddingClient:
                async def embed_texts(self, inputs):
                    if revoke_stage == "embedding":
                        await _delete_query_capability(
                            session, organization_id=allowed["organization_id"],
                        )
                    return [[1.0] + [0.0] * 383 for _ in inputs]

            async def fake_embedding_client(configuration):
                return RevokingEmbeddingClient()

            async def fake_planner(question, evidence, *, revalidate_before_appeal=None):
                if revoke_stage == "planner":
                    await _delete_query_capability(
                        session, organization_id=allowed["organization_id"],
                    )
                return _plan_for(evidence)

            async def fake_generator(question, selected_evidence, *, plan_parts=()):
                if revoke_stage == "generator":
                    await _delete_query_capability(
                        session, organization_id=allowed["organization_id"],
                    )
                return GeneratedAnswer(
                    answer="Authorized evidence statement.",
                    citations=tuple(item["citation_id"] for item in selected_evidence),
                    model="fake-model",
                )

            monkeypatch.setattr(queries, "get_embedding_client", fake_embedding_client)
            monkeypatch.setattr(queries, "plan_answer_sufficiency", fake_planner)
            monkeypatch.setattr(queries, "generate_answer", fake_generator)

            response = await _post({"question": "restricted evidence", "response_mode": "answer"})
            assert response.status_code == 403
            body = response.json()
            assert body["error"]["code"] == "query_forbidden"
            assert "answer" not in body
            assert "evidence" not in body

            events = await _query_audit_events(
                session, organization_id=allowed["organization_id"],
            )
            assert [e.event_type for e in events] == ["query.denied"]
            assert events[0].reason_code == "query_forbidden"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_role_membership_revoked_in_generator_returns_403_query_forbidden(
    migration_database_engine, monkeypatch,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )

            async def fake_planner(question, evidence, *, revalidate_before_appeal=None):
                return _plan_for(evidence)

            async def fake_generator(question, selected_evidence, *, plan_parts=()):
                await session.execute(
                    update(PrincipalRoleMembership)
                    .where(
                        PrincipalRoleMembership.organization_id == allowed["organization_id"],
                        PrincipalRoleMembership.principal_id == viewer.id,
                    )
                    .values(status="revoked")
                )
                await session.flush()
                return GeneratedAnswer(
                    answer="Should not be returned.",
                    citations=tuple(item["citation_id"] for item in selected_evidence),
                    model="fake-model",
                )

            monkeypatch.setattr(queries, "plan_answer_sufficiency", fake_planner)
            monkeypatch.setattr(queries, "generate_answer", fake_generator)

            response = await _post({"question": "restricted evidence", "response_mode": "answer"})
            assert response.status_code == 403
            assert response.json()["error"]["code"] == "query_forbidden"

            events = await _query_audit_events(
                session, organization_id=allowed["organization_id"],
            )
            assert [e.event_type for e in events] == ["query.denied"]
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["planner", "generator"])
@pytest.mark.parametrize(
    "mutation",
    ["revoke_acl", "deactivate_derived_set", "replace_version", "expire_effective_until"],
)
async def test_evidence_invalidated_mid_request_abstains_without_disclosure(
    migration_database_engine, monkeypatch, stage: str, mutation: str,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )
            generator_called = False

            async def apply_mutation():
                if mutation == "revoke_acl":
                    await _revoke_document_access(session, document_pk=allowed["document_pk"])
                elif mutation == "deactivate_derived_set":
                    await session.execute(
                        update(DerivedSet)
                        .where(DerivedSet.organization_id == allowed["organization_id"])
                        .values(is_active=False)
                    )
                    await session.flush()
                elif mutation == "replace_version":
                    new_version_id = uuid4()
                    current = await session.get(DocumentVersion, allowed["version"].id)
                    assert current is not None
                    session.add(DocumentVersion(
                        id=new_version_id,
                        organization_id=allowed["organization_id"],
                        document_pk=allowed["document_pk"],
                        parent_version_id=current.id,
                        version_number=current.version_number + 1,
                        schema_version=current.schema_version,
                        canonicalization_version=current.canonicalization_version,
                        hash_algorithm=current.hash_algorithm,
                        content_hash="f" * 64,
                        title=current.title,
                        owner_team=current.owner_team,
                        source_uri=current.source_uri,
                        source_refs=list(current.source_refs),
                        tags=list(current.tags),
                        markdown_body=current.markdown_body,
                        frontmatter_snapshot=dict(current.frontmatter_snapshot),
                        review_state="approved",
                        document_status="active",
                        provenance_type=current.provenance_type,
                        access_scope=current.access_scope,
                        effective_from=current.effective_from,
                        effective_until=current.effective_until,
                        change_kind="content_update",
                        created_by_principal_id=current.created_by_principal_id,
                    ))
                    await session.flush()
                    await session.execute(
                        update(Document)
                        .where(Document.id == allowed["document_pk"])
                        .values(current_version_id=new_version_id)
                    )
                    await session.flush()
                elif mutation == "expire_effective_until":
                    await session.execute(
                        update(DocumentVersion)
                        .where(DocumentVersion.id == allowed["version"].id)
                        .values(effective_until=datetime.now(timezone.utc) - timedelta(seconds=5))
                    )
                    await session.flush()

            async def fake_planner(question, evidence, *, revalidate_before_appeal=None):
                if stage == "planner":
                    await apply_mutation()
                return _plan_for(evidence)

            async def fake_generator(question, selected_evidence, *, plan_parts=()):
                nonlocal generator_called
                generator_called = True
                if stage == "generator":
                    await apply_mutation()
                return GeneratedAnswer(
                    answer="Sensitive statement that must be discarded.",
                    citations=tuple(item["citation_id"] for item in selected_evidence),
                    model="fake-model",
                )

            monkeypatch.setattr(queries, "plan_answer_sufficiency", fake_planner)
            monkeypatch.setattr(queries, "generate_answer", fake_generator)

            response = await _post({"question": "restricted evidence", "response_mode": "answer"})
            assert response.status_code == 200
            body = response.json()
            assert body["status"] == "abstained"
            assert body["abstained"] is True
            assert body["abstention_reason"] == "no_eligible_evidence"
            assert body["answer"] is None
            assert body["citations"] == []
            assert body["evidence"] == []
            if stage == "planner":
                assert generator_called is False

            events = await _query_audit_events(
                session, organization_id=allowed["organization_id"],
            )
            assert [e.event_type for e in events] == ["query.abstained"]
            assert events[0].details["evidence_count"] == 0
            if stage == "generator":
                assert events[0].details["latency_ms"]["generation"] is not None
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("selection", ["both", "only_revoked"], ids=["multi", "single"])
@pytest.mark.parametrize("phase", ["planner", "generator"])
async def test_partial_invalidation_discards_entire_multi_source_answer(
    migration_database_engine, monkeypatch, selection, phase,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed, second, viewer, _ = await _seed_acl_documents(session)
            # Grant viewer temporary access to the second restricted document via a separate role.
            second_role = Role(
                id=uuid4(),
                organization_id=allowed["organization_id"],
                role_key=f"second-reader-{uuid4()}",
                display_name="Second reader",
                status="active",
            )
            session.add(second_role)
            await session.flush()
            session.add_all([
                DocumentVersionAclEntry(
                    organization_id=allowed["organization_id"],
                    document_pk=second["document_pk"],
                    document_version_id=second["version"].id,
                    role_id=second_role.id,
                ),
                PrincipalRoleMembership(
                    organization_id=allowed["organization_id"],
                    principal_id=viewer.id,
                    role_id=second_role.id,
                    status="active",
                ),
            ])
            await session.flush()

            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )

            async def fake_planner(question, evidence, *, revalidate_before_appeal=None):
                # Select one citation from each distinct document.
                seen_docs: set[str] = set()
                chosen: list[int] = []
                for idx, item in enumerate(evidence):
                    if item["document_id"] not in seen_docs:
                        seen_docs.add(item["document_id"])
                        chosen.append(idx)
                    if len(chosen) == 2:
                        break
                assert len(chosen) == 2
                if selection == "only_revoked":
                    chosen = [i for i in chosen if evidence[i]["document_id"] == "restricted-blocked"]
                    assert len(chosen) == 1
                if phase == "planner":
                    await _revoke_document_access(session, document_pk=second["document_pk"])
                return _plan_for(evidence, indexes=tuple(chosen))

            async def fake_generator(question, selected_evidence, *, plan_parts=()):
                assert phase == "generator", "Invalid planner selection reached generation"
                await _revoke_document_access(session, document_pk=second["document_pk"])
                return GeneratedAnswer(
                    answer="Combined answer using both sources.",
                    citations=tuple(item["citation_id"] for item in selected_evidence),
                    model="fake-model",
                )

            monkeypatch.setattr(queries, "plan_answer_sufficiency", fake_planner)
            monkeypatch.setattr(queries, "generate_answer", fake_generator)

            response = await _post({"question": "restricted evidence", "response_mode": "answer", "top_k": 5})
            assert response.status_code == 200
            body = response.json()
            assert body["status"] == "abstained"
            assert body["abstention_reason"] == "insufficient_evidence"
            assert body["answer"] is None
            assert body["citations"] == []
            assert body["evidence"] == []

            events = await _query_audit_events(
                session, organization_id=allowed["organization_id"],
            )
            assert [e.event_type for e in events] == ["query.abstained"]
            assert events[0].reason_code == "insufficient_evidence"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_evidence_only_revoked_during_embedding_abstains(
    migration_database_engine, monkeypatch,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )

            class RevokingEmbeddingClient:
                async def embed_texts(self, inputs):
                    await _revoke_document_access(session, document_pk=allowed["document_pk"])
                    return [[1.0] + [0.0] * 383 for _ in inputs]

            async def fake_embedding_client(configuration):
                return RevokingEmbeddingClient()

            monkeypatch.setattr(queries, "get_embedding_client", fake_embedding_client)

            response = await _post({"question": "restricted evidence", "response_mode": "evidence_only"})
            assert response.status_code == 200
            body = response.json()
            assert body["status"] == "abstained"
            assert body["evidence"] == []
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_capability_denial_takes_precedence_over_generation_failure(
    migration_database_engine, monkeypatch,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )

            async def fake_planner(question, evidence, *, revalidate_before_appeal=None):
                return _plan_for(evidence)

            async def failing_generator(question, selected_evidence, *, plan_parts=()):
                await _delete_query_capability(
                    session, organization_id=allowed["organization_id"],
                )
                raise GenerationUnavailable("ollama_down")

            monkeypatch.setattr(queries, "plan_answer_sufficiency", fake_planner)
            monkeypatch.setattr(queries, "generate_answer", failing_generator)

            response = await _post({"question": "restricted evidence", "response_mode": "answer"})
            assert response.status_code == 403
            assert response.json()["error"]["code"] == "query_forbidden"

            events = await _query_audit_events(
                session, organization_id=allowed["organization_id"],
            )
            assert [e.event_type for e in events] == ["query.denied"]
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_revalidation_db_error_returns_503_retrieval_unavailable(
    migration_database_engine, monkeypatch,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )

            async def fake_planner(question, evidence, *, revalidate_before_appeal=None):
                return _plan_for(evidence)

            async def failing_revalidate(sess, *, principal, bindings):
                raise OperationalError("SELECT 1", {}, Exception("db down"))

            monkeypatch.setattr(queries, "plan_answer_sufficiency", fake_planner)
            monkeypatch.setattr(queries, "_revalidate_evidence_bindings", failing_revalidate)

            response = await _post({"question": "restricted evidence", "response_mode": "answer"})
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "retrieval_unavailable"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("response_mode", ["evidence_only", "answer"])
async def test_capability_revoked_during_ranking_returns_403_before_planner_or_response(
    migration_database_engine, monkeypatch, response_mode: str,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )
            orig_rrf = queries.reciprocal_rank_fusion
            planner_called = False

            def revoking_rrf(**kwargs):
                return orig_rrf(**kwargs)

            orig_vector = queries.vector_top_k

            async def revoking_vector_top_k(sess, **kwargs):
                hits = await orig_vector(sess, **kwargs)
                await _delete_query_capability(
                    sess, organization_id=allowed["organization_id"],
                )
                return hits

            async def fake_planner(question, evidence, *, revalidate_before_appeal=None):
                nonlocal planner_called
                planner_called = True
                return _plan_for(evidence)

            monkeypatch.setattr(queries, "reciprocal_rank_fusion", revoking_rrf)
            monkeypatch.setattr(queries, "vector_top_k", revoking_vector_top_k)
            monkeypatch.setattr(queries, "plan_answer_sufficiency", fake_planner)

            response = await _post({
                "question": "restricted evidence",
                "response_mode": response_mode,
            })
            assert response.status_code == 403
            assert response.json()["error"]["code"] == "query_forbidden"
            assert planner_called is False

            events = await _query_audit_events(
                session, organization_id=allowed["organization_id"],
            )
            assert [e.event_type for e in events] == ["query.denied"]
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("revoke_capability", [False, True])
async def test_embedding_failure_checks_capability_and_audits(
    migration_database_engine, monkeypatch, revoke_capability: bool,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )

            class FailingEmbeddingClient:
                async def embed_texts(self, inputs):
                    if revoke_capability:
                        await _delete_query_capability(
                            session, organization_id=allowed["organization_id"],
                        )
                    raise OllamaEmbeddingError("ollama_down", retryable=True)

            async def fake_embedding_client(configuration):
                return FailingEmbeddingClient()

            monkeypatch.setattr(queries, "get_embedding_client", fake_embedding_client)

            response = await _post({"question": "restricted evidence"})
            events = await _query_audit_events(
                session, organization_id=allowed["organization_id"],
            )
            if revoke_capability:
                assert response.status_code == 403
                assert response.json()["error"]["code"] == "query_forbidden"
                assert [e.event_type for e in events] == ["query.denied"]
            else:
                assert response.status_code == 503
                assert response.json()["error"]["code"] == "embedding_unavailable"
                assert [e.event_type for e in events] == ["query.failed"]
                assert events[0].reason_code == "embedding_unavailable"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_acl_resolution_db_error_returns_503_retrieval_unavailable(
    migration_database_engine, monkeypatch,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )
            orig_resolve = queries.resolve_readable_document_pks
            calls = 0

            async def flaky_resolve(sess, **kwargs):
                nonlocal calls
                calls += 1
                if calls >= 2:
                    raise OperationalError("SELECT 1", {}, Exception("db down"))
                return await orig_resolve(sess, **kwargs)

            monkeypatch.setattr(queries, "resolve_readable_document_pks", flaky_resolve)

            response = await _post({"question": "restricted evidence"})
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "retrieval_unavailable"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("response_mode", ["evidence_only", "answer"])
async def test_capability_revoked_when_no_candidates_returns_403_not_abstain(
    migration_database_engine, monkeypatch, response_mode: str,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )

            async def empty_vector_top_k(sess, **kwargs):
                await _delete_query_capability(
                    sess, organization_id=allowed["organization_id"],
                )
                return []

            async def empty_fts_top_k(sess, **kwargs):
                return []

            monkeypatch.setattr(queries, "vector_top_k", empty_vector_top_k)
            monkeypatch.setattr(queries, "full_text_top_k", empty_fts_top_k)

            response = await _post({
                "question": "restricted evidence",
                "response_mode": response_mode,
            })
            assert response.status_code == 403
            assert response.json()["error"]["code"] == "query_forbidden"

            events = await _query_audit_events(
                session, organization_id=allowed["organization_id"],
            )
            assert [e.event_type for e in events] == ["query.denied"]
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", [
    "initial_capability", "initial_acl", "post_ranking_capability", "citation",
])
async def test_authorization_db_errors_return_503_retrieval_unavailable(
    migration_database_engine, monkeypatch, boundary: str,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )
            # Release only the seed savepoint so recovery can still audit this principal.
            await session.commit()
            orig_cap = queries.principal_has_capability
            cap_calls = 0

            if boundary == "citation":
                execute = session.execute

                async def fail_citation(statement, *args, **kwargs):
                    entities = {col.get("entity") for col in getattr(statement, "column_descriptions", [])}
                    if {Document, DocumentVersion, DerivedSet}.issubset(entities):
                        raise OperationalError("SELECT 1", {}, Exception("db down"))
                    return await execute(statement, *args, **kwargs)

                monkeypatch.setattr(session, "execute", fail_citation)
            elif boundary == "initial_capability":
                async def fail_cap(sess, **kwargs):
                    raise OperationalError("SELECT 1", {}, Exception("db down"))

                monkeypatch.setattr(queries, "principal_has_capability", fail_cap)
            elif boundary == "initial_acl":
                async def fail_resolve(sess, **kwargs):
                    raise OperationalError("SELECT 1", {}, Exception("db down"))

                monkeypatch.setattr(queries, "resolve_readable_document_pks", fail_resolve)
            else:
                async def fail_third_cap(sess, **kwargs):
                    nonlocal cap_calls
                    cap_calls += 1
                    if cap_calls >= 3:
                        raise OperationalError("SELECT 1", {}, Exception("db down"))
                    return await orig_cap(sess, **kwargs)

                monkeypatch.setattr(queries, "principal_has_capability", fail_third_cap)

            response = await _post({"question": "restricted evidence"})
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "retrieval_unavailable"
            events = await _query_audit_events(session, organization_id=allowed["organization_id"])
            assert [(event.event_type, event.reason_code) for event in events] == [
                ("query.failed", "retrieval_unavailable"),
            ]
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_planner_abstention_after_acl_revoke_reports_no_eligible_evidence(
    migration_database_engine, monkeypatch,
):
    from src.retrieval.answer_plan import PlanAbstention

    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )

            async def revoking_abstaining_planner(question, evidence, *, revalidate_before_appeal=None):
                await _revoke_document_access(session, document_pk=allowed["document_pk"])
                return PlanAbstention.MODEL

            monkeypatch.setattr(queries, "plan_answer_sufficiency", revoking_abstaining_planner)

            response = await _post({"question": "restricted evidence", "response_mode": "answer"})
            assert response.status_code == 200
            body = response.json()
            assert body["status"] == "abstained"
            assert body["abstention_reason"] == "no_eligible_evidence"

            events = await _query_audit_events(
                session, organization_id=allowed["organization_id"],
            )
            assert [e.event_type for e in events] == ["query.abstained"]
            assert events[0].reason_code == "no_eligible_evidence"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("revoke_kind", ["capability", "acl"])
async def test_appeal_revalidation_blocks_stale_context(
    migration_database_engine, monkeypatch, revoke_kind: str,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )
            appeal_called = False

            async def fake_planner(question, evidence, *, revalidate_before_appeal=None):
                nonlocal appeal_called
                if revoke_kind == "capability":
                    await _delete_query_capability(
                        session, organization_id=allowed["organization_id"],
                    )
                else:
                    await _revoke_document_access(
                        session, document_pk=allowed["document_pk"],
                    )
                assert revalidate_before_appeal is not None
                if not await revalidate_before_appeal():
                    from src.retrieval.answer_plan import PlanAbstention
                    return PlanAbstention.EMPTY
                appeal_called = True
                return _plan_for(evidence)

            monkeypatch.setattr(queries, "plan_answer_sufficiency", fake_planner)

            response = await _post({"question": "restricted evidence", "response_mode": "answer"})
            assert appeal_called is False
            events = await _query_audit_events(
                session, organization_id=allowed["organization_id"],
            )
            if revoke_kind == "capability":
                assert response.status_code == 403
                assert response.json()["error"]["code"] == "query_forbidden"
                assert [e.event_type for e in events] == ["query.denied"]
            else:
                assert response.status_code == 200
                assert response.json()["status"] == "abstained"
                assert response.json()["abstention_reason"] == "no_eligible_evidence"
                assert [e.event_type for e in events] == ["query.abstained"]
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_generation_failure_writes_single_query_failed_audit(
    migration_database_engine, monkeypatch,
):
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(
                session, principal=viewer, configuration=allowed["configuration"],
                monkeypatch=monkeypatch,
            )

            async def fake_planner(question, evidence, *, revalidate_before_appeal=None):
                return _plan_for(evidence)

            async def failing_generator(question, selected_evidence, *, plan_parts=()):
                raise GenerationUnavailable("timeout")

            monkeypatch.setattr(queries, "plan_answer_sufficiency", fake_planner)
            monkeypatch.setattr(queries, "generate_answer", failing_generator)

            response = await _post({"question": "restricted evidence", "response_mode": "answer"})
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "generation_unavailable"

            events = await _query_audit_events(
                session, organization_id=allowed["organization_id"],
            )
            assert [e.event_type for e in events] == ["query.failed"]
            assert events[0].reason_code == "generation_unavailable"
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("revocation_kind", ["revoke_acl", "deactivate_derived_set"])
async def test_concurrent_revocation_with_runtime_role_and_pool_release(
    migration_database_engine, database_engine, monkeypatch, revocation_kind: str,
):
    """Two independent connections coordinated with asyncio.Event on opsbrain_app role.

    Also verifies the connection pool holds zero checked-out connections while
    waiting inside embedding, planner and generator.
    """
    generator_entered = asyncio.Event()
    allow_generator_finish = asyncio.Event()
    checked_out_during_wait: dict[str, int] = {}

    async with AsyncSession(migration_database_engine, expire_on_commit=False) as setup_session:
        allowed, _, viewer, _ = await _seed_acl_documents(setup_session)
        org_id = allowed["organization_id"]
        doc_pk = allowed["document_pk"]
        config = allowed["configuration"]
        await setup_session.commit()

    async with AsyncSession(database_engine, expire_on_commit=False) as query_session:
        try:
            _configure_endpoint(
                query_session, principal=viewer, configuration=config,
                monkeypatch=monkeypatch,
            )

            async def rls_principal():
                await queries.set_rls_context(
                    query_session,
                    organization_id=viewer.organization_id,
                    principal_id=viewer.id,
                )
                return queries.AuthenticatedPrincipal(
                    id=viewer.id, organization_id=viewer.organization_id,
                )

            app.dependency_overrides[queries.get_authenticated_principal] = rls_principal

            class PoolCheckingEmbeddingClient:
                async def embed_texts(self, inputs):
                    checked_out_during_wait["embedding"] = database_engine.pool.checkedout()
                    return [[1.0] + [0.0] * 383 for _ in inputs]

            async def fake_embedding_client(configuration):
                return PoolCheckingEmbeddingClient()

            async def fake_planner(question, evidence, *, revalidate_before_appeal=None):
                checked_out_during_wait["planner"] = database_engine.pool.checkedout()
                return _plan_for(evidence)

            async def fake_generator(question, selected_evidence, *, plan_parts=()):
                checked_out_during_wait["generator"] = database_engine.pool.checkedout()
                generator_entered.set()
                await allow_generator_finish.wait()
                return GeneratedAnswer(
                    answer="Stale answer from revoked source.",
                    citations=tuple(item["citation_id"] for item in selected_evidence),
                    model="fake-model",
                )

            monkeypatch.setattr(queries, "get_embedding_client", fake_embedding_client)
            monkeypatch.setattr(queries, "plan_answer_sufficiency", fake_planner)
            monkeypatch.setattr(queries, "generate_answer", fake_generator)

            async def revoke_from_second_connection():
                await generator_entered.wait()
                async with AsyncSession(
                    migration_database_engine, expire_on_commit=False,
                ) as revoker_session:
                    if revocation_kind == "revoke_acl":
                        await _revoke_document_access(revoker_session, document_pk=doc_pk)
                    else:
                        await revoker_session.execute(
                            update(DerivedSet)
                            .where(DerivedSet.organization_id == org_id)
                            .values(is_active=False)
                        )
                    await revoker_session.commit()
                allow_generator_finish.set()

            query_task = asyncio.create_task(
                _post({"question": "restricted evidence", "response_mode": "answer"})
            )
            revoke_task = asyncio.create_task(revoke_from_second_connection())
            try:
                response, _ = await asyncio.wait_for(
                    asyncio.gather(query_task, revoke_task),
                    timeout=15.0,
                )
            finally:
                for task in (query_task, revoke_task):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(query_task, revoke_task, return_exceptions=True)

            assert checked_out_during_wait == {
                "embedding": 0,
                "planner": 0,
                "generator": 0,
            }
            assert response.status_code == 200
            body = response.json()
            assert body["status"] == "abstained"
            assert body["abstained"] is True
            assert body["abstention_reason"] == "no_eligible_evidence"
            assert body["answer"] is None
            assert body["evidence"] == []

            async with AsyncSession(
                migration_database_engine, expire_on_commit=False,
            ) as audit_session:
                events = await _query_audit_events(audit_session, organization_id=org_id)
                assert [e.event_type for e in events] == ["query.abstained"]
        finally:
            app.dependency_overrides.clear()
            await _cleanup_organization(migration_database_engine, org_id=org_id)


@pytest.mark.asyncio
async def test_rule_priority_only_sees_readable_definitions(migration_database_engine, monkeypatch, tmp_path):
    from tests import test_query_acl
    from src.retrieval.answer_plan import PlanAbstention

    for name, rule in (("allowed", "cpu_usage_warning"), ("blocked", "db_load_critical")):
        filename = f"restricted-{name}.md"
        source = (test_query_acl.FIXTURES / filename).read_text(encoding="utf8")
        source = source.replace("document_type: runbook", "document_type: alert").replace(
            "runbook_kind: diagnosis",
            f"source_system: prometheus-alertmanager\nalert_rule_ref: {rule}\nseverity: critical",
        )
        (tmp_path / filename).write_text(source + f"\nRule: {rule}\n", encoding="utf8")
    monkeypatch.setattr(test_query_acl, "FIXTURES", tmp_path)

    async with migration_database_engine.connect() as connection:
        outer = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed, _, viewer, _ = await _seed_acl_documents(session)
            _configure_endpoint(session, principal=viewer, configuration=allowed["configuration"],
                                monkeypatch=monkeypatch)
            seen = {}
            prioritize = queries.prioritize_rule_definitions

            def observe(hits, question, excerpts, **kwargs):
                seen.update(excerpts)
                return prioritize(hits, question, excerpts, **kwargs)

            async def planner(question, evidence, **kwargs):
                assert all(item["document_id"] == "restricted-allowed" for item in evidence)
                return PlanAbstention.MODEL

            monkeypatch.setattr(queries, "prioritize_rule_definitions", observe)
            monkeypatch.setattr(queries, "plan_answer_sufficiency", planner)
            response = await _post({"question": "When do cpu_usage_warning and db_load_critical fire?",
                                    "response_mode": "answer", "strategy": "hybrid"})
            assert response.status_code == 200
            assert any("cpu_usage_warning" in value for value in seen.values())
            assert all("db_load_critical" not in value for value in seen.values())
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await outer.rollback()
