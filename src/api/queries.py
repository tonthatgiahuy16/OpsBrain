"""Minimal ACL-bounded vector query endpoint."""

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from time import perf_counter
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select, text, tuple_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.errors import resolve_request_id

from src.authorization.acl import (
    readable_document_clause,
    resolve_readable_document_pks,
)
from src.authorization.rls import set_rls_context
from src.authorization.capabilities import principal_has_capability
from src.config import get_settings
from src.database import get_db
from src.ingestion.ollama_embeddings import OllamaEmbeddingClient, OllamaEmbeddingError
from src.models.storage import (
    AuditEvent,
    Chunk,
    DerivedConfiguration,
    DerivedSet,
    Document,
    DocumentVersion,
    Organization,
)
from src.retrieval.vector_search import EmbeddingProfile, active_embedding_profiles, vector_top_k
from src.retrieval.full_text_search import full_text_top_k
from src.retrieval.hybrid import (
    prioritize_rule_definitions,
    prioritize_setting_change,
    reciprocal_rank_fusion,
    requested_alert_rules,
    requested_setting_change,
    score_graph_expansion_chunks,
    select_graph_expansion_hits,
)
from src.retrieval.graph import bounded_expand
from src.retrieval.generation import (
    GenerationInvalid,
    GenerationUnavailable,
    generate_answer,
)
from src.retrieval.answer_plan import AnswerPlanInvalid, PlanAbstention, missing_answer_parts, plan_answer_sufficiency
from src.retrieval.sufficiency import SufficiencyUnavailable


router = APIRouter(prefix="/api/v1", tags=["Queries"])


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    id: UUID
    organization_id: UUID


@dataclass(frozen=True)
class _ActiveConfigurationDTO:
    configuration_key: str
    embedding_model: str
    embedding_model_revision: str | None
    embedding_dimensions: int
    full_text_configuration: str | None
    relationship_extractor_version: str | None
    configuration_payload: dict[str, object]


@dataclass(frozen=True)
class _EvidenceBinding:
    citation_id: str
    chunk_id: UUID
    document_pk: UUID
    document_id: str
    document_version_id: UUID
    derived_set_id: UUID
    relationship_document_pks: tuple[UUID, ...] = ()


class QueryContext(BaseModel):
    active_document_id: str | None = Field(default=None, min_length=1)


class RetrievalOptions(BaseModel):
    strategy: Literal["auto", "vector", "hybrid", "hybrid_graph"] = "auto"
    top_k: int = Field(default=5, ge=1, le=20)


class RetrievalRequest(BaseModel):
    question: str = Field(min_length=1, max_length=8_000)
    response_mode: Literal["evidence_only", "answer"] = "evidence_only"
    strategy: Literal["auto", "vector", "hybrid", "hybrid_graph"] | None = None
    top_k: int = Field(default=5, ge=1, le=20)
    context: QueryContext | None = None
    retrieval: RetrievalOptions | None = None

    @model_validator(mode="after")
    def _reject_conflicting_retrieval_options(self) -> "RetrievalRequest":
        if self.retrieval is None:
            return self
        if (
            "strategy" in self.model_fields_set
            and "strategy" in self.retrieval.model_fields_set
            and self.strategy is not None
            and self.strategy != self.retrieval.strategy
        ):
            raise ValueError("strategy conflicts with retrieval.strategy")
        if (
            "top_k" in self.model_fields_set
            and "top_k" in self.retrieval.model_fields_set
            and self.top_k != self.retrieval.top_k
        ):
            raise ValueError("top_k conflicts with retrieval.top_k")
        return self

    @property
    def effective_strategy(
        self,
    ) -> Literal["auto", "vector", "hybrid", "hybrid_graph"]:
        if self.strategy is not None:
            return self.strategy
        if self.retrieval is not None:
            return self.retrieval.strategy
        return "auto"

    @property
    def effective_top_k(self) -> int:
        if self.retrieval is not None:
            return self.retrieval.top_k
        return self.top_k


def _token_map() -> dict[str, str]:
    raw_value = get_settings().LOCAL_QUERY_TOKEN_MAP_JSON
    try:
        value = json.loads(raw_value)
    except json.JSONDecodeError:
        # Docker Desktop on PowerShell may strip JSON quotes from `-e` values.
        # Accept a single local mapping without quotes for development only.
        if "=" in raw_value and raw_value.count("=") == 1:
            token, principal_id = raw_value.split("=", maxsplit=1)
            value = {token: principal_id}
        else:
            raise RuntimeError("LOCAL_QUERY_TOKEN_MAP_JSON is invalid")
    if not isinstance(value, dict) or not all(
        isinstance(token, str) and isinstance(principal_id, str)
        for token, principal_id in value.items()
    ):
        raise RuntimeError("LOCAL_QUERY_TOKEN_MAP_JSON must map token to principal UUID")
    return value


