"""Idempotently seed the expanded M8 gold-evaluation organization.

Seeds an isolated ``gold-eval-org`` organization containing the 12 baseline
``data/sample-vault`` notes and the 95 ``data/gold-vault`` notes (107 total),
creates every team, role, and principal declared in ``gold_questions_v2.jsonl``,
submits approval decisions so active notes queue normal reindex work, and writes
local opaque token files outside the repository for ``evaluate_vector_baseline.py``.
"""

import argparse
import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import secrets
import tempfile
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.config import get_settings
from src.database import WorkerAsyncSessionLocal
from src.ingestion.canonicalization import canonical_content_hash
from src.ingestion.chunking import CHUNKING_VERSION
from src.ingestion.frontmatter import validate_markdown_document
from src.ingestion.lifecycle import ingest_validated_document
from src.ingestion.review import submit_review_decision
from src.models.storage import (
    DerivedConfiguration,
    Document,
    DocumentVersion,
    Organization,
    Principal,
    PrincipalRoleMembership,
    PrincipalTeamMembership,
    Role,
    RoleCapability,
    Team,
)


ORGANIZATION_KEY = "gold-eval-org"
REPO_ROOT = Path(__file__).parents[1]
VAULT_ROOTS = (
    ("sample-vault", REPO_ROOT / "data" / "sample-vault"),
    ("gold-vault", REPO_ROOT / "data" / "gold-vault"),
)

ALL_TEAMS = (
    "commerce-platform",
    "incident-response",
    "payments-platform",
    "platform-engineering",
    "risk-platform",
)

ALL_ROLES = (
    "backend-engineer",
    "data-analyst",
    "incident-commander",
    "junior-developer",
    "qa-engineer",
    "risk-analyst",
    "sre-engineer",
    "staff-engineer",
    "support-engineer",
    "viewer",
)

ALL_ACL_USERS = (
    "data-lead-01",
    "ext-viewer-11",
    "oncall-lead-01",
    "pay-dev-04",
    "pay-eng-03",
    "pay-qa-03",
    "payments-lead-01",
    "plat-analyst-02",
    "plat-sre-05",
    "platform-lead-01",
    "risk-analyst-08",
    "risk-lead-03",
    "risk-support-07",
    "sec-lead-01",
    "staff-db-02",
)

# principal_key -> (role_key, team_keys)
QUERY_PRINCIPALS: dict[str, tuple[str, tuple[str, ...]]] = {
    "gold-eval-reader": ("viewer", ()),
    "pay-dev-04": ("junior-developer", ("payments-platform",)),
    "plat-analyst-02": ("data-analyst", ("platform-engineering",)),
    "risk-support-07": ("support-engineer", ("risk-platform",)),
    "ext-viewer-11": ("viewer", ("platform-engineering",)),
    "pay-qa-03": ("qa-engineer", ("payments-platform",)),
    "oncall-lead-01": ("incident-commander", ("incident-response",)),
    "risk-lead-03": ("staff-engineer", ("risk-platform",)),
    "plat-sre-05": ("sre-engineer", ("platform-engineering",)),
    "risk-analyst-08": ("risk-analyst", ("risk-platform",)),
    "pay-eng-03": ("backend-engineer", ("payments-platform",)),
    "payments-lead-01": ("staff-engineer", ("payments-platform",)),
}


async def _organization(session: AsyncSession) -> Organization:
    organization = await session.scalar(
        select(Organization).where(Organization.organization_key == ORGANIZATION_KEY)
    )
    if organization is None:
        organization = Organization(
            id=uuid4(),
            organization_key=ORGANIZATION_KEY,
            display_name="M8 Gold Evaluation Organization",
            status="active",
        )
        session.add(organization)
        await session.flush()
    return organization


async def _principal(session: AsyncSession, *, organization_id: UUID, key: str) -> Principal:
    stored = await session.scalar(
        select(Principal).where(
            Principal.organization_id == organization_id,
            Principal.principal_key == key,
        )
    )
    if stored is None:
        stored = Principal(
            id=uuid4(),
            organization_id=organization_id,
            principal_key=key,
            principal_kind="user",
            display_name=key,
            status="active",
        )
        session.add(stored)
        await session.flush()
    return stored


async def _team(session: AsyncSession, *, organization_id: UUID, key: str) -> Team:
    stored = await session.scalar(
        select(Team).where(Team.organization_id == organization_id, Team.team_key == key)
    )
    if stored is None:
        stored = Team(
            id=uuid4(),
            organization_id=organization_id,
            team_key=key,
            display_name=key,
            status="active",
        )
        session.add(stored)
        await session.flush()
    return stored


