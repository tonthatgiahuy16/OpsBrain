"""Deterministically materialize explicit validated frontmatter relationships."""

from hashlib import sha256
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.ingestion.frontmatter import OPTIONAL_REFERENCE_TYPES, REQUIRED_REFERENCE_TYPES
from src.models.storage import Document, DocumentRelationship, DocumentVersion, DerivedConfiguration, DerivedSet


RELATIONSHIP_TYPES = {
    ("service", "dependency_refs"): "depends_on",
    ("deployment", "service_refs"): "deploys",
    ("incident", "affected_service_refs"): "affects",
    ("postmortem", "incident_refs"): "analyzes",
    ("postmortem", "contributing_service_refs"): "involves",
    ("runbook", "service_refs"): "applies_to",
    ("alert", "service_refs"): "monitors",
}


async def persist_document_relationships(
    session: AsyncSession, *, organization_id: UUID, derived_set_id: UUID,
) -> list[DocumentRelationship]:
    """Persist only resolvable explicit references for one source derived set.

    Required references were rejected at batch validation; a target that became
    unavailable later is skipped so a rebuild never invents a dangling edge.
    """
    derived_set = await session.scalar(select(DerivedSet).where(
        DerivedSet.organization_id == organization_id, DerivedSet.id == derived_set_id,
    ))
    if derived_set is None:
        raise ValueError("derived set not found")
    configuration = await session.scalar(select(DerivedConfiguration).where(
        DerivedConfiguration.organization_id == organization_id,
        DerivedConfiguration.id == derived_set.configuration_id,
    ))
    if configuration is None or not configuration.relationship_extractor_version:
        raise ValueError("relationship extraction is not configured")
    source = await session.scalar(select(Document).where(
        Document.organization_id == organization_id, Document.id == derived_set.document_pk,
    ))
    version = await session.scalar(select(DocumentVersion).where(
        DocumentVersion.organization_id == organization_id,
        DocumentVersion.id == derived_set.document_version_id,
        DocumentVersion.document_pk == derived_set.document_pk,
    ))
    if source is None or version is None:
        raise ValueError("relationship source version not found")

    fields = {**REQUIRED_REFERENCE_TYPES.get(source.document_type, {}), **OPTIONAL_REFERENCE_TYPES.get(source.document_type, {})}
    created: list[DocumentRelationship] = []
    for field, expected_type in fields.items():
        for index, target_document_id in enumerate(version.frontmatter_snapshot.get(field, [])):
            target = await session.scalar(select(Document).where(
                Document.organization_id == organization_id,
                Document.document_id == target_document_id,
                Document.record_state == "active",
            ))
            if target is None or target.document_type != expected_type or target.current_version_id is None:
                continue
            target_version = await session.scalar(select(DocumentVersion).where(
                DocumentVersion.organization_id == organization_id,
                DocumentVersion.document_pk == target.id,
                DocumentVersion.id == target.current_version_id,
            ))
            if target_version is None:
                continue
            relationship_type = RELATIONSHIP_TYPES[(source.document_type, field)]
            key = sha256(f"{version.id}:{field}:{relationship_type}:{target.id}".encode()).hexdigest()
            row = await session.scalar(select(DocumentRelationship).where(
                DocumentRelationship.organization_id == organization_id,
                DocumentRelationship.derived_set_id == derived_set_id,
                DocumentRelationship.relationship_key == key,
            ))
            if row is None:
                row = DocumentRelationship(
                    organization_id=organization_id, derived_set_id=derived_set_id,
                    relationship_key=key, source_document_pk=source.id,
                    source_document_version_id=version.id, target_document_pk=target.id,
                    resolved_target_version_id=target_version.id, source_field=field,
                    relationship_type=relationship_type, reference_index=index,
                )
                session.add(row)
            created.append(row)
    await session.flush()
    return created
