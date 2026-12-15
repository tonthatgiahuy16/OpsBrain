"""Restore an OpsBrain PostgreSQL backup into an isolated database and verify ACL/RLS."""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import urlparse

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from src.config import get_settings


def _parse_pg_url(url: str) -> dict[str, str]:
    normalized = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    parsed = urlparse(normalized)
    if not parsed.hostname or not parsed.path:
        raise ValueError("Invalid PostgreSQL URL")
    return {
        "host": parsed.hostname,
        "port": str(parsed.port or 5432),
        "user": parsed.username or "opsbrain_owner",
        "password": parsed.password or "",
        "database": parsed.path.lstrip("/"),
    }


_TRANSACTION_TIMEOUT_RE = re.compile(r"(?m)^SET transaction_timeout = \d+;\r?\n")
_VALID_DB_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")


def validate_target_db_name(target_db: str) -> str:
    """Validate isolated target DB name to prevent SQL identifier injection."""
    if not _VALID_DB_NAME_RE.fullmatch(target_db):
        raise ValueError(
            "Invalid target database name; expected lowercase identifier matching ^[a-z][a-z0-9_]{0,62}$."
        )
    if target_db in {"opsbrain", "postgres"}:
        raise ValueError("Refusing to restore into primary database; use an isolated target DB.")
    return target_db