async def _role(session: AsyncSession, *, organization_id: UUID, key: str) -> Role:
    stored = await session.scalar(
        select(Role).where(Role.organization_id == organization_id, Role.role_key == key)
    )
    if stored is None:
        stored = Role(
            id=uuid4(),
            organization_id=organization_id,
            role_key=key,
            display_name=key,
            status="active",
        )
        session.add(stored)
        await session.flush()
    return stored


async def _role_membership(
    session: AsyncSession,
    *,
    organization_id: UUID,
    principal_id: UUID,
    role_id: UUID,
    status: str = "active",
) -> None:
    stored = await session.scalar(
        select(PrincipalRoleMembership).where(
            PrincipalRoleMembership.organization_id == organization_id,
            PrincipalRoleMembership.principal_id == principal_id,
            PrincipalRoleMembership.role_id == role_id,
        )
    )
    if stored is None:
        session.add(
            PrincipalRoleMembership(
                organization_id=organization_id,
                principal_id=principal_id,
                role_id=role_id,
                status=status,
            )
        )
    elif stored.status != status:
        stored.status = status
    await session.flush()


async def _team_membership(
    session: AsyncSession,
    *,
    organization_id: UUID,
    principal_id: UUID,
    team_id: UUID,
    status: str = "active",
) -> None:
    stored = await session.scalar(
        select(PrincipalTeamMembership).where(
            PrincipalTeamMembership.organization_id == organization_id,
            PrincipalTeamMembership.principal_id == principal_id,
            PrincipalTeamMembership.team_id == team_id,
        )
    )
    if stored is None:
        session.add(
            PrincipalTeamMembership(
                organization_id=organization_id,
                principal_id=principal_id,
                team_id=team_id,
                status=status,
            )
        )
    elif stored.status != status:
        stored.status = status
    await session.flush()


async def _grant(
    session: AsyncSession,
    *,
    organization_id: UUID,
    role_id: UUID,
    capability_key: str,
    granted_by_principal_id: UUID,
) -> None:
    stored = await session.scalar(
        select(RoleCapability).where(
            RoleCapability.organization_id == organization_id,
            RoleCapability.role_id == role_id,
            RoleCapability.capability_key == capability_key,
        )
    )
    if stored is None:
        session.add(
            RoleCapability(
                organization_id=organization_id,
                role_id=role_id,
                capability_key=capability_key,
                status="active",
                granted_by_principal_id=granted_by_principal_id,
                granted_at=datetime.now(timezone.utc),
            )
        )
        await session.flush()
    elif stored.status != "active":
        stored.status = "active"
        stored.revoked_at = None
        stored.revoked_by_principal_id = None
        await session.flush()


async def _configuration(
    session: AsyncSession,
    *,
    organization_id: UUID,
    principal_id: UUID,
    dimensions: int,
    full_text_configuration: str | None,
    relationship_extractor_version: str | None,
) -> DerivedConfiguration:
    key = "gold-eval-nomic-embed-text-ft-graph-v1"
    payload = {"max_characters": 1200}
    configuration_hash = sha256(repr(sorted(payload.items())).encode()).hexdigest()
    configuration = await session.scalar(
        select(DerivedConfiguration).where(
            DerivedConfiguration.organization_id == organization_id,
            DerivedConfiguration.configuration_key == key,
        )
    )
    if configuration is None:
        configuration = DerivedConfiguration(
            id=uuid4(),
            organization_id=organization_id,
            configuration_key=key,
            chunking_version=CHUNKING_VERSION,
            embedding_model="nomic-embed-text",
            embedding_dimensions=dimensions,
            full_text_configuration=full_text_configuration,
            relationship_extractor_version=relationship_extractor_version,
            configuration_payload=payload,
            configuration_hash=configuration_hash,
            status="active",
            created_by_principal_id=principal_id,
        )
        session.add(configuration)
        await session.flush()
    elif (
        configuration.chunking_version != CHUNKING_VERSION
        or configuration.configuration_payload != payload
        or configuration.configuration_hash != configuration_hash
        or configuration.status != "active"
        or configuration.embedding_model != "nomic-embed-text"
        or configuration.embedding_dimensions != dimensions
        or configuration.full_text_configuration != full_text_configuration
        or configuration.relationship_extractor_version != relationship_extractor_version
    ):
        raise ValueError(
            "gold-eval configuration conflicts with the frozen M8 profile"
        )
    return configuration