async def get_authenticated_principal(
    authorization: Annotated[str | None, Header()] = None,
    session: AsyncSession = Depends(get_db),
) -> AuthenticatedPrincipal:
    """Resolve a local opaque token from server configuration, never request JSON."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "authentication_required")
    token = authorization.removeprefix("Bearer ")
    try:
        principal_id = UUID(_token_map()[token])
    except RuntimeError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "authentication_unavailable")
    except (KeyError, ValueError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "authentication_required")
    row = await session.execute(
        text(
            "SELECT id, organization_id "
            "FROM public.app_authenticate_principal(:principal_id)"
        ),
        {"principal_id": principal_id},
    )
    principal = row.one_or_none()
    if principal is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "authentication_required")
    authenticated = AuthenticatedPrincipal(id=principal[0], organization_id=principal[1])
    await set_rls_context(
        session,
        organization_id=authenticated.organization_id,
        principal_id=authenticated.id,
    )
    return authenticated


async def get_embedding_client(
    configuration: DerivedConfiguration | _ActiveConfigurationDTO,
) -> OllamaEmbeddingClient:
    return OllamaEmbeddingClient.from_settings(
        model=configuration.embedding_model,
        dimensions=configuration.embedding_dimensions,
    )


def _to_configuration_dto(
    configuration: DerivedConfiguration,
) -> _ActiveConfigurationDTO:
    return _ActiveConfigurationDTO(
        configuration_key=configuration.configuration_key,
        embedding_model=configuration.embedding_model,
        embedding_model_revision=configuration.embedding_model_revision,
        embedding_dimensions=configuration.embedding_dimensions,
        full_text_configuration=configuration.full_text_configuration,
        relationship_extractor_version=configuration.relationship_extractor_version,
        configuration_payload=dict(configuration.configuration_payload or {}),
    )


async def _active_configuration(
    session: AsyncSession, organization_id: UUID,
) -> DerivedConfiguration:
    configurations = list((await session.scalars(
        select(DerivedConfiguration).where(
            DerivedConfiguration.organization_id == organization_id,
            DerivedConfiguration.status == "active",
            DerivedConfiguration.embedding_model.is_not(None),
            DerivedConfiguration.embedding_dimensions.is_not(None),
        ).order_by(DerivedConfiguration.created_at.desc())
    )).all())
    if len(configurations) != 1:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "retrieval_unavailable")
    return configurations[0]


def _configuration_payload(
    configuration: DerivedConfiguration | _ActiveConfigurationDTO,
    *,
    generator_model: str | None = None,
) -> dict[str, object]:
    return {
        "retrieval_config_id": configuration.configuration_key,
        "embedding_model": configuration.embedding_model,
        "embedding_model_revision": configuration.embedding_model_revision,
        "embedding_dimensions": configuration.embedding_dimensions,
        "generator_model": generator_model,
    }


QUERY_CAPABILITY = "query:execute"
ACTIVE_DOCUMENT_VECTOR_BOOST = 0.05
ACTIVE_DOCUMENT_HYBRID_BOOST = 0.002


def _elapsed_ms(started: float) -> int:
    return int((perf_counter() - started) * 1_000)


def _latency_payload(
    started: float,
    *,
    retrieval: int | None = None,
    verifier: int | None = None,
    generation: int | None = None,
) -> dict[str, int | None]:
    """Report stage latency separately so CPU verifier/generator cost is visible."""
    elapsed = _elapsed_ms(started)
    return {
        "retrieval": elapsed if retrieval is None else retrieval,
        "verifier": verifier,
        "generation": generation,
        "total": elapsed,
    }


def _resolve_strategy(
    requested: Literal["auto", "vector", "hybrid", "hybrid_graph"],
    *,
    full_text_configuration: str | None,
    relationship_extractor_version: str | None = None,
) -> Literal["vector", "hybrid", "hybrid_graph"]:
    """Choose auto from available derived components without silent fallback."""
    if requested == "auto":
        return "hybrid" if full_text_configuration == "english" else "vector"
    return requested


async def _record_query_audit(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    request_id: str,
    event_type: str,
    outcome: str,
    details: dict[str, object],
    reason_code: str | None = None,
) -> None:
    """Append one query audit event without disclosing protected content.

    Disclosure policy for the query path:

    - the question text, Bearer token, excerpts and raw chunk content are never
      written; they can carry secrets and are not needed to audit the decision;
    - identifiers and scores appear only for evidence the principal was already
      allowed to receive in the response;
    - candidate counts taken before ACL filtering are never written, because
      even an aggregate count confirms that restricted material exists;
    - a refusal records the required capability, never a document reference.

    The endpoint commits the event before returning, so a denial is durable even
    though its exception aborts the response body.
    """
    session.add(
        AuditEvent(
            organization_id=principal.organization_id,
            event_type=event_type,
            outcome=outcome,
            actor_kind="principal",
            actor_principal_id=principal.id,
            request_id=request_id,
            reason_code=reason_code,
            details=details,
            occurred_at=datetime.now(timezone.utc),
        )
    )
    await session.flush()
    await session.commit()


async def _require_query_capability(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    request_id: str,
) -> None:
    """Re-verify ``query:execute`` and record a single ``query.denied`` on loss.

    Any database failure while checking capability maps to ``503`` with a
    best-effort ``query.failed`` event so callers never leak a ``500``.
    """
    try:
        has_capability = await principal_has_capability(
            session,
            organization_id=principal.organization_id,
            principal_id=principal.id,
            capability=QUERY_CAPABILITY,
        )
    except SQLAlchemyError:
        await _record_authorization_unavailable(
            session,
            principal=principal,
            request_id=request_id,
        )
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "retrieval_unavailable"
        ) from None
    if not has_capability:
        await _record_query_audit(
            session,
            principal=principal,
            request_id=request_id,
            event_type="query.denied",
            outcome="denied",
            reason_code="query_forbidden",
            details={"required_capability": QUERY_CAPABILITY},
        )
        raise HTTPException(status.HTTP_403_FORBIDDEN, "query_forbidden")


async def _resolve_readable_or_503(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    request_id: str,
    active_document_id: str | None,
) -> tuple[set[UUID], UUID | None]:
    """Resolve readable documents and optional active context doc, mapping DB errors to 503."""
    try:
        allowed_document_pks = await resolve_readable_document_pks(
            session,
            organization_id=principal.organization_id,
            principal_id=principal.id,
        )
        active_document_pk: UUID | None = None
        if active_document_id is not None:
            context_doc = await session.scalar(
                select(Document).where(
                    Document.organization_id == principal.organization_id,
                    Document.document_id == active_document_id,
                    Document.record_state == "active",
                )
            )
            if context_doc is None or context_doc.id not in allowed_document_pks:
                await _record_query_audit(
                    session,
                    principal=principal,
                    request_id=request_id,
                    event_type="query.denied",
                    outcome="denied",
                    reason_code="context_document_not_found",
                    details={"reason": "context_document_not_found"},
                )
                raise HTTPException(
                    status.HTTP_404_NOT_FOUND, "context_document_not_found"
                )
            active_document_pk = context_doc.id
        return allowed_document_pks, active_document_pk
    except HTTPException:
        raise
    except SQLAlchemyError:
        await _record_authorization_unavailable(
            session,
            principal=principal,
            request_id=request_id,
        )
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "retrieval_unavailable"
        ) from None


async def _restore_and_verify_capability(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    request_id: str,
) -> None:
    """Start a fresh RLS-scoped check and enforce ``query:execute``."""
    try:
        await set_rls_context(
            session,
            organization_id=principal.organization_id,
            principal_id=principal.id,
        )
        await _require_query_capability(
            session,
            principal=principal,
            request_id=request_id,
        )
    except HTTPException:
        raise
    except SQLAlchemyError:
        await _record_authorization_unavailable(
            session,
            principal=principal,
            request_id=request_id,
        )
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "retrieval_unavailable"
        ) from None


async def _record_authorization_unavailable(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    request_id: str,
) -> None:
    """Best-effort audit for DB failures during authorization revalidation."""
    try:
        if session.in_transaction():
            await session.rollback()
        await set_rls_context(
            session,
            organization_id=principal.organization_id,
            principal_id=principal.id,
        )
        await _record_query_audit(
            session,
            principal=principal,
            request_id=request_id,
            event_type="query.failed",
            outcome="failed",
            reason_code="retrieval_unavailable",
            details={"stage": "authorization_revalidation"},
        )
    except SQLAlchemyError:
        pass


def _eligible_evidence_clauses(
    *,
    organization_id: UUID,
    principal_id: UUID,
    document_version_id: UUID,
    now_expr,
) -> tuple[object, ...]:
    """Single source of truth for evidence eligibility across retrieval and revalidation."""
    return (
        Chunk.organization_id == organization_id,
        DerivedSet.organization_id == organization_id,
        DerivedSet.document_version_id == document_version_id,
        DerivedSet.is_active.is_(True),
        DerivedSet.status == "ready",
        Document.organization_id == organization_id,
        Document.record_state == "active",
        Document.current_version_id == DocumentVersion.id,
        DocumentVersion.organization_id == organization_id,
        DocumentVersion.document_pk == Document.id,
        DocumentVersion.review_state == "approved",
        DocumentVersion.document_status == "active",
        Organization.status == "active",
        readable_document_clause(
            organization_id=organization_id,
            principal_id=principal_id,
        ),
        (DocumentVersion.effective_from.is_(None)
         | (DocumentVersion.effective_from <= now_expr)),
        (DocumentVersion.effective_until.is_(None)
         | (DocumentVersion.effective_until > now_expr)),
    )


async def _readable_relationship_document_ids(
    session: AsyncSession,
    *,
    organization_id: UUID,
    principal_id: UUID,
    document_pks: set[UUID],
    now_expr,
) -> dict[UUID, str]:
    """Return authorized, active, approved current documents for relationship_path."""
    if not document_pks:
        return {}
    rows = (await session.execute(
        select(Document.id, Document.document_id)
        .join(Organization, Organization.id == Document.organization_id)
        .join(DocumentVersion, DocumentVersion.id == Document.current_version_id)
        .where(
            Document.organization_id == organization_id,
            Document.id.in_(document_pks),
            Document.record_state == "active",
            DocumentVersion.organization_id == organization_id,
            DocumentVersion.document_pk == Document.id,
            DocumentVersion.review_state == "approved",
            DocumentVersion.document_status == "active",
            Organization.status == "active",
            readable_document_clause(
                organization_id=organization_id,
                principal_id=principal_id,
            ),
            (DocumentVersion.effective_from.is_(None)
             | (DocumentVersion.effective_from <= now_expr)),
            (DocumentVersion.effective_until.is_(None)
             | (DocumentVersion.effective_until > now_expr)),
        )
    )).all()
    return {row[0]: row[1] for row in rows}


async def _revalidate_evidence_bindings(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    bindings: list[_EvidenceBinding],
) -> set[str]:
    """Return citation IDs whose ACL, version, temporal window and derived set remain valid."""
    if not bindings:
        return set()
    now_expr = func.clock_timestamp()
    valid_citations: set[str] = set()
    for binding in bindings:
        found = await session.scalar(
            select(Chunk.id)
            .join(Document, Document.id == Chunk.document_pk)
            .join(Organization, Organization.id == Document.organization_id)
            .join(DerivedSet, DerivedSet.id == Chunk.derived_set_id)
            .join(DocumentVersion, DocumentVersion.id == binding.document_version_id)
            .where(
                Chunk.id == binding.chunk_id,
                Chunk.document_pk == binding.document_pk,
                Chunk.derived_set_id == binding.derived_set_id,
                DerivedSet.id == binding.derived_set_id,
                *_eligible_evidence_clauses(
                    organization_id=principal.organization_id,
                    principal_id=principal.id,
                    document_version_id=binding.document_version_id,
                    now_expr=now_expr,
                ),
            )
            .limit(1)
        )
        if found is None:
            continue
        if binding.relationship_document_pks:
            required_pks = set(binding.relationship_document_pks)
            readable_rel_ids = await _readable_relationship_document_ids(
                session,
                organization_id=principal.organization_id,
                principal_id=principal.id,
                document_pks=required_pks,
                now_expr=now_expr,
            )
            if not required_pks.issubset(readable_rel_ids):
                continue
        valid_citations.add(binding.citation_id)
    return valid_citations


async def _revalidate_or_503(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    request_id: str,
    bindings: list[_EvidenceBinding],
) -> set[str]:
    try:
        return await _revalidate_evidence_bindings(
            session,
            principal=principal,
            bindings=bindings,
        )
    except SQLAlchemyError:
        await _record_authorization_unavailable(
            session,
            principal=principal,
            request_id=request_id,
        )
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "retrieval_unavailable"
        ) from None


@router.post("/queries")
async def execute_query(
    request: RetrievalRequest,
    http_request: Request,
    session: AsyncSession = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(get_authenticated_principal),
) -> dict[str, object]:
    """Return authorized vector evidence, or abstain without disclosure.

    Capability and ACL are independent gates: ``query:execute`` decides whether
    the actor may query at all (403), current ACL decides which documents may
    influence ranking, scores and citations. An actor without a capability must
    not learn whether eligible evidence exists.

    Database transactions are kept short and closed before each external Ollama
    call (embedding, planner, generator). Every subsequent transaction restores
    transaction-local RLS context and revalidates capability plus evidence
    lifecycle before using or returning results.

    Every terminal outcome appends an audit event (contract §12.6 step 10):
    ``query.denied``, ``query.abstained``, ``query.failed`` or ``query.executed``.
    """
    request_id = resolve_request_id(http_request)
    # Transaction A: authentication (dependency), capability, active configuration
    # and initial context/profile gates. Closed before calling Ollama embedding.
    await _require_query_capability(
        session, principal=principal, request_id=request_id,
    )
    started = perf_counter()
    configuration = _to_configuration_dto(
        await _active_configuration(session, principal.organization_id)
    )
    strategy_used = _resolve_strategy(
        request.effective_strategy,
        full_text_configuration=configuration.full_text_configuration,
        relationship_extractor_version=configuration.relationship_extractor_version,
    )
    if (
        strategy_used == "hybrid"
        and configuration.full_text_configuration != "english"
    ):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "retrieval_unavailable")
    if strategy_used == "hybrid_graph" and (
        configuration.full_text_configuration != "english"
        or not configuration.relationship_extractor_version
    ):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "retrieval_unavailable")
    active_document_id = (
        request.context.active_document_id if request.context is not None else None
    )
    allowed_document_pks, active_document_pk = await _resolve_readable_or_503(
        session,
        principal=principal,
        request_id=request_id,
        active_document_id=active_document_id,
    )
    profiles = await active_embedding_profiles(
        session,
        organization_id=principal.organization_id,
        allowed_document_pks=allowed_document_pks,
    )
    expected = EmbeddingProfile(
        model=configuration.embedding_model,
        revision=configuration.embedding_model_revision,
        dimensions=configuration.embedding_dimensions,
    )
    if profiles and profiles != [expected]:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "retrieval_unavailable")
    if not profiles:
        return await _abstain(
            session, principal=principal, request_id=request_id,
            request=request, configuration=configuration, started=started,
            strategy_used=strategy_used,
        )
    # Release Transaction A before the external embedding call.
    await session.commit()
    try:
        client = await get_embedding_client(configuration)
        query_embedding = (await client.embed_texts([request.question]))[0]
    except OllamaEmbeddingError:
        await _restore_and_verify_capability(
            session, principal=principal, request_id=request_id,
        )
        await _record_query_audit(
            session,
            principal=principal,
            request_id=request_id,
            event_type="query.failed",
            outcome="failed",
            reason_code="embedding_unavailable",
            details={
                "strategy": strategy_used,
                "response_mode": request.response_mode,
                "top_k": request.effective_top_k,
                "retrieval_config_id": configuration.configuration_key,
                "embedding_model": configuration.embedding_model,
                "evidence_count": 0,
                "latency_ms": _latency_payload(started),
            },
        )
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "embedding_unavailable")

    # Transaction B: restore RLS, re-verify capability and ACL, run retrieval
    # and build bound evidence. Closed before calling planner/generator.
    await _restore_and_verify_capability(
        session, principal=principal, request_id=request_id,
    )
    allowed_document_pks, active_document_pk = await _resolve_readable_or_503(
        session,
        principal=principal,
        request_id=request_id,
        active_document_id=active_document_id,
    )
    candidate_k = (
        min(max(request.effective_top_k * 4, 20), 50)
        if active_document_pk is not None or strategy_used in ("hybrid", "hybrid_graph")
        else request.effective_top_k
    )
    hits = await vector_top_k(
        session,
        organization_id=principal.organization_id,
        allowed_document_pks=allowed_document_pks,
        query_embedding=query_embedding,
        embedding_model=configuration.embedding_model,
        embedding_model_revision=configuration.embedding_model_revision,
        top_k=candidate_k,
    )
    if not hits and strategy_used == "vector":
        return await _abstain(
            session, principal=principal, request_id=request_id,
            request=request, configuration=configuration, started=started,
            strategy_used=strategy_used,
        )
    min_vector_score = get_settings().QUERY_MIN_VECTOR_SCORE
    hits = [
        hit for hit in hits
        if hit.score >= min_vector_score
    ]
    if not hits and strategy_used == "vector":
        return await _abstain(
            session, principal=principal, request_id=request_id,
            request=request, configuration=configuration, started=started,
            reason="insufficient_evidence", strategy_used=strategy_used,
        )
    full_text_hits = []
    if strategy_used in ("hybrid", "hybrid_graph"):
        full_text_hits = await full_text_top_k(
            session,
            organization_id=principal.organization_id,
            allowed_document_pks=allowed_document_pks,
            question=request.question,
            full_text_configuration=configuration.full_text_configuration,
            top_k=candidate_k,
        )
    hits = [hit for hit in hits if hit.document_pk in allowed_document_pks]
    full_text_hits = [
        hit for hit in full_text_hits if hit.document_pk in allowed_document_pks
    ]
    if not hits and not full_text_hits:
        return await _abstain(
            session, principal=principal, request_id=request_id,
            request=request, configuration=configuration, started=started,
            strategy_used=strategy_used, reason="insufficient_evidence",
        )
    vector_hits = hits
    if strategy_used in ("hybrid", "hybrid_graph"):
        hits = reciprocal_rank_fusion(
            vector_hits=vector_hits,
            full_text_hits=full_text_hits,
            top_k=candidate_k,
        )
    graph_paths: dict[UUID, tuple[tuple[UUID, str, UUID], ...]] = {}
    if strategy_used == "hybrid_graph":
        payload = configuration.configuration_payload
        seed_candidates = hits[: request.effective_top_k]
        seed_document_pks = {hit.document_pk for hit in seed_candidates}
        paths = await bounded_expand(
            session,
            organization_id=principal.organization_id,
            seed_document_pks=seed_document_pks,
            allowed_document_pks=allowed_document_pks,
            max_depth=min(int(payload.get("graph_max_depth", 2)), 3),
            max_documents=min(int(payload.get("graph_max_documents", 5)), 10),
            relationship_types=set(payload.get("graph_relationship_types", [
                "depends_on", "deploys", "affects", "analyzes", "involves", "applies_to", "monitors",
            ])),
        )
        graph_paths = {path.document_pk: path.hops for path in paths}
        graph_hits = await score_graph_expansion_chunks(
            session,
            organization_id=principal.organization_id,
            allowed_document_pks=allowed_document_pks,
            seed_document_pks=seed_document_pks,
            paths=paths,
            question=request.question,
            query_embedding=query_embedding,
            embedding_model=configuration.embedding_model,
            embedding_model_revision=configuration.embedding_model_revision,
            full_text_configuration=configuration.full_text_configuration,
            min_vector_score=min_vector_score,
            vector_hits=vector_hits,
            full_text_hits=full_text_hits,
        )
        max_graph_slots = max(
            0,
            request.effective_top_k - ((request.effective_top_k + 1) // 2),
        )
        hits = select_graph_expansion_hits(
            seed_candidates=seed_candidates,
            graph_hits=graph_hits,
            top_k=request.effective_top_k,
            max_graph_slots=max_graph_slots,
        )
    if active_document_pk is not None:
        # Apply a bounded priority boost to the active document only after ACL
        # and minimum-score gates, keeping reported vector scores unmutated.
        hits = sorted(
            hits,
            key=lambda hit: (
                -(
                    (hit.rrf_score if strategy_used in ("hybrid", "hybrid_graph") else hit.score)
                    + (
                        (
                            ACTIVE_DOCUMENT_HYBRID_BOOST
                            if strategy_used in ("hybrid", "hybrid_graph")
                            else ACTIVE_DOCUMENT_VECTOR_BOOST
                        )
                        if hit.document_pk == active_document_pk else 0.0
                    )
                ),
                str(hit.chunk_id),
            ),
        )
    # Inspect only eligible excerpts inside the bounded RRF candidate set.
    rules = requested_alert_rules(request.question)
    setting_change = requested_setting_change(request.question)
    if (
        strategy_used == "hybrid" and request.response_mode == "answer"
        and active_document_pk is None and request.effective_top_k >= 2
        and (setting_change or 2 <= len(rules) <= request.effective_top_k)
    ):
        try:
            rows = await session.execute(
                select(Chunk.id, func.left(Chunk.content, 500))
                .select_from(Chunk)
                .join(Document, Document.id == Chunk.document_pk)
                .join(Organization, Organization.id == Document.organization_id)
                .join(DerivedSet, DerivedSet.id == Chunk.derived_set_id)
                .join(DocumentVersion, DocumentVersion.id == DerivedSet.document_version_id)
                .where(
                    Document.document_type == ("deployment" if setting_change else "alert"),
                    tuple_(Chunk.id, Chunk.document_pk, DerivedSet.id, DocumentVersion.id).in_([
                        (h.chunk_id, h.document_pk, h.derived_set_id, h.document_version_id)
                        for h in hits
                    ]),
                    *_eligible_evidence_clauses(
                        organization_id=principal.organization_id,
                        principal_id=principal.id,
                        document_version_id=DocumentVersion.id,
                        now_expr=func.clock_timestamp(),
                    ),
                )
            )
        except SQLAlchemyError:
            await _record_authorization_unavailable(
                session, principal=principal, request_id=request_id,
            )
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "retrieval_unavailable"
            ) from None
        prioritize = prioritize_setting_change if setting_change else prioritize_rule_definitions
        hits = prioritize(
            hits, request.question, dict(rows.all()), top_k=request.effective_top_k,
        )
    else:
        hits = hits[: request.effective_top_k]
    evidence: list[dict[str, object]] = []
    evidence_bindings: list[_EvidenceBinding] = []
    audit_evidence: list[dict[str, object]] = []
    now_expr = func.clock_timestamp()
    for hit in hits:
        # Re-assert authorization, derived activation, temporal validity and
        # bind the citation to the exact version that was embedded. Ranking and
        # citation must describe the same record; a candidate that moved in
        # between is dropped, never cited.
        try:
            row = await session.execute(
                select(Chunk, Document, DocumentVersion, DerivedSet)
                .join(Document, Document.id == Chunk.document_pk)
                .join(Organization, Organization.id == Document.organization_id)
                .join(DerivedSet, DerivedSet.id == Chunk.derived_set_id)
                .join(DocumentVersion, DocumentVersion.id == hit.document_version_id)
                .where(
                    Chunk.id == hit.chunk_id,
                    Chunk.document_pk == hit.document_pk,
                    *_eligible_evidence_clauses(
                        organization_id=principal.organization_id,
                        principal_id=principal.id,
                        document_version_id=hit.document_version_id,
                        now_expr=now_expr,
                    ),
                )
            )
            found = row.one_or_none()
        except SQLAlchemyError:
            await _record_authorization_unavailable(
                session, principal=principal, request_id=request_id,
            )
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "retrieval_unavailable"
            ) from None
        if found is None:
            continue
        chunk, document, version, derived_set = found
        citation_id = f"cit_{len(evidence) + 1}"
        path_entries: list[dict[str, object]] = []
        rel_pks: set[UUID] = set()
        if document.id in graph_paths:
            path_valid = True
            for index, (source_pk, relation_type, target_pk) in enumerate(graph_paths[document.id], start=1):
                try:
                    id_by_pk = await _readable_relationship_document_ids(
                        session,
                        organization_id=principal.organization_id,
                        principal_id=principal.id,
                        document_pks={source_pk, target_pk},
                        now_expr=now_expr,
                    )
                except SQLAlchemyError:
                    await _record_authorization_unavailable(
                        session,
                        principal=principal,
                        request_id=request_id,
                    )
                    raise HTTPException(
                        status.HTTP_503_SERVICE_UNAVAILABLE, "retrieval_unavailable"
                    ) from None
                if source_pk not in id_by_pk or target_pk not in id_by_pk:
                    path_valid = False
                    break
                rel_pks.add(source_pk)
                rel_pks.add(target_pk)
                path_entries.append({
                    "from_document_id": id_by_pk[source_pk],
                    "relationship_type": relation_type,
                    "to_document_id": id_by_pk[target_pk],
                    "depth": index,
                })
            if not path_valid:
                continue
        evidence.append({
            "citation_id": citation_id,
            "document_id": document.document_id,
            "document_version": version.version_number,
            "chunk_id": str(chunk.id),
            "document_type": document.document_type,
            "title": version.title,
            "source_uri": version.source_uri,
            "excerpt": chunk.content[:500],
            "scores": {
                "vector": (hit.vector_score if strategy_used in ("hybrid", "hybrid_graph") else hit.score),
                "full_text": (
                    hit.full_text_score if strategy_used in ("hybrid", "hybrid_graph") else None
                ),
                "rrf": hit.rrf_score if strategy_used in ("hybrid", "hybrid_graph") else None,
            },
            "relationship_path": path_entries,
        })
        evidence_bindings.append(_EvidenceBinding(
            citation_id=citation_id,
            chunk_id=chunk.id,
            document_pk=document.id,
            document_id=document.document_id,
            document_version_id=version.id,
            derived_set_id=derived_set.id,
            relationship_document_pks=tuple(sorted(rel_pks, key=str)),
        ))
        # Audit only identifiers and scores of evidence that is already in the
        # response; never the excerpt or question text.
        audit_evidence.append({
            "chunk_id": str(chunk.id),
            "document_version_id": str(version.id),
            "vector_score": round(float(
                hit.vector_score if strategy_used in ("hybrid", "hybrid_graph") else hit.score
            ), 6) if (hit.vector_score if strategy_used in ("hybrid", "hybrid_graph") else hit.score) is not None else None,
            "full_text_score": round(float(hit.full_text_score), 6)
            if strategy_used in ("hybrid", "hybrid_graph") and hit.full_text_score is not None else None,
            "rrf_score": round(float(hit.rrf_score), 6)
            if strategy_used in ("hybrid", "hybrid_graph") else None,
        })
    retrieval_ms = _elapsed_ms(started)
    # Re-verify capability after ranking, graph expansion and evidence construction
    # so a revocation during those stages never passes evidence to the planner
    # or returns an ``evidence_only`` response.
    await _require_query_capability(
        session, principal=principal, request_id=request_id,
    )
    if not evidence:
        return await _abstain(
            session, principal=principal, request_id=request_id,
            request=request, configuration=configuration, started=started,
            strategy_used=strategy_used, retrieval_ms=retrieval_ms,
        )
    verifier_ms: int | None = None
    generation_ms: int | None = None
    generated = None
    if request.response_mode == "answer":
        appeal_abstain_reason: str | None = None

        async def _revalidate_before_appeal() -> bool:
            nonlocal appeal_abstain_reason
            await _restore_and_verify_capability(
                session, principal=principal, request_id=request_id,
            )
            valid_before_appeal = await _revalidate_or_503(
                session,
                principal=principal,
                request_id=request_id,
                bindings=evidence_bindings,
            )
            if len(valid_before_appeal) != len(evidence_bindings):
                appeal_abstain_reason = (
                    "no_eligible_evidence" if not valid_before_appeal else "insufficient_evidence"
                )
                return False
            await session.commit()
            return True

        async def _record_answer_failure(
            reason_code: str, *,
            verifier: int | None,
            generation: int | None,
            error_detail: str | None = None,
        ) -> None:
            details: dict[str, object] = {
                "strategy": strategy_used,
                "response_mode": request.response_mode,
                "top_k": request.effective_top_k,
                "retrieval_config_id": configuration.configuration_key,
                "embedding_model": configuration.embedding_model,
                "evidence_count": len(audit_evidence),
                "latency_ms": _latency_payload(
                    started,
                    retrieval=retrieval_ms,
                    verifier=verifier,
                    generation=generation,
                ),
            }
            if error_detail is not None:
                # Validation codes only; never model text or evidence content.
                details["error_detail"] = error_detail
            await _restore_and_verify_capability(
                session,
                principal=principal,
                request_id=request_id,
            )
            await _record_query_audit(
                session,
                principal=principal,
                request_id=request_id,
                event_type="query.failed",
                outcome="failed",
                reason_code=reason_code,
                details=details,
            )

        # Release Transaction B before calling the planner.
        await session.commit()
        verifier_started = perf_counter()
        try:
            plan = await plan_answer_sufficiency(
                request.question,
                evidence,
                revalidate_before_appeal=_revalidate_before_appeal,
            )
        except SufficiencyUnavailable:
            verifier_ms = _elapsed_ms(verifier_started)
            await _record_answer_failure(
                "generation_unavailable", verifier=verifier_ms, generation=None,
            )
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "generation_unavailable"
            ) from None
        except AnswerPlanInvalid as error:
            verifier_ms = _elapsed_ms(verifier_started)
            await _record_answer_failure(
                "generation_invalid", verifier=verifier_ms, generation=None,
                error_detail=error.code,
            )
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY, "generation_invalid"
            ) from None
        verifier_ms = _elapsed_ms(verifier_started)

        # Transaction C: restore RLS, re-verify capability before acting on the
        # planner output, and revalidate selected evidence before generation.
        await _restore_and_verify_capability(
            session, principal=principal, request_id=request_id,
        )
        if isinstance(plan, PlanAbstention):
            reason = appeal_abstain_reason or "insufficient_evidence"
            resolved_plan_reason: PlanAbstention | None = (
                None if appeal_abstain_reason else plan
            )
            if appeal_abstain_reason is None:
                valid_all = await _revalidate_or_503(
                    session,
                    principal=principal,
                    request_id=request_id,
                    bindings=evidence_bindings,
                )
                if not valid_all:
                    reason = "no_eligible_evidence"
                    resolved_plan_reason = None
            return await _abstain(
                session, principal=principal, request_id=request_id,
                request=request, configuration=configuration, started=started,
                strategy_used=strategy_used, reason=reason,
                plan_reason=resolved_plan_reason,
                retrieval_ms=retrieval_ms, verifier_ms=verifier_ms,
            )

        selected_evidence = [
            item for item in evidence
            if item["citation_id"] in plan.citation_ids
        ]
        selected_citation_ids = set(plan.citation_ids)
        valid_all = await _revalidate_or_503(
            session,
            principal=principal,
            request_id=request_id,
            bindings=evidence_bindings,
        )
        if not selected_citation_ids.issubset(valid_all):
            reason = "insufficient_evidence" if valid_all else "no_eligible_evidence"
            return await _abstain(
                session, principal=principal, request_id=request_id,
                request=request, configuration=configuration, started=started,
                strategy_used=strategy_used, reason=reason,
                retrieval_ms=retrieval_ms, verifier_ms=verifier_ms,
                generation_ms=generation_ms,
            )

        # Release Transaction C before calling the generator.
        await session.commit()
        generation_started = perf_counter()
        try:
            generated = await generate_answer(
                request.question, selected_evidence,
                plan_parts=plan.parts,
            )
            if missing_answer_parts(generated.answer, plan):
                raise GenerationInvalid("answer_part_missing")
        except GenerationUnavailable:
            generation_ms = _elapsed_ms(generation_started)
            await _record_answer_failure(
                "generation_unavailable",
                verifier=verifier_ms,
                generation=generation_ms,
            )
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "generation_unavailable"
            ) from None
        except GenerationInvalid as error:
            generation_ms = _elapsed_ms(generation_started)
            await _record_answer_failure(
                "generation_invalid",
                verifier=verifier_ms,
                generation=generation_ms,
                error_detail=str(error),
            )
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY, "generation_invalid"
            ) from None
        generation_ms = _elapsed_ms(generation_started)

        # Transaction D: restore RLS, re-verify capability, and perform final
        # evidence lifecycle revalidation before returning any generated answer.
        await _restore_and_verify_capability(
            session, principal=principal, request_id=request_id,
        )
        valid_all = await _revalidate_or_503(
            session,
            principal=principal,
            request_id=request_id,
            bindings=evidence_bindings,
        )
        if not selected_citation_ids.issubset(valid_all):
            reason = "insufficient_evidence" if valid_all else "no_eligible_evidence"
            return await _abstain(
                session, principal=principal, request_id=request_id,
                request=request, configuration=configuration, started=started,
                strategy_used=strategy_used, reason=reason,
                retrieval_ms=retrieval_ms, verifier_ms=verifier_ms,
                generation_ms=generation_ms,
            )
        if len(valid_all) != len(evidence_bindings):
            kept_indices = [
                idx for idx, binding in enumerate(evidence_bindings)
                if binding.citation_id in valid_all
            ]
            evidence = [evidence[idx] for idx in kept_indices]
            audit_evidence = [audit_evidence[idx] for idx in kept_indices]

    latency = _latency_payload(
        started,
        retrieval=retrieval_ms,
        verifier=verifier_ms,
        generation=generation_ms,
    )
    audit_details: dict[str, object] = {
        "strategy": strategy_used,
        "response_mode": request.response_mode,
        "top_k": request.effective_top_k,
        "retrieval_config_id": configuration.configuration_key,
        "embedding_model": configuration.embedding_model,
        "evidence_count": len(audit_evidence),
        "evidence": audit_evidence,
        "latency_ms": latency,
    }
    if generated is not None:
        audit_details["generator_model"] = generated.model
        audit_details["answer_citation_ids"] = list(generated.citations)
    await _record_query_audit(
        session,
        principal=principal,
        request_id=request_id,
        event_type="query.executed",
        outcome="succeeded",
        details=audit_details,
    )
    return {
        "request_id": request_id,
        "query_id": str(uuid4()),
        "status": "answered" if generated is not None else "evidence_returned",
        "strategy_used": strategy_used,
        "response_mode": request.response_mode,
        "answer": generated.answer if generated is not None else None,
        "citations": list(generated.citations) if generated is not None else [],
        "abstained": False,
        "abstention_reason": None,
        "evidence": evidence,
        "configuration": _configuration_payload(
            configuration,
            generator_model=generated.model if generated is not None else None,
        ),
        "latency_ms": latency,
    }


async def _abstain(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    request_id: str,
    request: RetrievalRequest,
    configuration: DerivedConfiguration,
    started: float,
    strategy_used: str,
    reason: str = "no_eligible_evidence",
    plan_reason: PlanAbstention | None = None,
    retrieval_ms: int | None = None,
    verifier_ms: int | None = None,
    generation_ms: int | None = None,
) -> dict[str, object]:
    """Return a controlled refusal and audit it as a handled outcome.

    Capability takes precedence over abstention: re-verify ``query:execute``
    here so every early-return path emits ``403 query_forbidden`` with a single
    ``query.denied`` event when capability was lost mid-request.

    Abstention is not a server error: ``outcome`` stays ``succeeded`` and the
    reason is recorded. No document, chunk, score or candidate count is stored,
    so the event cannot become a side channel for restricted material.
    """
    await _require_query_capability(
        session, principal=principal, request_id=request_id,
    )
    latency = _latency_payload(
        started, retrieval=retrieval_ms, verifier=verifier_ms, generation=generation_ms,
    )
    await _record_query_audit(
        session,
        principal=principal,
        request_id=request_id,
        event_type="query.abstained",
        outcome="succeeded",
        reason_code=reason,
        details={
            "strategy": strategy_used,
            "response_mode": request.response_mode,
            "top_k": request.effective_top_k,
            "retrieval_config_id": configuration.configuration_key,
            "embedding_model": configuration.embedding_model,
            "abstention_reason": reason,
            **({"plan_reason": plan_reason.value} if plan_reason is not None else {}),
            "evidence_count": 0,
            "latency_ms": latency,
        },
    )
    return {
        "request_id": request_id,
        "query_id": str(uuid4()),
        "status": "abstained",
        "strategy_used": strategy_used,
        "response_mode": request.response_mode,
        "answer": None,
        "citations": [],
        "abstained": True,
        "abstention_reason": reason,
        "evidence": [],
        "configuration": _configuration_payload(configuration),
        "latency_ms": latency,
    }