def _quote_ident(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _run_psql(pg: dict[str, str], database: str, sql: str, container: str | None) -> None:
    psql_bin = shutil.which("psql")
    env = os.environ.copy()
    if pg["password"]:
        env["PGPASSWORD"] = pg["password"]
    if psql_bin and not container:
        subprocess.run(
            [psql_bin, "-h", pg["host"], "-p", pg["port"], "-U", pg["user"], "-d", database, "-v", "ON_ERROR_STOP=1", "-c", sql],
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
    else:
        ctr = container or "opsbrain-postgres"
        subprocess.run(
            ["docker", "exec", "-i", "-e", "PGPASSWORD", ctr, "psql", "-U", pg["user"], "-d", database, "-v", "ON_ERROR_STOP=1", "-c", sql],
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )


def _sanitize_restore_sql(sql_text: str) -> str:
    """Strip PG 17+ transaction_timeout setting when restoring onto PG 16."""
    return _TRANSACTION_TIMEOUT_RE.sub("", sql_text)


def _restore_dump(pg: dict[str, str], target_db: str, dump_path: Path, container: str | None) -> None:
    pg_restore_bin = shutil.which("pg_restore")
    psql_bin = shutil.which("psql")
    env = os.environ.copy()
    if pg["password"]:
        env["PGPASSWORD"] = pg["password"]
    if pg_restore_bin and psql_bin and not container:
        sql_proc = subprocess.run(
            [
                pg_restore_bin,
                "--no-owner",
                "-f",
                "-",
                str(dump_path),
            ],
            env=env,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        sanitized_sql = _sanitize_restore_sql(sql_proc.stdout)
        subprocess.run(
            [
                psql_bin,
                "-h",
                pg["host"],
                "-p",
                pg["port"],
                "-U",
                pg["user"],
                "-d",
                target_db,
                "-v",
                "ON_ERROR_STOP=1",
            ],
            input=sanitized_sql,
            env=env,
            check=True,
            text=True,
            encoding="utf-8",
            stdout=subprocess.DEVNULL,
        )
    else:
        ctr = container or "opsbrain-postgres"
        with dump_path.open("rb") as fh:
            subprocess.run(
                [
                    "docker",
                    "exec",
                    "-i",
                    "-e",
                    "PGPASSWORD",
                    ctr,
                    "pg_restore",
                    "-U",
                    pg["user"],
                    "-d",
                    target_db,
                    "--no-owner",
                ],
                env=env,
                stdin=fh,
                check=True,
            )


async def verify_restored_database(owner_url: str, target_db: str) -> dict[str, object]:
    """Verify table counts, RLS enforcement flags, and restricted ACL isolation."""
    pg = _parse_pg_url(owner_url)
    target_url = f"postgresql+asyncpg://{pg['user']}:{pg['password']}@{pg['host']}:{pg['port']}/{target_db}"
    engine = create_async_engine(target_url)
    try:
        async with engine.begin() as conn:
            counts = {}
            for table in ("organizations", "documents", "document_versions", "derived_sets", "chunks", "audit_events"):
                counts[table] = await conn.scalar(text(f"SELECT COUNT(*) FROM {table}"))

            rls_rows = (
                await conn.execute(
                    text(
                        "SELECT relname, relrowsecurity FROM pg_class "
                        "WHERE relname IN ('documents', 'document_versions', 'chunks', 'audit_events') "
                        "ORDER BY relname"
                    )
                )
            ).all()
            rls_status = {row[0]: bool(row[1]) for row in rls_rows}

            # Verify restricted document_versions cannot be read when querying as opsbrain_app without org/principal grants
            await conn.execute(text("SET LOCAL ROLE opsbrain_app"))
            app_visible = await conn.scalar(
                text("SELECT COUNT(*) FROM document_versions WHERE access_scope = 'restricted'")
            )
    finally:
        await engine.dispose()

    return {
        "target_db": target_db,
        "counts": counts,
        "rls_enabled": rls_status,
        "restricted_visible_without_rls_context": int(app_visible or 0),
    }


def _database_exists(pg: dict[str, str], target_db: str, container: str | None) -> bool:
    escaped_name = target_db.replace("'", "''")
    sql = f"SELECT 1 FROM pg_database WHERE datname = '{escaped_name}';"
    psql_bin = shutil.which("psql")
    env = os.environ.copy()
    if pg["password"]:
        env["PGPASSWORD"] = pg["password"]
    if psql_bin and not container:
        proc = subprocess.run(
            [psql_bin, "-h", pg["host"], "-p", pg["port"], "-U", pg["user"], "-d", "postgres", "-tAc", sql],
            env=env,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        return proc.stdout.strip() == "1"
    ctr = container or "opsbrain-postgres"
    proc = subprocess.run(
        ["docker", "exec", "-i", "-e", "PGPASSWORD", ctr, "psql", "-U", pg["user"], "-d", "postgres", "-tAc", sql],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.stdout.strip() == "1"


def assert_verification_passed(verification: dict[str, object]) -> None:
    """Fail loudly if RLS flags, restricted isolation, or restored counts fail checks."""
    rls_enabled = verification["rls_enabled"]
    required_rls = ("audit_events", "chunks", "document_versions", "documents")
    if not isinstance(rls_enabled, dict) or any(not rls_enabled.get(tbl) for tbl in required_rls):
        raise RuntimeError(f"Restore verification failed: RLS disabled on {rls_enabled}")
    restricted_visible = int(verification["restricted_visible_without_rls_context"])
    if restricted_visible != 0:
        raise RuntimeError(
            f"Restore verification failed: {restricted_visible} restricted rows visible without RLS context"
        )
    counts = verification["counts"]
    if not isinstance(counts, dict) or int(counts.get("organizations", 0)) < 1 or int(counts.get("documents", 0)) < 1:
        raise RuntimeError(f"Restore verification failed: unexpected empty restore counts {counts}")


def main() -> None:
    os.environ.pop("DATABASE_URL", None)
    os.environ.pop("MIGRATION_DATABASE_URL", None)
    settings = get_settings()

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dump", type=Path, required=True)
    parser.add_argument("--target-db", required=True, help="Isolated new target database name.")
    parser.add_argument("--admin-url", default=settings.MIGRATION_DATABASE_URL)
    parser.add_argument("--container", default=None)
    parser.add_argument("--drop-after-verify", action="store_true")
    args = parser.parse_args()

    if not args.dump.exists():
        raise FileNotFoundError(f"Backup file not found: {args.dump}")
    target_db = validate_target_db_name(args.target_db)
    quoted_db = _quote_ident(target_db)

    pg = _parse_pg_url(args.admin_url)
    if _database_exists(pg, target_db, args.container):
        raise ValueError(
            f"Refusing to overwrite existing database '{target_db}'; choose a fresh target DB name."
        )

    _run_psql(pg, "postgres", f"CREATE DATABASE {quoted_db};", args.container)
    try:
        _run_psql(pg, target_db, "CREATE EXTENSION IF NOT EXISTS vector;", args.container)
        _restore_dump(pg, target_db, args.dump, args.container)
        verification = asyncio.run(verify_restored_database(args.admin_url, target_db))
        assert_verification_passed(verification)
    finally:
        if args.drop_after_verify:
            _run_psql(pg, "postgres", f"DROP DATABASE IF EXISTS {quoted_db} WITH (FORCE);", args.container)

    print(
        f"restore_verified target_db={verification['target_db']} "
        f"counts={verification['counts']} rls={verification['rls_enabled']} "
        f"restricted_without_ctx={verification['restricted_visible_without_rls_context']}"
    )


if __name__ == "__main__":
    main()