async def _seed_identities(
    *,
    dimensions: int,
    full_text_configuration: str | None,
    relationship_extractor_version: str | None,
) -> dict[str, UUID]:
    """Create organization, teams, roles, principals, capabilities, and config."""
    engine = create_async_engine(get_settings().MIGRATION_DATABASE_URL)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            organization = await _organization(session)
            author = await _principal(session, organization_id=organization.id, key="gold-eval-author")
            reviewer = await _principal(session, organization_id=organization.id, key="gold-eval-reviewer")

            teams = {
                key: await _team(session, organization_id=organization.id, key=key)
                for key in ALL_TEAMS
            }
            roles = {
                key: await _role(session, organization_id=organization.id, key=key)
                for key in ALL_ROLES
            }
            query_role = await _role(session, organization_id=organization.id, key="gold-eval-query")
            reviewer_role = await _role(session, organization_id=organization.id, key="gold-eval-reviewer")

            await _grant(
                session,
                organization_id=organization.id,
                role_id=query_role.id,
                capability_key="query:execute",
                granted_by_principal_id=author.id,
            )
            for cap in ("document:approve", "query:execute"):
                await _grant(
                    session,
                    organization_id=organization.id,
                    role_id=reviewer_role.id,
                    capability_key=cap,
                    granted_by_principal_id=author.id,
                )

            await _role_membership(
                session,
                organization_id=organization.id,
                principal_id=reviewer.id,
                role_id=reviewer_role.id,
            )
            # Reviewer needs visibility across all teams and roles used by restricted docs.
            for team in teams.values():
                await _team_membership(
                    session,
                    organization_id=organization.id,
                    principal_id=reviewer.id,
                    team_id=team.id,
                )
            for role in roles.values():
                await _role_membership(
                    session,
                    organization_id=organization.id,
                    principal_id=reviewer.id,
                    role_id=role.id,
                )

            principals: dict[str, Principal] = {}
            for key in ALL_ACL_USERS:
                principals[key] = await _principal(session, organization_id=organization.id, key=key)

            for key, (role_key, team_keys) in QUERY_PRINCIPALS.items():
                principal = principals.get(key) or await _principal(
                    session, organization_id=organization.id, key=key
                )
                principals[key] = principal
                await _role_membership(
                    session,
                    organization_id=organization.id,
                    principal_id=principal.id,
                    role_id=query_role.id,
                )
                await _role_membership(
                    session,
                    organization_id=organization.id,
                    principal_id=principal.id,
                    role_id=roles[role_key].id,
                )
                for tkey in team_keys:
                    await _team_membership(
                        session,
                        organization_id=organization.id,
                        principal_id=principal.id,
                        team_id=teams[tkey].id,
                    )

            configuration = await _configuration(
                session,
                organization_id=organization.id,
                principal_id=author.id,
                dimensions=dimensions,
                full_text_configuration=full_text_configuration,
                relationship_extractor_version=relationship_extractor_version,
            )
            await session.commit()

            seeded = {
                "organization_id": organization.id,
                "author_id": author.id,
                "reviewer_id": reviewer.id,
                "configuration_id": configuration.id,
            }
            for key, principal in principals.items():
                seeded[key] = principal.id
            return seeded
    finally:
        await engine.dispose()


