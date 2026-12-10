"""ACL-bounded PostgreSQL full-text candidate retrieval."""

from dataclasses import dataclass
import math
import re
from uuid import UUID

from sqlalchemy import case, cast, func, literal, select
from sqlalchemy.dialects.postgresql import REGCONFIG
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.storage import (
    Chunk,
    ChunkFullTextIndex,
    DerivedSet,
    Document,
    DocumentVersion,
    Organization,
)


_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9]+(?:[.:_-][A-Za-z0-9]+)*")
IDENTIFIER_IDF_MULTIPLIER = 2.0
MIN_IDF_COVERAGE_RATIO = 0.25
TS_RANK_TIEBREAK_WEIGHT = 0.05


def extract_full_text_tokens(question: str) -> list[str]:
    """Extract unique normalized alphanumeric/identifier tokens from a question."""
    tokens: list[str] = []
    seen: set[str] = set()
    for token in _TOKEN_PATTERN.findall(question):
        low = token.lower()
        if len(token) < 2 or low == "or" or low in seen:
            continue
        seen.add(low)
        tokens.append(token)
    return tokens


def is_identifier_token(token: str) -> bool:
    """Return True for technical identifier/code/version tokens."""
    return (
        any(ch in token for ch in ("_", ".", "-", ":"))
        or any(ch.isdigit() for ch in token)
        or sum(1 for ch in token if ch.isupper()) >= 2
    )


def build_full_text_query(question: str) -> str:
    """Extract normalized alphanumeric/identifier tokens joined with OR."""
    return " OR ".join(extract_full_text_tokens(question))


@dataclass(frozen=True)
class FullTextSearchHit:
    chunk_id: UUID
    document_pk: UUID
    document_version_id: UUID
    derived_set_id: UUID
    score: float


@dataclass(frozen=True)
class AuthorizedTokenProfile:
    """ACL-bounded IDF token profile extracted from authorized documents."""

    active_tokens: tuple[str, ...]
    token_weights: tuple[float, ...]
    total_weight: float


def _authorized_full_text_filters(
    *,
    organization_id: UUID,
    allowed_document_pks: set[UUID],
    full_text_configuration: str,
) -> tuple:
    return (
        ChunkFullTextIndex.organization_id == organization_id,
        ChunkFullTextIndex.full_text_configuration == full_text_configuration,
        Chunk.organization_id == organization_id,
        Chunk.document_pk.in_(allowed_document_pks),
        DerivedSet.organization_id == organization_id,
        DerivedSet.is_active.is_(True),
        Document.organization_id == organization_id,
        Document.record_state == "active",
        Document.current_version_id == DerivedSet.document_version_id,
        DocumentVersion.organization_id == organization_id,
        DocumentVersion.document_pk == Document.id,
        DocumentVersion.document_status == "active",
        DocumentVersion.review_state == "approved",
        (DocumentVersion.effective_from.is_(None)
         | (DocumentVersion.effective_from <= func.now())),
        (DocumentVersion.effective_until.is_(None)
         | (DocumentVersion.effective_until > func.now())),
        Organization.status == "active",
    )


def _join_authorized_full_text(stmt):
    return (
        stmt.join(
            Chunk,
            (Chunk.id == ChunkFullTextIndex.chunk_id)
            & (Chunk.derived_set_id == ChunkFullTextIndex.derived_set_id),
        )
        .join(DerivedSet, DerivedSet.id == ChunkFullTextIndex.derived_set_id)
        .join(Document, Document.id == Chunk.document_pk)
        .join(DocumentVersion, DocumentVersion.id == DerivedSet.document_version_id)
        .join(Organization, Organization.id == Document.organization_id)
    )


