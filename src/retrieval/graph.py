"""Bounded graph expansion over already-authorized current documents."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.storage import DerivedSet, Document, DocumentRelationship, DocumentVersion, Organization


@dataclass(frozen=True)
class GraphPath:
    document_pk: UUID
    document_id: str
    hops: tuple[tuple[UUID, str, UUID], ...]


async def bounded_expand(
    session: AsyncSession, *, organization_id: UUID, seed_document_pks: set[UUID],
    allowed_document_pks: set[UUID], max_depth: int, max_documents: int,
    relationship_types: set[str],
) -> list[GraphPath]:
    """Expand only ACL-authorized current sources and targets before budgeting.

    Hidden nodes are omitted before queue/budget accounting, so they cannot
    alter result count, path shape or returned scores.
    """
    if max_depth < 1 or max_documents < 1 or not relationship_types:
        return []
    seed_rows = await session.scalars(
        select(Document.id)
        .where(
            Document.organization_id == organization_id,
            Document.id.in_(seed_document_pks & allowed_document_pks),
        )
        .order_by(Document.document_id)
    )
    frontier = [(doc, tuple()) for doc in seed_rows]
    visited = {doc for doc, _ in frontier}
    reported = set()
    results: list[GraphPath] = []
    while frontier and len(results) < max_documents:
        source, path = frontier.pop(0)
        if len(path) >= max_depth:
            continue
        rows = (await session.execute(
            select(DocumentRelationship, Document, DocumentVersion, Organization)
            .join(DerivedSet, DerivedSet.id == DocumentRelationship.derived_set_id)
            .join(Document, Document.id == DocumentRelationship.target_document_pk)
            .join(DocumentVersion, DocumentVersion.id == Document.current_version_id)
            .join(Organization, Organization.id == Document.organization_id)
            .where(
                DocumentRelationship.organization_id == organization_id,
                DocumentRelationship.source_document_pk == source,
                DocumentRelationship.relationship_type.in_(relationship_types),
                DerivedSet.organization_id == organization_id,
                DerivedSet.is_active.is_(True),
                DerivedSet.document_version_id == DocumentRelationship.source_document_version_id,
                Document.organization_id == organization_id,
                Document.id.in_(allowed_document_pks),
                Document.record_state == "active",
                DocumentVersion.document_status == "active",
                DocumentVersion.review_state == "approved",
                (DocumentVersion.effective_from.is_(None) | (DocumentVersion.effective_from <= func.now())),
                (DocumentVersion.effective_until.is_(None) | (DocumentVersion.effective_until > func.now())),
                Organization.status == "active",
            )
            .order_by(
                DocumentRelationship.relationship_type,
                Document.document_id,
                DocumentRelationship.source_field,
                DocumentRelationship.reference_index,
            )
        )).all()
        for relation, target, _, _ in rows:
            if target.id in reported:
                continue
            next_path = path + ((source, relation.relationship_type, target.id),)
            reported.add(target.id)
            results.append(GraphPath(document_pk=target.id, document_id=target.document_id, hops=next_path))
            if len(results) >= max_documents:
                break
            if target.id not in visited:
                visited.add(target.id)
                frontier.append((target.id, next_path))
    return results
