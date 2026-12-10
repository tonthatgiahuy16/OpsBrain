import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import uuid4

from src.retrieval.full_text_search import build_full_text_query, full_text_top_k
from tests.test_vector_search import (
    OTHER_SAMPLE_DOCUMENT,
    SAMPLE_DOCUMENT,
    _seed_embedded_document,
)


@pytest.mark.asyncio
async def test_full_text_search_filters_acl_allowlist_before_rank_and_limit(
    migration_database_engine,
):
    """A denied exact-match document cannot consume the authorized top-k budget."""
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed = await _seed_embedded_document(
                session, source_document=OTHER_SAMPLE_DOCUMENT,
            )
            denied = await _seed_embedded_document(
                session,
                organization_id=allowed["organization_id"],
                source_document=SAMPLE_DOCUMENT,
            )
            unrestricted = await full_text_top_k(
                session,
                organization_id=allowed["organization_id"],
                allowed_document_pks={allowed["document_pk"], denied["document_pk"]},
                question="fraud OR payment",
                full_text_configuration="english",
                top_k=1,
            )
            assert unrestricted
            assert unrestricted[0].document_pk == denied["document_pk"]

            authorized = await full_text_top_k(
                session,
                organization_id=allowed["organization_id"],
                allowed_document_pks={allowed["document_pk"]},
                question="fraud OR payment",
                full_text_configuration="english",
                top_k=10,
            )
            assert authorized
            assert {hit.document_pk for hit in authorized} == {allowed["document_pk"]}
        finally:
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_full_text_search_rejects_unsupported_configuration():
    with pytest.raises(ValueError, match="unsupported full-text configuration"):
        await full_text_top_k(
            None,
            organization_id=uuid4(),
            allowed_document_pks={uuid4()},
            question="payment",
            full_text_configuration="simple",
            top_k=1,
        )


def test_build_full_text_query_tokenizes_identifiers_and_strips_operators():
    assert (
        build_full_text_query(
            'What exact RATE_LIMIT_BURST_CAPACITY or "auth-gateway" v3.3.0-rc1 and -flag?'
        )
        == "What OR exact OR RATE_LIMIT_BURST_CAPACITY OR auth-gateway OR v3.3.0-rc1 OR and OR flag"
    )
    assert build_full_text_query("Fraud or fraud") == "Fraud"
    assert build_full_text_query("??? ---") == ""


@pytest.mark.asyncio
async def test_full_text_search_returns_empty_when_question_has_no_tokens():
    assert (
        await full_text_top_k(
            None,
            organization_id=uuid4(),
            allowed_document_pks={uuid4()},
            question="??? ---",
            full_text_configuration="english",
            top_k=5,
        )
        == []
    )


@pytest.mark.asyncio
async def test_full_text_search_matches_natural_language_question_with_s1_or_tokens(
    migration_database_engine,
):
    """Natural-language framing words do not suppress matching identifier terms."""
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed = await _seed_embedded_document(
                session, source_document=OTHER_SAMPLE_DOCUMENT,
            )
            denied = await _seed_embedded_document(
                session,
                organization_id=allowed["organization_id"],
                source_document=SAMPLE_DOCUMENT,
            )
            hits = await full_text_top_k(
                session,
                organization_id=allowed["organization_id"],
                allowed_document_pks={allowed["document_pk"]},
                question="What exact error threshold caused payment transaction spike or 9999?",
                full_text_configuration="english",
                top_k=5,
            )
            assert hits
            assert {hit.document_pk for hit in hits} == {allowed["document_pk"]}
            assert denied["document_pk"] not in {hit.document_pk for hit in hits}
        finally:
            await session.close()
            await transaction.rollback()


