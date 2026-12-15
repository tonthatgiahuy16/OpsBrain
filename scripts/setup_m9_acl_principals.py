"""Idempotently seed M9.6 capability-matrix principals and export local token files.

Creates/verifies the capability-matrix principals in ``acl-eval-org``:
- ``acl-cap-query-only``: ``query:execute``
- ``acl-cap-reader``: ``query:execute``, ``document:read_state``
- ``acl-cap-operator``: ``query:execute``, ``document:read_state``, ``index:rebuild``, ``index:read``

Reuses the four ACL principals from ``acl-eval-org`` and ``gold-eval-reader``
from ``gold-eval-org`` for cross-org tests. Writes opaque local dev tokens ONLY
to git-ignored files under ``data/local/`` and never prints token values.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
from pathlib import Path
from uuid import UUID, uuid4

os.environ.pop("DATABASE_URL", None)

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.config import get_settings
from src.models.storage import (
    Organization,
    Principal,
    PrincipalRoleMembership,
    Role,
)
from src.operations.capabilities import grant_capability, privileged_dsn

DEFAULT_OUT_DIR = Path(__file__).parents[1] / "data" / "local"

CAPABILITY_MATRIX_PRINCIPALS: dict[str, dict[str, object]] = {
    "query-only": {
        "principal_key": "acl-cap-query-only",
        "role_key": "acl-eval-query",
        "capabilities": ("query:execute",),
        "acl_role_key": "incident-reader",
    },
    "reader": {
        "principal_key": "acl-cap-reader",
        "role_key": "acl-cap-reader",
        "capabilities": ("query:execute", "document:read_state"),
        "acl_role_key": "incident-reader",
    },
    "operator": {
        "principal_key": "acl-cap-operator",
        "role_key": "acl-cap-operator",
        "capabilities": (
            "query:execute",
            "document:read_state",
            "index:rebuild",
            "index:read",
        ),
        "acl_role_key": "incident-reader",
    },
}

EXISTING_ACL_PRINCIPALS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "incident-reader": (
        "acl-eval-org",
        "acl-incident-reader",
        ("query:execute",),
    ),
    "incident-reader-revoked": (
        "acl-eval-org",
        "acl-incident-reader-revoked",
        ("query:execute",),
    ),
    "incident-response-member": (
        "acl-eval-org",
        "acl-incident-response-member",
        ("query:execute",),
    ),
    "risk-platform-member": (
        "acl-eval-org",
        "acl-risk-platform-member",
        ("query:execute",),
    ),
    "cross-org-gold-reader": (
        "gold-eval-org",
        "gold-eval-reader",
        ("query:execute", "document:read_state", "index:rebuild"),
    ),
}


async def _get_org(session: AsyncSession, org_key: str) -> Organization:
    org = await session.scalar(
        select(Organization).where(Organization.organization_key == org_key)
    )
    if org is None:
        raise RuntimeError(f"Organization not found: {org_key}")
    return org


async def _ensure_principal(
    session: AsyncSession, *, organization_id: UUID, key: str
) -> Principal:
    principal = await session.scalar(
        select(Principal).where(
            Principal.organization_id == organization_id,
            Principal.principal_key == key,
        )
    )
    if principal is None:
        principal = Principal(
            id=uuid4(),
            organization_id=organization_id,
            principal_key=key,
            principal_kind="user",
            display_name=key,
            status="active",
        )
        session.add(principal)
        await session.flush()
    return principal


async def _ensure_role_membership(
    session: AsyncSession,
    *,
    organization_id: UUID,
    principal_id: UUID,
    role_key: str,
) -> None:
    role = await session.scalar(
        select(Role).where(
            Role.organization_id == organization_id,
            Role.role_key == role_key,
        )
    )
    if role is None:
        raise RuntimeError(f"Role not found: {role_key}")
    membership = await session.scalar(
        select(PrincipalRoleMembership).where(
            PrincipalRoleMembership.organization_id == organization_id,
            PrincipalRoleMembership.principal_id == principal_id,
            PrincipalRoleMembership.role_id == role.id,
        )
    )
    if membership is None:
        session.add(
            PrincipalRoleMembership(
                organization_id=organization_id,
                principal_id=principal_id,
                role_id=role.id,
                status="active",
            )
        )
    elif membership.status != "active":
        membership.status = "active"
    await session.flush()


def _load_existing_tokens(tokens_path: Path) -> dict[str, str]:
    if not tokens_path.exists():
        return {}
    try:
        raw = json.loads(tokens_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    principals = raw.get("principals")
    if not isinstance(principals, dict):
        return {}
    loaded: dict[str, str] = {}
    for logical_name, entry in principals.items():
        if isinstance(entry, dict) and isinstance(entry.get("token"), str) and entry["token"]:
            loaded[logical_name] = entry["token"]
    return loaded


async def setup_principals(
    *, organization_key: str, out_dir: Path, rotate_tokens: bool = False
) -> None:
    tokens_path = out_dir / "acl_eval_tokens.json"
    token_map_path = out_dir / "acl_eval_token_map.json"
    existing_tokens = {} if rotate_tokens else _load_existing_tokens(tokens_path)

    settings = get_settings()
    engine = create_async_engine(privileged_dsn(settings.MIGRATION_DATABASE_URL))
    principals_payload: dict[str, dict[str, object]] = {}
    token_map: dict[str, str] = {}

    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            async with session.begin():
                acl_org = await _get_org(session, organization_key)
                actor = await _ensure_principal(
                    session, organization_id=acl_org.id, key="acl-eval-author"
                )

                for logical_name, spec in CAPABILITY_MATRIX_PRINCIPALS.items():
                    principal_key = str(spec["principal_key"])
                    role_key = str(spec["role_key"])
                    acl_role_key = str(spec["acl_role_key"])
                    capabilities = tuple(spec["capabilities"])  # type: ignore[arg-type]
                    token = existing_tokens.get(logical_name) or secrets.token_urlsafe(32)

                    principal = await _ensure_principal(
                        session, organization_id=acl_org.id, key=principal_key
                    )
                    for cap in capabilities:
                        await grant_capability(
                            session,
                            organization_id=acl_org.id,
                            actor_principal_id=actor.id,
                            role_key=role_key,
                            capability_key=cap,
                            ensure_role=True,
                            assign_principal_id=principal.id,
                        )
                    await _ensure_role_membership(
                        session,
                        organization_id=acl_org.id,
                        principal_id=principal.id,
                        role_key=acl_role_key,
                    )

                    principals_payload[logical_name] = {
                        "organization_key": organization_key,
                        "principal_key": principal_key,
                        "principal_id": str(principal.id),
                        "capabilities": list(capabilities),
                        "token": token,
                    }
                    token_map[token] = str(principal.id)

                for logical_name, (
                    default_org_key,
                    principal_key,
                    capabilities,
                ) in EXISTING_ACL_PRINCIPALS.items():
                    target_org_key = (
                        organization_key
                        if default_org_key == "acl-eval-org"
                        else default_org_key
                    )
                    org = await _get_org(session, target_org_key)
                    principal = await session.scalar(
                        select(Principal).where(
                            Principal.organization_id == org.id,
                            Principal.principal_key == principal_key,
                        )
                    )
                    if principal is None:
                        raise RuntimeError(
                            f"Expected existing principal {principal_key} in {target_org_key}"
                        )
                    token = existing_tokens.get(logical_name) or secrets.token_urlsafe(32)
                    principals_payload[logical_name] = {
                        "organization_key": target_org_key,
                        "principal_key": principal_key,
                        "principal_id": str(principal.id),
                        "capabilities": list(capabilities),
                        "token": token,
                    }
                    token_map[token] = str(principal.id)
    finally:
        await engine.dispose()

    out_dir.mkdir(parents=True, exist_ok=True)
    tokens_path.write_text(
        json.dumps({"principals": principals_payload}, indent=2) + "\n",
        encoding="utf-8",
    )
    token_map_path.write_text(
        json.dumps(token_map, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"organization={organization_key} principals_ready={len(principals_payload)} "
        f"rotated={rotate_tokens} tokens_file={tokens_path} token_map_file={token_map_path}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--organization-key", default="acl-eval-ft-org")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument(
        "--rotate-tokens",
        action="store_true",
        help="Regenerate all random tokens instead of reusing existing ones.",
    )
    args = parser.parse_args()
    asyncio.run(
        setup_principals(
            organization_key=args.organization_key,
            out_dir=args.out_dir,
            rotate_tokens=args.rotate_tokens,
        )
    )


if __name__ == "__main__":
    main()