async def _seed_documents(*, seeded: dict[str, UUID]) -> tuple[int, int]:
    """Ingest and approve all sample-vault and gold-vault notes."""
    notes: list[tuple[str, Path]] = []
    for vault_name, vault_root in VAULT_ROOTS:
        for path in sorted(vault_root.rglob("*.md")):
            rel = path.relative_to(vault_root).as_posix()
            notes.append((f"obsidian://{vault_name}/{rel}", path))

    approved = 0
    queued = 0
    async with WorkerAsyncSessionLocal() as session:
        for source_uri, path in notes:
            parsed = validate_markdown_document(
                path.read_text(encoding="utf-8"),
                source_uri=source_uri,
            )
            source = parsed.model_copy(
                update={
                    "frontmatter": parsed.frontmatter.model_copy(
                        update={"review_state": "in_review"}
                    )
                }
            )
            approved_source = parsed.model_copy(
                update={
                    "frontmatter": parsed.frontmatter.model_copy(
                        update={"review_state": "approved"}
                    )
                }
            )
            current_approved_hash = await session.scalar(
                select(DocumentVersion.content_hash)
                .join(Document, Document.current_version_id == DocumentVersion.id)
                .where(
                    Document.organization_id == seeded["organization_id"],
                    Document.document_id == parsed.frontmatter.document_id,
                    Document.record_state == "active",
                    Document.current_source_uri == source_uri,
                    DocumentVersion.organization_id == seeded["organization_id"],
                    DocumentVersion.review_state == "approved",
                )
            )
            if current_approved_hash == canonical_content_hash(approved_source):
                approved += 1
                continue
            ingested = await ingest_validated_document(
                session,
                organization_id=seeded["organization_id"],
                actor_principal_id=seeded["author_id"],
                document=source,
            )
            version = await session.scalar(
                select(DocumentVersion).where(
                    DocumentVersion.organization_id == seeded["organization_id"],
                    DocumentVersion.id == ingested.document_version_id,
                )
            )
            if version is None:
                raise RuntimeError(f"ingested version missing for {source_uri}")
            if version.review_state != "approved":
                result = await submit_review_decision(
                    session,
                    organization_id=seeded["organization_id"],
                    document_pk=ingested.document_pk,
                    expected_version_id=ingested.document_version_id,
                    reviewer_principal_id=seeded["reviewer_id"],
                    decision="approve",
                    reason="Bootstrap M8 gold-vault corpus",
                    request_id=f"gold-eval:{source_uri}",
                    idempotency_key=f"gold-eval:{source_uri}:{ingested.content_hash}",
                    selected_configuration_id=seeded["configuration_id"],
                )
                queued += int(result.reindex_job_id is not None)
            approved += 1
        await session.commit()
    return approved, queued


def _load_or_generate_tokens(token_dir: Path, *, rotate_tokens: bool) -> dict[str, str]:
    """Load existing local tokens or generate fresh random tokens."""
    tokens_path = token_dir / "tokens.json"
    existing: dict[str, str] = {}
    if not rotate_tokens and tokens_path.exists():
        raw = json.loads(tokens_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            existing = {
                str(k): str(v) for k, v in raw.items() if isinstance(v, str) and v
            }
    return {
        principal_key: existing.get(principal_key) or secrets.token_urlsafe(32)
        for principal_key in QUERY_PRINCIPALS
    }


async def load_gold_vault(
    *,
    dimensions: int,
    full_text_configuration: str | None,
    relationship_extractor_version: str | None,
    token_dir: Path,
    rotate_tokens: bool = False,
) -> dict[str, str]:
    """Seed the M8 evaluation organization and write local token files."""
    seeded = await _seed_identities(
        dimensions=dimensions,
        full_text_configuration=full_text_configuration,
        relationship_extractor_version=relationship_extractor_version,
    )
    approved, queued = await _seed_documents(seeded=seeded)

    token_dir.mkdir(parents=True, exist_ok=True)
    tokens_by_subject = _load_or_generate_tokens(token_dir, rotate_tokens=rotate_tokens)
    token_map = {
        token: str(seeded[principal_key])
        for principal_key, token in tokens_by_subject.items()
    }

    (token_dir / "tokens.json").write_text(
        json.dumps(tokens_by_subject, indent=2) + "\n", encoding="utf-8"
    )
    (token_dir / "token_map.json").write_text(
        json.dumps(token_map) + "\n", encoding="utf-8"
    )
    print(
        f"organization={ORGANIZATION_KEY} documents={approved} "
        f"reindex_jobs={queued} tokens_dir={token_dir}"
    )
    return token_map


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dimensions", type=int, default=768)
    parser.add_argument(
        "--full-text-configuration",
        choices=("english",),
        default="english",
    )
    parser.add_argument(
        "--relationship-extractor-version",
        choices=("frontmatter-v1",),
        default="frontmatter-v1",
    )
    parser.add_argument(
        "--token-dir",
        type=Path,
        default=Path(tempfile.gettempdir()) / "opsbrain-gold-eval",
    )
    parser.add_argument(
        "--rotate-tokens",
        action="store_true",
        help="Regenerate random tokens instead of reusing tokens.json.",
    )
    args = parser.parse_args()
    if args.dimensions < 1:
        parser.error("--dimensions must be positive")
    asyncio.run(
        load_gold_vault(
            dimensions=args.dimensions,
            full_text_configuration=args.full_text_configuration,
            relationship_extractor_version=args.relationship_extractor_version,
            token_dir=args.token_dir,
            rotate_tokens=args.rotate_tokens,
        )
    )


if __name__ == "__main__":
    main()