def _write_test_doc(directory, *, document_id: str, title: str, body: str, access_scope: str = "organization"):
    path = directory / f"{document_id}.md"
    scope_lines = [f"access_scope: {access_scope}"]
    if access_scope == "restricted":
        scope_lines.extend(["allowed_teams:", "  - security-team"])
    path.write_text(
        "\n".join(
            [
                "---",
                "schema_version: 1",
                f"document_id: {document_id}",
                "document_type: service",
                f"title: {title}",
                "document_status: active",
                "review_state: in_review",
                "owner_team: commerce-platform",
                "provenance_type: synthetic",
                *scope_lines,
                "criticality: high",
                "tags:",
                "  - synthetic",
                "---",
                "",
                f"# {title}",
                "",
                "## Details",
                "",
                body,
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path


@pytest.mark.asyncio
async def test_full_text_search_denied_documents_do_not_change_df_rank_or_score(
    migration_database_engine, tmp_path,
):
    """Unauthorized documents must never perturb N_doc, DF, IDF, rank, or score."""
    doc_a = _write_test_doc(
        tmp_path,
        document_id="acl-df-allowed-a",
        title="Allowed Service A",
        body="Service queue handles UNIQUE_TX_CODE retry processing.",
    )
    doc_b = _write_test_doc(
        tmp_path,
        document_id="acl-df-allowed-b",
        title="Allowed Service B",
        body="Service router handles standard queue routing without code.",
    )
    denied_paths = [
        _write_test_doc(
            tmp_path,
            document_id=f"acl-df-denied-{idx}",
            title=f"Restricted Service {idx}",
            body="Service queue handles UNIQUE_TX_CODE retry processing in restricted vault.",
            access_scope="restricted",
        )
        for idx in range(3)
    ]

    from src.authorization.acl import resolve_readable_document_pks
    from src.models.storage import Team

    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            allowed_a = await _seed_embedded_document(session, source_document=doc_a)
            org_id = allowed_a["organization_id"]
            principal_id = allowed_a["configuration"].created_by_principal_id
            allowed_b = await _seed_embedded_document(
                session, organization_id=org_id, source_document=doc_b,
            )
            session.add(
                Team(
                    organization_id=org_id,
                    team_key="security-team",
                    display_name="Security Team",
                    status="active",
                )
            )
            await session.flush()
            allowlist = await resolve_readable_document_pks(
                session, organization_id=org_id, principal_id=principal_id,
            )
            assert allowlist == {allowed_a["document_pk"], allowed_b["document_pk"]}

            baseline = await full_text_top_k(
                session,
                organization_id=org_id,
                allowed_document_pks=allowlist,
                question="Where is UNIQUE_TX_CODE used in service queue?",
                full_text_configuration="english",
                top_k=5,
            )
            assert baseline
            baseline_pairs = [(hit.chunk_id, hit.score) for hit in baseline]

            for dpath in denied_paths:
                denied = await _seed_embedded_document(
                    session, organization_id=org_id, source_document=dpath,
                )
                assert denied["document_pk"] not in allowlist

            resolved_after = await resolve_readable_document_pks(
                session, organization_id=org_id, principal_id=principal_id,
            )
            assert resolved_after == allowlist

            after_denied = await full_text_top_k(
                session,
                organization_id=org_id,
                allowed_document_pks=resolved_after,
                question="Where is UNIQUE_TX_CODE used in service queue?",
                full_text_configuration="english",
                top_k=5,
            )
            assert [(hit.chunk_id, hit.score) for hit in after_denied] == baseline_pairs
        finally:
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_full_text_search_ignores_stopwords_and_filters_low_coverage_noise(
    migration_database_engine, tmp_path,
):
    target_doc = _write_test_doc(
        tmp_path,
        document_id="idf-exact-target",
        title="Target Service",
        body="Service rollback documented EXACT_CODE_77 during retries.",
    )
    noise_doc = _write_test_doc(
        tmp_path,
        document_id="idf-generic-noise",
        title="Noise Service",
        body="Service triage baseline overview.",
    )
    filler_doc = _write_test_doc(
        tmp_path,
        document_id="idf-other-doc",
        title="Billing Service",
        body="Service billing reconciliation batch jobs run nightly.",
    )

    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        try:
            target = await _seed_embedded_document(session, source_document=target_doc)
            org_id = target["organization_id"]
            noise = await _seed_embedded_document(
                session, organization_id=org_id, source_document=noise_doc,
            )
            filler = await _seed_embedded_document(
                session, organization_id=org_id, source_document=filler_doc,
            )
            allowlist = {target["document_pk"], noise["document_pk"], filler["document_pk"]}

            hits = await full_text_top_k(
                session,
                organization_id=org_id,
                allowed_document_pks=allowlist,
                question="Where is EXACT_CODE_77 rollback documented for service?",
                full_text_configuration="english",
                top_k=5,
            )
            assert [hit.document_pk for hit in hits] == [target["document_pk"]]
        finally:
            await session.close()
            await transaction.rollback()


@pytest.mark.asyncio
async def test_full_text_search_bounds_candidate_rows_in_database(
    migration_database_engine, tmp_path,
):
    """A broad OR query must apply the candidate limit before returning rows."""
    from sqlalchemy import event

    paths = [
        _write_test_doc(
            tmp_path,
            document_id=f"bounded-fts-{idx}",
            title=f"Bounded FTS {idx}",
            body="Shared service queue troubleshooting details.",
        )
        for idx in range(3)
    ]
    async with migration_database_engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(bind=connection, expire_on_commit=False)
        statements: list[str] = []

        def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
            statements.append(statement)

        try:
            first = await _seed_embedded_document(session, source_document=paths[0])
            other = [
                await _seed_embedded_document(
                    session,
                    organization_id=first["organization_id"],
                    source_document=path,
                )
                for path in paths[1:]
            ]
            event.listen(connection.sync_connection, "before_cursor_execute", capture)
            hits = await full_text_top_k(
                session,
                organization_id=first["organization_id"],
                allowed_document_pks={
                    first["document_pk"], *(item["document_pk"] for item in other)
                },
                question="service queue troubleshooting",
                full_text_configuration="english",
                top_k=1,
            )
            assert len(hits) == 1
            candidate_queries = [
                sql for sql in statements
                if "chunks.id" in sql.split("FROM", 1)[0]
                and "chunk_full_text_indexes" in sql
            ]
            assert candidate_queries
            assert all("LIMIT" in sql.upper() for sql in candidate_queries)
        finally:
            event.remove(connection.sync_connection, "before_cursor_execute", capture)
            await session.close()
            await transaction.rollback()
