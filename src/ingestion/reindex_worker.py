"""Lease-fenced worker for deterministic chunk reindex work.

Tx1 claims and commits an attempt before any build.  Tx2 can finalize only
while that persisted attempt is still the item's active, unexpired token.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from src.ingestion.derived_activation import activate_derived_set
from src.ingestion.derived_build import build_chunk_derived_set
from src.ingestion.embedding_build import persist_chunk_embeddings
from src.ingestion.eligibility import is_pre_acl_retrieval_eligible
from src.ingestion.full_text_build import (
    ALLOWED_FULL_TEXT_CONFIGURATIONS,
    persist_chunk_full_text_indexes,
)
from src.ingestion.relationship_build import persist_document_relationships
from src.ingestion.canonicalization import normalize_markdown_body
from src.ingestion.ollama_embeddings import OllamaEmbeddingClient, OllamaEmbeddingError
from src.models.storage import (
    AuditEvent, Chunk, ChunkEmbedding, ChunkFullTextIndex, DerivedConfiguration,
    DerivedSet, Document, DocumentVersion,
    DocumentRelationship, Organization, ReindexJob, ReindexJobItem, ReindexJobItemAttempt,
)


MAX_ATTEMPTS = 3
LEASE_SECONDS = 60
RETRY_DELAY_SECONDS = 30


class RetryableReindexError(Exception):
    """Signals a transient build failure that should be retried later."""


class _FencedAttempt(Exception):
    """The worker no longer owns this attempt or its strict lease expired."""


def _classify_reindex_error(error: Exception) -> tuple[bool, str]:
    """Return the persisted retry policy without exposing exception details."""
    if isinstance(error, OllamaEmbeddingError):
        return error.retryable, error.code
    if isinstance(error, RetryableReindexError):
        return True, "transient_chunk_build_failure"
    if isinstance(error, OperationalError):
        return True, "transient_database_error"
    return False, "chunk_build_failed"


@dataclass(frozen=True)
class ClaimedChunkReindexItem:
    """The persisted hand-off from Tx1 to Tx2/Tx3."""

    item_id: UUID
    job_id: UUID
    organization_id: UUID
    document_pk: UUID
    source_document_version_id: UUID
    configuration_id: UUID
    attempt_id: UUID
    attempt_number: int
    lease_expires_at: datetime


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _derive_job_status(session: AsyncSession, job: ReindexJob, now: datetime) -> None:
    # Production sessions disable autoflush; counts must see the terminal item.
    await session.flush()
    remaining = await session.scalar(
        select(func.count()).select_from(ReindexJobItem).where(
            ReindexJobItem.organization_id == job.organization_id,
            ReindexJobItem.reindex_job_id == job.id,
            ReindexJobItem.processing_status.in_(["queued", "running"]),
        )
    )
    if remaining:
        job.status = "running"
        return
    failed = await session.scalar(
        select(func.count()).select_from(ReindexJobItem).where(
            ReindexJobItem.organization_id == job.organization_id,
            ReindexJobItem.reindex_job_id == job.id,
            ReindexJobItem.processing_status == "failed",
        )
    )
    succeeded = await session.scalar(
        select(func.count()).select_from(ReindexJobItem).where(
            ReindexJobItem.organization_id == job.organization_id,
            ReindexJobItem.reindex_job_id == job.id,
            ReindexJobItem.processing_status == "succeeded",
        )
    )
    job.status = "failed" if failed and not succeeded else (
        "completed_with_errors" if failed else "completed"
    )
    job.completed_at = now


async def claim_next_chunk_reindex_item(
    session: AsyncSession, *, now: datetime | None = None, target: str = "chunks",
    job_id: UUID | None = None,
) -> ClaimedChunkReindexItem | None:
    """Tx1: claim one due chunk item and commit its 60-second lease."""
    claimed_at = now or _now()
    try:
        attempt_count_query = (
            select(func.count())
            .select_from(ReindexJobItemAttempt)
            .where(
                ReindexJobItemAttempt.organization_id == ReindexJobItem.organization_id,
                ReindexJobItemAttempt.reindex_job_item_id == ReindexJobItem.id,
            )
            .correlate(ReindexJobItem)
            .scalar_subquery()
        )
        item = await session.scalar(
            select(ReindexJobItem)
            .join(ReindexJob, ReindexJob.id == ReindexJobItem.reindex_job_id)
            .where(
                ReindexJobItem.processing_status == "queued",
                (ReindexJobItem.next_retry_at.is_(None))
                | (ReindexJobItem.next_retry_at <= claimed_at),
                ReindexJob.status.in_(["queued", "running"]),
                ReindexJob.targets == [target],
                *( [ReindexJob.id == job_id] if job_id is not None else [] ),
                attempt_count_query < MAX_ATTEMPTS,
            )
            .order_by(ReindexJob.submitted_at, ReindexJobItem.created_at)
            .with_for_update(of=ReindexJobItem, skip_locked=True)
            .limit(1)
        )
        if item is None:
            await session.rollback()
            return None
        job = await session.scalar(
            select(ReindexJob).where(
                ReindexJob.organization_id == item.organization_id,
                ReindexJob.id == item.reindex_job_id,
            ).with_for_update()
        )
        if job is None:
            await session.rollback()
            return None
        attempt_count = await session.scalar(
            select(func.count()).select_from(ReindexJobItemAttempt).where(
                ReindexJobItemAttempt.organization_id == item.organization_id,
                ReindexJobItemAttempt.reindex_job_item_id == item.id,
            )
        )
        if attempt_count >= MAX_ATTEMPTS:
            await session.rollback()
            return None

        attempt = ReindexJobItemAttempt(
            organization_id=item.organization_id,
            reindex_job_item_id=item.id,
            attempt_number=attempt_count + 1,
            status="running",
            retryable=False,
            started_at=claimed_at,
            lease_expires_at=claimed_at + timedelta(seconds=LEASE_SECONDS),
        )
        session.add(attempt)
        await session.flush()  # Must exist before the composite active-attempt FK.
        item.processing_status = "running"
        item.active_attempt_id = attempt.id
        item.next_retry_at = None
        item.updated_at = claimed_at
        job.status = "running"
        job.started_at = job.started_at or claimed_at
        await session.flush()
        claim = ClaimedChunkReindexItem(
            item_id=item.id, job_id=job.id, organization_id=item.organization_id,
            document_pk=item.document_pk,
            source_document_version_id=item.source_document_version_id,
            configuration_id=job.configuration_id, attempt_id=attempt.id,
            attempt_number=attempt.attempt_number,
            lease_expires_at=attempt.lease_expires_at,
        )
        await session.commit()
        return claim
    except Exception:
        await session.rollback()
        raise


async def claim_next_embedding_reindex_item(
    session: AsyncSession, *, now: datetime | None = None,
) -> ClaimedChunkReindexItem | None:
    return await claim_next_chunk_reindex_item(session, now=now, target="embeddings")


async def claim_next_full_text_reindex_item(
    session: AsyncSession, *, now: datetime | None = None, job_id: UUID | None = None,
) -> ClaimedChunkReindexItem | None:
    return await claim_next_chunk_reindex_item(
        session, now=now, target="full_text", job_id=job_id,
    )


async def claim_next_relationship_reindex_item(
    session: AsyncSession, *, now: datetime | None = None,
) -> ClaimedChunkReindexItem | None:
    return await claim_next_chunk_reindex_item(session, now=now, target="relationships")


async def _lock_claim(
    session: AsyncSession, claim: ClaimedChunkReindexItem, now: datetime,
) -> tuple[ReindexJobItem, ReindexJob, ReindexJobItemAttempt]:
    """Lock item -> job -> attempt and validate the fencing token."""
    item = await session.scalar(
        select(ReindexJobItem).where(
            ReindexJobItem.organization_id == claim.organization_id,
            ReindexJobItem.id == claim.item_id,
        ).with_for_update().execution_options(populate_existing=True)
    )
    job = await session.scalar(
        select(ReindexJob).where(
            ReindexJob.organization_id == claim.organization_id,
            ReindexJob.id == claim.job_id,
        ).with_for_update().execution_options(populate_existing=True)
    )
    attempt = await session.scalar(
        select(ReindexJobItemAttempt).where(
            ReindexJobItemAttempt.organization_id == claim.organization_id,
            ReindexJobItemAttempt.reindex_job_item_id == claim.item_id,
            ReindexJobItemAttempt.id == claim.attempt_id,
        ).with_for_update().execution_options(populate_existing=True)
    )
    if (
        item is None or job is None or attempt is None
        or item.processing_status != "running"
        or item.active_attempt_id != claim.attempt_id
        or attempt.status != "running"
        or attempt.lease_expires_at <= now
    ):
        raise _FencedAttempt()
    return item, job, attempt


async def _audit(
    session: AsyncSession, *, item: ReindexJobItem, job: ReindexJob,
    event_type: str, code: str, occurred_at: datetime,
) -> None:
    session.add(AuditEvent(
        organization_id=item.organization_id, event_type=event_type,
        outcome="failed" if event_type == "reindex.item.failed" else "succeeded",
        actor_kind="system", request_id=job.request_id,
        document_pk=item.document_pk,
        document_version_id=item.source_document_version_id,
        reindex_job_id=job.id,
        details={"item_id": str(item.id), "code": code},
        occurred_at=occurred_at,
    ))


async def _succeed(
    session: AsyncSession, *, item: ReindexJobItem, job: ReindexJob,
    attempt: ReindexJobItemAttempt, outcome: str, code: str | None,
    derived_set: DerivedSet | None, now: datetime,
) -> None:
    attempt.status, attempt.retryable, attempt.completed_at = "succeeded", False, now
    item.processing_status, item.active_attempt_id = "succeeded", None
    item.outcome = outcome
    item.skip_code = code if outcome == "skipped" else None
    item.output_derived_set_id = derived_set.id if outcome == "rebuilt" else None
    item.completed_at, item.updated_at = now, now
    await _audit(
        session, item=item, job=job,
        event_type="reindex.item.activated" if outcome == "rebuilt" else "reindex.item.skipped",
        code=code or "rebuilt", occurred_at=now,
    )
    await _derive_job_status(session, job, now)


async def _fail(
    session: AsyncSession, *, item: ReindexJobItem, job: ReindexJob,
    attempt: ReindexJobItemAttempt, code: str, now: datetime,
) -> None:
    attempt.status, attempt.retryable = "failed", False
    attempt.error_code, attempt.completed_at = code, now
    item.processing_status, item.active_attempt_id = "failed", None
    item.outcome, item.error_code = "failed", code
    item.completed_at, item.updated_at = now, now
    await _audit(session, item=item, job=job, event_type="reindex.item.failed", code=code, occurred_at=now)
    await _derive_job_status(session, job, now)


async def _finalize_build(
    session: AsyncSession, claim: ClaimedChunkReindexItem, *, now: datetime,
) -> UUID:
    """Tx2: build inactive data, then fence/recheck immediately before activation."""
    item, job, attempt = await _lock_claim(session, claim, now)
    organization = await session.scalar(select(Organization).where(Organization.id == claim.organization_id))
    document = await session.scalar(
        select(Document).where(
            Document.organization_id == claim.organization_id,
            Document.id == claim.document_pk,
        ).with_for_update().execution_options(populate_existing=True)
    )
    version = await session.scalar(select(DocumentVersion).where(
        DocumentVersion.organization_id == claim.organization_id,
        DocumentVersion.document_pk == claim.document_pk,
        DocumentVersion.id == claim.source_document_version_id,
    ))
    configuration = await session.scalar(select(DerivedConfiguration).where(
        DerivedConfiguration.organization_id == claim.organization_id,
        DerivedConfiguration.id == claim.configuration_id,
    ))
    if document is None or document.current_version_id != claim.source_document_version_id:
        await _succeed(session, item=item, job=job, attempt=attempt, outcome="skipped", code="source_version_changed", derived_set=None, now=now)
        return item.id
    if not is_pre_acl_retrieval_eligible(organization, document, version, now):
        await _succeed(session, item=item, job=job, attempt=attempt, outcome="skipped", code="document_not_eligible", derived_set=None, now=now)
        return item.id
    if configuration is None or configuration.status != "active":
        await _succeed(session, item=item, job=job, attempt=attempt, outcome="skipped", code="configuration_not_applicable", derived_set=None, now=now)
        return item.id
    active_set = await session.scalar(select(DerivedSet).where(
        DerivedSet.organization_id == claim.organization_id,
        DerivedSet.document_version_id == claim.source_document_version_id,
        DerivedSet.configuration_id == claim.configuration_id,
        DerivedSet.status == "ready", DerivedSet.is_active.is_(True),
    ).with_for_update())
    if active_set is not None:
        await _succeed(session, item=item, job=job, attempt=attempt, outcome="skipped", code="already_current", derived_set=None, now=now)
        return item.id

    # Keep incomplete output behind a savepoint until the mandatory final
    # eligibility check has passed.  A late skip must leave no inactive set or
    # chunks behind.
    build_savepoint = await session.begin_nested()
    derived_set = await build_chunk_derived_set(
        session, organization_id=claim.organization_id, document_pk=claim.document_pk,
        document_version_id=claim.source_document_version_id,
        configuration_id=claim.configuration_id,
    )
    final_now = _now()
    item, job, attempt = await _lock_claim(session, claim, final_now)
    document = await session.scalar(select(Document).where(
        Document.organization_id == claim.organization_id, Document.id == claim.document_pk,
    ).with_for_update().execution_options(populate_existing=True))
    version = await session.scalar(select(DocumentVersion).where(
        DocumentVersion.organization_id == claim.organization_id,
        DocumentVersion.document_pk == claim.document_pk,
        DocumentVersion.id == claim.source_document_version_id,
    ))
    organization = await session.scalar(select(Organization).where(Organization.id == claim.organization_id))
    if document is None or document.current_version_id != claim.source_document_version_id:
        await build_savepoint.rollback()
        await _succeed(session, item=item, job=job, attempt=attempt, outcome="skipped", code="source_version_changed", derived_set=None, now=final_now)
        return item.id
    if not is_pre_acl_retrieval_eligible(organization, document, version, final_now):
        await build_savepoint.rollback()
        await _succeed(session, item=item, job=job, attempt=attempt, outcome="skipped", code="document_not_eligible", derived_set=None, now=final_now)
        return item.id
    await build_savepoint.commit()
    follow_up_targets: list[str] = []
    if configuration.embedding_model is not None:
        follow_up_targets.append("embeddings")
    if configuration.full_text_configuration is not None:
        follow_up_targets.append("full_text")
    if configuration.relationship_extractor_version is not None:
        follow_up_targets.append("relationships")
    if follow_up_targets:
        for target_name in follow_up_targets:
            follow_up = ReindexJob(
                organization_id=claim.organization_id,
                request_id=f"{job.request_id}:{target_name}:{derived_set.id}",
                idempotency_key_hash=sha256(
                    f"{job.id}:{target_name}:{derived_set.id}".encode()
                ).hexdigest(),
                request_payload_hash=sha256(
                    f"{claim.document_pk}:{claim.source_document_version_id}:{target_name}".encode()
                ).hexdigest(),
                submitted_by_principal_id=job.submitted_by_principal_id,
                scope_type="documents",
                targets=[target_name],
                reason=f"chunks_ready_for_{target_name}",
                configuration_id=claim.configuration_id,
                requested_document_count=1,
                status="queued",
            )
            session.add(follow_up)
            await session.flush()
            session.add(ReindexJobItem(
                organization_id=claim.organization_id,
                reindex_job_id=follow_up.id,
                document_pk=claim.document_pk,
                source_document_version_id=claim.source_document_version_id,
                processing_status="queued",
            ))
        await _succeed(
            session, item=item, job=job, attempt=attempt,
            outcome="rebuilt", code=None, derived_set=derived_set,
            now=final_now,
        )
        return item.id
    await activate_derived_set(session, organization_id=claim.organization_id, derived_set_id=derived_set.id)
    await _succeed(session, item=item, job=job, attempt=attempt, outcome="rebuilt", code=None, derived_set=derived_set, now=final_now)
    return item.id


async def _record_failure(
    session: AsyncSession, claim: ClaimedChunkReindexItem, *, retryable: bool,
    code: str, now: datetime,
) -> UUID | None:
    try:
        item, job, attempt = await _lock_claim(session, claim, now)
    except _FencedAttempt:
        return None
    if retryable and attempt.attempt_number < MAX_ATTEMPTS:
        attempt.status, attempt.retryable = "failed", True
        attempt.error_code, attempt.completed_at = code, now
        item.processing_status, item.active_attempt_id = "queued", None
        item.next_retry_at = now + timedelta(seconds=RETRY_DELAY_SECONDS)
        item.updated_at, job.status = now, "running"
        return item.id
    await _fail(session, item=item, job=job, attempt=attempt, code=code, now=now)
    return item.id


async def process_next_chunk_reindex_item(session: AsyncSession) -> UUID | None:
    """Run Tx1 then either Tx2 success/skip or Tx3 delayed/terminal failure."""
    claim = await claim_next_chunk_reindex_item(session)
    if claim is None:
        return None
    try:
        item_id = await _finalize_build(session, claim, now=_now())
        await session.commit()
        return item_id
    except _FencedAttempt:
        await session.rollback()
        return claim.item_id
    except Exception as error:
        await session.rollback()
        try:
            retryable, code = _classify_reindex_error(error)
            item_id = await _record_failure(
                session, claim, retryable=retryable, code=code, now=_now(),
            )
            await session.commit()
            return item_id
        except Exception:
            await session.rollback()
            raise


async def _load_embedding_work(
    session: AsyncSession, claim: ClaimedChunkReindexItem,
) -> tuple[UUID, list[UUID], list[str]]:
    derived_set = await session.scalar(
        select(DerivedSet).where(
            DerivedSet.organization_id == claim.organization_id,
            DerivedSet.document_version_id == claim.source_document_version_id,
            DerivedSet.configuration_id == claim.configuration_id,
            DerivedSet.status == "ready",
        ).order_by(DerivedSet.build_number.desc()).limit(1)
    )
    if derived_set is None:
        raise ValueError("embedding source chunks are not available")
    chunks = list((await session.scalars(
        select(Chunk).where(
            Chunk.organization_id == claim.organization_id,
            Chunk.derived_set_id == derived_set.id,
        ).order_by(Chunk.chunk_index)
    )).all())
    if not chunks:
        raise ValueError("embedding source chunks are not available")
    derived_set_id = derived_set.id
    chunk_ids = [chunk.id for chunk in chunks]
    inputs = [normalize_markdown_body(chunk.content) for chunk in chunks]
    await session.rollback()
    return derived_set_id, chunk_ids, inputs


async def process_next_embedding_reindex_item(
    session: AsyncSession,
    *,
    embedding_client: OllamaEmbeddingClient | None = None,
) -> UUID | None:
    """Claim, generate, persist and activate one embedding-only reindex item."""
    claim = await claim_next_embedding_reindex_item(session)
    if claim is None:
        return None
    stage = "embedding_prepare"
    try:
        now = _now()
        item, job, attempt = await _lock_claim(session, claim, now)
        organization = await session.scalar(
            select(Organization).where(Organization.id == claim.organization_id)
        )
        document = await session.scalar(select(Document).where(
            Document.organization_id == claim.organization_id,
            Document.id == claim.document_pk,
        ).with_for_update().execution_options(populate_existing=True))
        version = await session.scalar(select(DocumentVersion).where(
            DocumentVersion.organization_id == claim.organization_id,
            DocumentVersion.document_pk == claim.document_pk,
            DocumentVersion.id == claim.source_document_version_id,
        ))
        configuration = await session.scalar(select(DerivedConfiguration).where(
            DerivedConfiguration.organization_id == claim.organization_id,
            DerivedConfiguration.id == claim.configuration_id,
        ))
        if document is None or document.current_version_id != claim.source_document_version_id:
            await _succeed(session, item=item, job=job, attempt=attempt,
                           outcome="skipped", code="source_version_changed",
                           derived_set=None, now=now)
            await session.commit()
            return item.id
        if not is_pre_acl_retrieval_eligible(organization, document, version, now):
            await _succeed(session, item=item, job=job, attempt=attempt,
                           outcome="skipped", code="document_not_eligible",
                           derived_set=None, now=now)
            await session.commit()
            return item.id
        if (
            configuration is None
            or configuration.status != "active"
            or configuration.embedding_model is None
            or configuration.embedding_dimensions is None
        ):
            await _succeed(session, item=item, job=job, attempt=attempt,
                           outcome="skipped", code="configuration_not_applicable",
                           derived_set=None, now=now)
            await session.commit()
            return item.id
        active_set = await session.scalar(select(DerivedSet).where(
            DerivedSet.organization_id == claim.organization_id,
            DerivedSet.document_version_id == claim.source_document_version_id,
            DerivedSet.configuration_id == claim.configuration_id,
            DerivedSet.status == "ready",
            DerivedSet.is_active.is_(True),
        ).with_for_update())
        if active_set is not None:
            await _succeed(session, item=item, job=job, attempt=attempt,
                           outcome="skipped", code="already_current",
                           derived_set=None, now=now)
            await session.commit()
            return item.id
        source_set = await session.scalar(select(DerivedSet).where(
            DerivedSet.organization_id == claim.organization_id,
            DerivedSet.document_version_id == claim.source_document_version_id,
            DerivedSet.configuration_id == claim.configuration_id,
            DerivedSet.status == "ready",
        ).order_by(DerivedSet.build_number.desc()).limit(1))
        if source_set is None or not await session.scalar(select(func.count()).select_from(Chunk).where(
            Chunk.organization_id == claim.organization_id,
            Chunk.derived_set_id == source_set.id,
        )):
            await _succeed(session, item=item, job=job, attempt=attempt,
                           outcome="skipped", code="embedding_source_not_available",
                           derived_set=None, now=now)
            await session.commit()
            return item.id
        embedding_model = configuration.embedding_model
        embedding_dimensions = configuration.embedding_dimensions
        await session.rollback()
        derived_set_id, chunk_ids, inputs = await _load_embedding_work(session, claim)
        client = embedding_client or OllamaEmbeddingClient.from_settings(
            model=embedding_model,
            dimensions=embedding_dimensions,
        )
        stage = "embedding_generate"
        vectors = await client.embed_texts(inputs)

        item, job, attempt = await _lock_claim(session, claim, _now())
        organization = await session.scalar(
            select(Organization).where(Organization.id == claim.organization_id)
        )
        document = await session.scalar(select(Document).where(
            Document.organization_id == claim.organization_id,
            Document.id == claim.document_pk,
        ).with_for_update().execution_options(populate_existing=True))
        version = await session.scalar(select(DocumentVersion).where(
            DocumentVersion.organization_id == claim.organization_id,
            DocumentVersion.document_pk == claim.document_pk,
            DocumentVersion.id == claim.source_document_version_id,
        ))
        configuration = await session.scalar(select(DerivedConfiguration).where(
            DerivedConfiguration.organization_id == claim.organization_id,
            DerivedConfiguration.id == claim.configuration_id,
        ))
        final_now = _now()
        if document is None or document.current_version_id != claim.source_document_version_id:
            await _succeed(session, item=item, job=job, attempt=attempt,
                           outcome="skipped", code="source_version_changed",
                           derived_set=None, now=final_now)
            await session.commit()
            return item.id
        if not is_pre_acl_retrieval_eligible(organization, document, version, final_now):
            await _succeed(session, item=item, job=job, attempt=attempt,
                           outcome="skipped", code="document_not_eligible",
                           derived_set=None, now=final_now)
            await session.commit()
            return item.id
        if (
            configuration is None
            or configuration.status != "active"
            or configuration.embedding_model != embedding_model
            or configuration.embedding_dimensions != embedding_dimensions
        ):
            await _succeed(session, item=item, job=job, attempt=attempt,
                           outcome="skipped", code="configuration_not_applicable",
                           derived_set=None, now=final_now)
            await session.commit()
            return item.id
        active_set = await session.scalar(select(DerivedSet).where(
            DerivedSet.organization_id == claim.organization_id,
            DerivedSet.document_version_id == claim.source_document_version_id,
            DerivedSet.configuration_id == claim.configuration_id,
            DerivedSet.status == "ready",
            DerivedSet.is_active.is_(True),
        ).with_for_update())
        if active_set is not None:
            await _succeed(session, item=item, job=job, attempt=attempt,
                           outcome="skipped", code="already_current",
                           derived_set=None, now=final_now)
            await session.commit()
            return item.id
        derived_set = await session.scalar(select(DerivedSet).where(
            DerivedSet.organization_id == claim.organization_id,
            DerivedSet.id == derived_set_id,
            DerivedSet.document_version_id == claim.source_document_version_id,
            DerivedSet.configuration_id == claim.configuration_id,
            DerivedSet.status == "ready",
        ).with_for_update())
        if derived_set is None:
            await _succeed(session, item=item, job=job, attempt=attempt,
                           outcome="skipped", code="embedding_source_not_available",
                           derived_set=None, now=final_now)
            await session.commit()
            return item.id
        stage = "embedding_persist"
        await persist_chunk_embeddings(
            session,
            organization_id=claim.organization_id,
            derived_set_id=derived_set_id,
            vectors_by_chunk_id=dict(zip(chunk_ids, vectors, strict=True)),
        )
        stage = "embedding_activate"
        if await _all_required_derived_components_present(
            session,
            organization_id=claim.organization_id,
            derived_set_id=derived_set_id,
            configuration=configuration,
        ):
            result_set = await activate_derived_set(
                session,
                organization_id=claim.organization_id,
                derived_set_id=derived_set_id,
            )
        else:
            result_set = derived_set
        await _succeed(
            session, item=item, job=job, attempt=attempt,
            outcome="rebuilt", code=None, derived_set=result_set, now=final_now,
        )
        await session.commit()
        return item.id
    except _FencedAttempt:
        await session.rollback()
        return claim.item_id
    except Exception as error:
        await session.rollback()
        try:
            retryable, code = _classify_reindex_error(error)
            if code == "chunk_build_failed":
                code = f"{stage}_failed"
            item_id = await _record_failure(
                session, claim, retryable=retryable, code=code, now=_now(),
            )
            await session.commit()
            return item_id
        except Exception:
            await session.rollback()
            raise


async def _all_required_derived_components_present(
    session: AsyncSession,
    *,
    organization_id: UUID,
    derived_set_id: UUID,
    configuration: DerivedConfiguration,
) -> bool:
    if configuration.relationship_extractor_version is not None:
        # Zero explicit references is a valid complete graph component.
        await session.scalar(select(func.count()).select_from(DocumentRelationship).where(
            DocumentRelationship.organization_id == organization_id,
            DocumentRelationship.derived_set_id == derived_set_id,
        ))
    chunk_count = await session.scalar(
        select(func.count())
        .select_from(Chunk)
        .where(
            Chunk.organization_id == organization_id,
            Chunk.derived_set_id == derived_set_id,
        )
    )
    if not chunk_count:
        return False
    if configuration.embedding_model is not None:
        embedding_count = await session.scalar(
            select(func.count())
            .select_from(ChunkEmbedding)
            .where(
                ChunkEmbedding.organization_id == organization_id,
                ChunkEmbedding.derived_set_id == derived_set_id,
            )
        )
        if embedding_count != chunk_count:
            return False
    if configuration.full_text_configuration is not None:
        full_text_count = await session.scalar(
            select(func.count())
            .select_from(ChunkFullTextIndex)
            .where(
                ChunkFullTextIndex.organization_id == organization_id,
                ChunkFullTextIndex.derived_set_id == derived_set_id,
                ChunkFullTextIndex.full_text_configuration
                == configuration.full_text_configuration,
            )
        )
        if full_text_count != chunk_count:
            return False
    return True


async def process_next_full_text_reindex_item(
    session: AsyncSession,
) -> UUID | None:
    """Claim, build, persist and activate one full-text reindex item."""
    claim = await claim_next_full_text_reindex_item(session)
    if claim is None:
        return None
    stage = "full_text_prepare"
    try:
        now = _now()
        item, job, attempt = await _lock_claim(session, claim, now)
        organization = await session.scalar(
            select(Organization).where(Organization.id == claim.organization_id)
        )
        document = await session.scalar(
            select(Document)
            .where(
                Document.organization_id == claim.organization_id,
                Document.id == claim.document_pk,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        version = await session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.organization_id == claim.organization_id,
                DocumentVersion.document_pk == claim.document_pk,
                DocumentVersion.id == claim.source_document_version_id,
            )
        )
        configuration = await session.scalar(
            select(DerivedConfiguration).where(
                DerivedConfiguration.organization_id == claim.organization_id,
                DerivedConfiguration.id == claim.configuration_id,
            )
        )
        if (
            document is None
            or document.current_version_id != claim.source_document_version_id
        ):
            await _succeed(
                session, item=item, job=job, attempt=attempt,
                outcome="skipped", code="source_version_changed",
                derived_set=None, now=now,
            )
            await session.commit()
            return item.id
        if not is_pre_acl_retrieval_eligible(organization, document, version, now):
            await _succeed(
                session, item=item, job=job, attempt=attempt,
                outcome="skipped", code="document_not_eligible",
                derived_set=None, now=now,
            )
            await session.commit()
            return item.id
        if (
            configuration is None
            or configuration.status != "active"
            or configuration.full_text_configuration
            not in ALLOWED_FULL_TEXT_CONFIGURATIONS
        ):
            await _succeed(
                session, item=item, job=job, attempt=attempt,
                outcome="skipped", code="configuration_not_applicable",
                derived_set=None, now=now,
            )
            await session.commit()
            return item.id
        ft_config = configuration.full_text_configuration
        active_set = await session.scalar(
            select(DerivedSet)
            .where(
                DerivedSet.organization_id == claim.organization_id,
                DerivedSet.document_version_id == claim.source_document_version_id,
                DerivedSet.configuration_id == claim.configuration_id,
                DerivedSet.status == "ready",
                DerivedSet.is_active.is_(True),
            )
            .with_for_update()
        )
        if active_set is not None:
            await _succeed(
                session, item=item, job=job, attempt=attempt,
                outcome="skipped", code="already_current",
                derived_set=None, now=now,
            )
            await session.commit()
            return item.id
        source_set = await session.scalar(
            select(DerivedSet)
            .where(
                DerivedSet.organization_id == claim.organization_id,
                DerivedSet.document_version_id == claim.source_document_version_id,
                DerivedSet.configuration_id == claim.configuration_id,
                DerivedSet.status == "ready",
            )
            .order_by(DerivedSet.build_number.desc())
            .limit(1)
        )
        if source_set is None or not await session.scalar(
            select(func.count())
            .select_from(Chunk)
            .where(
                Chunk.organization_id == claim.organization_id,
                Chunk.derived_set_id == source_set.id,
            )
        ):
            await _succeed(
                session, item=item, job=job, attempt=attempt,
                outcome="skipped", code="full_text_source_not_available",
                derived_set=None, now=now,
            )
            await session.commit()
            return item.id

        stage = "full_text_persist"
        build_savepoint = await session.begin_nested()
        await persist_chunk_full_text_indexes(
            session,
            organization_id=claim.organization_id,
            derived_set_id=source_set.id,
        )
        final_now = _now()
        item, job, attempt = await _lock_claim(session, claim, final_now)
        organization = await session.scalar(
            select(Organization).where(Organization.id == claim.organization_id)
        )
        document = await session.scalar(
            select(Document)
            .where(
                Document.organization_id == claim.organization_id,
                Document.id == claim.document_pk,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        version = await session.scalar(
            select(DocumentVersion).where(
                DocumentVersion.organization_id == claim.organization_id,
                DocumentVersion.document_pk == claim.document_pk,
                DocumentVersion.id == claim.source_document_version_id,
            )
        )
        configuration = await session.scalar(
            select(DerivedConfiguration).where(
                DerivedConfiguration.organization_id == claim.organization_id,
                DerivedConfiguration.id == claim.configuration_id,
            )
        )
        if (
            document is None
            or document.current_version_id != claim.source_document_version_id
        ):
            await build_savepoint.rollback()
            await _succeed(
                session, item=item, job=job, attempt=attempt,
                outcome="skipped", code="source_version_changed",
                derived_set=None, now=final_now,
            )
            await session.commit()
            return item.id
        if not is_pre_acl_retrieval_eligible(
            organization, document, version, final_now
        ):
            await build_savepoint.rollback()
            await _succeed(
                session, item=item, job=job, attempt=attempt,
                outcome="skipped", code="document_not_eligible",
                derived_set=None, now=final_now,
            )
            await session.commit()
            return item.id
        if (
            configuration is None
            or configuration.status != "active"
            or configuration.full_text_configuration != ft_config
        ):
            await build_savepoint.rollback()
            await _succeed(
                session, item=item, job=job, attempt=attempt,
                outcome="skipped", code="configuration_not_applicable",
                derived_set=None, now=final_now,
            )
            await session.commit()
            return item.id
        active_set = await session.scalar(
            select(DerivedSet)
            .where(
                DerivedSet.organization_id == claim.organization_id,
                DerivedSet.document_version_id == claim.source_document_version_id,
                DerivedSet.configuration_id == claim.configuration_id,
                DerivedSet.status == "ready",
                DerivedSet.is_active.is_(True),
            )
            .with_for_update()
        )
        if active_set is not None:
            await build_savepoint.rollback()
            await _succeed(
                session, item=item, job=job, attempt=attempt,
                outcome="skipped", code="already_current",
                derived_set=None, now=final_now,
            )
            await session.commit()
            return item.id
        await build_savepoint.commit()

        stage = "full_text_activate"
        if await _all_required_derived_components_present(
            session,
            organization_id=claim.organization_id,
            derived_set_id=source_set.id,
            configuration=configuration,
        ):
            result_set = await activate_derived_set(
                session,
                organization_id=claim.organization_id,
                derived_set_id=source_set.id,
            )
        else:
            result_set = source_set
        await _succeed(
            session, item=item, job=job, attempt=attempt,
            outcome="rebuilt", code=None, derived_set=result_set, now=final_now,
        )
        await session.commit()
        return item.id
    except _FencedAttempt:
        await session.rollback()
        return claim.item_id
    except Exception as error:
        await session.rollback()
        try:
            retryable, code = _classify_reindex_error(error)
            if code == "chunk_build_failed":
                code = f"{stage}_failed"
            item_id = await _record_failure(
                session, claim, retryable=retryable, code=code, now=_now(),
            )
            await session.commit()
            return item_id
        except Exception:
            await session.rollback()
            raise


async def process_next_relationship_reindex_item(
    session: AsyncSession,
) -> UUID | None:
    """Materialize one relationship component and activate only when complete."""
    claim = await claim_next_relationship_reindex_item(session)
    if claim is None:
        return None
    stage = "relationships_prepare"
    try:
        now = _now()
        item, job, attempt = await _lock_claim(session, claim, now)
        document = await session.scalar(select(Document).where(
            Document.organization_id == claim.organization_id, Document.id == claim.document_pk,
        ).with_for_update())
        version = await session.scalar(select(DocumentVersion).where(
            DocumentVersion.organization_id == claim.organization_id,
            DocumentVersion.document_pk == claim.document_pk,
            DocumentVersion.id == claim.source_document_version_id,
        ))
        organization = await session.scalar(select(Organization).where(Organization.id == claim.organization_id))
        configuration = await session.scalar(select(DerivedConfiguration).where(
            DerivedConfiguration.organization_id == claim.organization_id,
            DerivedConfiguration.id == claim.configuration_id,
        ))
        if document is None or document.current_version_id != claim.source_document_version_id:
            await _succeed(session, item=item, job=job, attempt=attempt, outcome="skipped", code="source_version_changed", derived_set=None, now=now)
            await session.commit(); return item.id
        if not is_pre_acl_retrieval_eligible(organization, document, version, now):
            await _succeed(session, item=item, job=job, attempt=attempt, outcome="skipped", code="document_not_eligible", derived_set=None, now=now)
            await session.commit(); return item.id
        if configuration is None or configuration.status != "active" or not configuration.relationship_extractor_version:
            await _succeed(session, item=item, job=job, attempt=attempt, outcome="skipped", code="configuration_not_applicable", derived_set=None, now=now)
            await session.commit(); return item.id
        extractor_version = configuration.relationship_extractor_version
        source_set = await session.scalar(select(DerivedSet).where(
            DerivedSet.organization_id == claim.organization_id,
            DerivedSet.document_version_id == claim.source_document_version_id,
            DerivedSet.configuration_id == claim.configuration_id,
            DerivedSet.status == "ready",
        ).order_by(DerivedSet.build_number.desc()).limit(1))
        if source_set is None:
            await _succeed(session, item=item, job=job, attempt=attempt, outcome="skipped", code="relationships_source_not_available", derived_set=None, now=now)
            await session.commit(); return item.id
        stage = "relationships_persist"
        build_savepoint = await session.begin_nested()
        await persist_document_relationships(session, organization_id=claim.organization_id, derived_set_id=source_set.id)
        final_now = _now()
        item, job, attempt = await _lock_claim(session, claim, final_now)
        document = await session.scalar(select(Document).where(
            Document.organization_id == claim.organization_id, Document.id == claim.document_pk,
        ).with_for_update().execution_options(populate_existing=True))
        version = await session.scalar(select(DocumentVersion).where(
            DocumentVersion.organization_id == claim.organization_id,
            DocumentVersion.document_pk == claim.document_pk,
            DocumentVersion.id == claim.source_document_version_id,
        ).execution_options(populate_existing=True))
        organization = await session.scalar(select(Organization).where(
            Organization.id == claim.organization_id,
        ).execution_options(populate_existing=True))
        current_configuration = await session.scalar(select(DerivedConfiguration).where(
            DerivedConfiguration.organization_id == claim.organization_id,
            DerivedConfiguration.id == claim.configuration_id,
        ).execution_options(populate_existing=True))
        if document is None or document.current_version_id != claim.source_document_version_id:
            await build_savepoint.rollback()
            await _succeed(session, item=item, job=job, attempt=attempt, outcome="skipped", code="source_version_changed", derived_set=None, now=final_now)
            await session.commit(); return item.id
        if not is_pre_acl_retrieval_eligible(organization, document, version, final_now):
            await build_savepoint.rollback()
            await _succeed(session, item=item, job=job, attempt=attempt, outcome="skipped", code="document_not_eligible", derived_set=None, now=final_now)
            await session.commit(); return item.id
        if (current_configuration is None or current_configuration.status != "active"
                or current_configuration.relationship_extractor_version != extractor_version):
            await build_savepoint.rollback()
            await _succeed(session, item=item, job=job, attempt=attempt, outcome="skipped", code="configuration_not_applicable", derived_set=None, now=final_now)
            await session.commit(); return item.id
        await build_savepoint.commit()
        if await _all_required_derived_components_present(session, organization_id=claim.organization_id, derived_set_id=source_set.id, configuration=configuration):
            source_set = await activate_derived_set(session, organization_id=claim.organization_id, derived_set_id=source_set.id)
        await _succeed(session, item=item, job=job, attempt=attempt, outcome="rebuilt", code=None, derived_set=source_set, now=final_now)
        await session.commit(); return item.id
    except _FencedAttempt:
        await session.rollback(); return claim.item_id
    except Exception as error:
        await session.rollback()
        try:
            retryable, code = _classify_reindex_error(error)
            item_id = await _record_failure(
                session,
                claim,
                retryable=retryable,
                code=f"{stage}_{code}",
                now=_now(),
            )
            await session.commit()
            return item_id
        except Exception:
            await session.rollback()
            raise


async def reclaim_expired_chunk_reindex_item(
    session: AsyncSession, *, now: datetime | None = None,
) -> UUID | None:
    """Recover one expired attempt; a later normal claim creates attempt k+1."""
    reclaimed_at = now or _now()
    try:
        item = await session.scalar(
            select(ReindexJobItem).join(
                ReindexJobItemAttempt,
                ReindexJobItemAttempt.id == ReindexJobItem.active_attempt_id,
            ).where(
                ReindexJobItem.processing_status == "running",
                ReindexJobItemAttempt.status == "running",
                ReindexJobItemAttempt.lease_expires_at <= reclaimed_at,
            ).order_by(ReindexJobItemAttempt.lease_expires_at, ReindexJobItem.id)
            .with_for_update(of=ReindexJobItem, skip_locked=True).limit(1)
        )
        if item is None:
            await session.rollback()
            return None
        job = await session.scalar(select(ReindexJob).where(
            ReindexJob.organization_id == item.organization_id,
            ReindexJob.id == item.reindex_job_id,
        ).with_for_update())
        attempt = await session.scalar(select(ReindexJobItemAttempt).where(
            ReindexJobItemAttempt.organization_id == item.organization_id,
            ReindexJobItemAttempt.reindex_job_item_id == item.id,
            ReindexJobItemAttempt.id == item.active_attempt_id,
        ).with_for_update())
        if job is None or attempt is None or attempt.status != "running" or attempt.lease_expires_at > reclaimed_at:
            await session.rollback()
            return None
        if attempt.attempt_number < MAX_ATTEMPTS:
            attempt.status, attempt.retryable = "failed", True
            attempt.error_code, attempt.completed_at = "lease_expired", reclaimed_at
            item.processing_status, item.active_attempt_id = "queued", None
            item.next_retry_at = reclaimed_at + timedelta(seconds=RETRY_DELAY_SECONDS)
            item.updated_at, job.status = reclaimed_at, "running"
        else:
            await _fail(session, item=item, job=job, attempt=attempt, code="lease_expired", now=reclaimed_at)
        await session.commit()
        return item.id
    except Exception:
        await session.rollback()
        raise
