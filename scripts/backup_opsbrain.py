"""Create a PostgreSQL backup (.dump) for OpsBrain outside Git-tracked paths."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
from urllib.parse import urlparse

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


def run_backup(
    *,
    database_url: str,
    output_path: Path,
    container_name: str | None = None,
) -> dict[str, object]:
    """Run pg_dump (local binary or docker exec) and write a custom-format dump."""
    pg = _parse_pg_url(database_url)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    pg_dump_bin = shutil.which("pg_dump")
    env = os.environ.copy()
    if pg["password"]:
        env["PGPASSWORD"] = pg["password"]

    if pg_dump_bin and not container_name:
        cmd = [
            pg_dump_bin,
            "-h",
            pg["host"],
            "-p",
            pg["port"],
            "-U",
            pg["user"],
            "-Fc",
            "-f",
            str(output_path),
            pg["database"],
        ]
        subprocess.run(cmd, env=env, check=True)
    else:
        container = container_name or "opsbrain-postgres"
        cmd = [
            "docker",
            "exec",
            "-e",
            "PGPASSWORD",
            container,
            "pg_dump",
            "-U",
            pg["user"],
            "-Fc",
            pg["database"],
        ]
        with output_path.open("wb") as fh:
            subprocess.run(cmd, env=env, stdout=fh, check=True)

    digest = sha256(output_path.read_bytes()).hexdigest()
    return {
        "database": pg["database"],
        "output_path": str(output_path),
        "size_bytes": output_path.stat().st_size,
        "sha256": digest,
    }


def main() -> None:
    os.environ.pop("DATABASE_URL", None)
    os.environ.pop("MIGRATION_DATABASE_URL", None)
    settings = get_settings()
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    default_out = Path("data/local/backups") / f"opsbrain_{ts}.dump"

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=settings.MIGRATION_DATABASE_URL)
    parser.add_argument("--output", type=Path, default=default_out)
    parser.add_argument(
        "--container",
        default=None,
        help="Optional Postgres container name when pg_dump is not installed on host.",
    )
    args = parser.parse_args()

    result = run_backup(
        database_url=args.database_url,
        output_path=args.output,
        container_name=args.container,
    )
    print(
        f"backup_ok database={result['database']} size_bytes={result['size_bytes']} "
        f"sha256={result['sha256']} output={result['output_path']}"
    )


if __name__ == "__main__":
    main()