async def build_authorized_token_profile(
    session: AsyncSession,
    *,
    organization_id: UUID,
    allowed_document_pks: set[UUID],
    question: str,
    full_text_configuration: str,
) -> AuthorizedTokenProfile | None:
    """Compute non-stop tokens and smoothed IDF weights strictly inside ACL."""
    if not allowed_document_pks:
        return None
    if not question.strip():
        raise ValueError("question must be non-empty")
    if full_text_configuration != "english":
        raise ValueError("unsupported full-text configuration")

    tokens = extract_full_text_tokens(question)
    if not tokens:
        return None

    configuration = cast(literal(full_text_configuration), REGCONFIG)
    non_stop_flags = (
        await session.execute(
            select(
                *[
                    func.numnode(func.websearch_to_tsquery(configuration, token)) > 0
                    for token in tokens
                ]
            )
        )
    ).one()
    active_tokens = tuple(
        token for token, keep in zip(tokens, non_stop_flags) if keep
    )
    if not active_tokens:
        return None

    filters = _authorized_full_text_filters(
        organization_id=organization_id,
        allowed_document_pks=allowed_document_pks,
        full_text_configuration=full_text_configuration,
    )
    token_match_exprs = [
        ChunkFullTextIndex.search_vector.op("@@")(
            func.websearch_to_tsquery(configuration, token)
        )
        for token in active_tokens
    ]
    counts = (
        await session.execute(
            _join_authorized_full_text(
                select(
                    func.count(func.distinct(Document.id)),
                    *[
                        func.count(func.distinct(Document.id)).filter(match)
                        for match in token_match_exprs
                    ],
                ).select_from(ChunkFullTextIndex)
            ).where(*filters)
        )
    ).one()
    authorized_document_count = counts[0]
    if not authorized_document_count:
        return None

    doc_freqs = counts[1:]
    token_weights = tuple(
        (
            (1.0 + math.log((authorized_document_count + 1.0) / (df + 1.0)))
            * (IDENTIFIER_IDF_MULTIPLIER if is_identifier_token(token) else 1.0)
        )
        if df > 0
        else 0.0
        for token, df in zip(active_tokens, doc_freqs)
    )
    total_weight = sum(token_weights)
    if total_weight <= 0:
        return None
    return AuthorizedTokenProfile(
        active_tokens=active_tokens,
        token_weights=token_weights,
        total_weight=total_weight,
    )


def build_weighted_match_expression(
    *,
    tsvector_expr,
    profile: AuthorizedTokenProfile,
    full_text_configuration: str,
):
    """Sum ACL-bounded token IDF weights matching a tsvector SQL expression."""
    configuration = cast(literal(full_text_configuration), REGCONFIG)
    return sum(
        (
            case(
                (
                    tsvector_expr.op("@@")(
                        func.websearch_to_tsquery(configuration, token)
                    ),
                    weight,
                ),
                else_=0.0,
            )
            for token, weight in zip(profile.active_tokens, profile.token_weights)
            if weight > 0
        ),
        literal(0.0),
    )


async def full_text_top_k(
    session: AsyncSession,
    *,
    organization_id: UUID,
    allowed_document_pks: set[UUID],
    question: str,
    full_text_configuration: str,
    top_k: int,
) -> list[FullTextSearchHit]:
    """Rank only chunks the caller was already authorized to read.

    All counts, document frequencies, IDF weights, coverage filtering, and
    limits operate strictly inside the authorized allowlist so denied rows
    cannot influence any rank, score, DF, or candidate budget.
    """
    if top_k < 1:
        raise ValueError("top_k must be positive")
    profile = await build_authorized_token_profile(
        session,
        organization_id=organization_id,
        allowed_document_pks=allowed_document_pks,
        question=question,
        full_text_configuration=full_text_configuration,
    )
    if profile is None:
        return []

    configuration = cast(literal(full_text_configuration), REGCONFIG)
    filters = _authorized_full_text_filters(
        organization_id=organization_id,
        allowed_document_pks=allowed_document_pks,
        full_text_configuration=full_text_configuration,
    )
    or_query = func.websearch_to_tsquery(
        configuration, " OR ".join(profile.active_tokens)
    )
    matched_weight = build_weighted_match_expression(
        tsvector_expr=ChunkFullTextIndex.search_vector,
        profile=profile,
        full_text_configuration=full_text_configuration,
    )
    score = (
        matched_weight
        + TS_RANK_TIEBREAK_WEIGHT
        * func.ts_rank_cd(ChunkFullTextIndex.search_vector, or_query, 32)
    ).label("full_text_score")
    rows = (
        await session.execute(
            _join_authorized_full_text(
                select(
                    Chunk.id,
                    Chunk.document_pk,
                    Chunk.derived_set_id,
                    DerivedSet.document_version_id,
                    score,
                ).select_from(ChunkFullTextIndex)
            )
            .where(
                *filters,
                ChunkFullTextIndex.search_vector.op("@@")(or_query),
                matched_weight >= MIN_IDF_COVERAGE_RATIO * profile.total_weight,
            )
            .order_by(score.desc(), Chunk.id.asc())
            .limit(top_k)
        )
    ).all()
    return [
        FullTextSearchHit(
            chunk_id=row[0],
            document_pk=row[1],
            derived_set_id=row[2],
            document_version_id=row[3],
            score=float(row[4]),
        )
        for row in rows
    ]
