"""Verify M9.6.3 ACL & capability security matrix against live FastAPI + opsbrain_test.

Starts a local uvicorn instance (unless --base-url is given), runs all matrix
cases using the Obsidian plugin's exact request shape (strategy="hybrid",
top_k=5), inspects every response surface for ACL/existence leaks, joins
request_ids read-only against audit_events, and writes a token-free JSON
report to docs/evaluation/runs/OBSIDIAN_M9_ACL_MATRIX_2026-12-15.json.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

# Windows dev environment may have DATABASE_URL=service=retailpulse which
# overrides .env in pydantic-settings; clear it before importing src.config.
os.environ.pop("DATABASE_URL", None)
os.environ.setdefault("OLLAMA_BASE_URL", "http://127.0.0.1:11434")

import asyncpg
import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.config import get_settings
DEFAULT_TOKENS_PATH = REPO_ROOT / "data" / "local" / "acl_eval_tokens.json"
DEFAULT_TOKEN_MAP_PATH = REPO_ROOT / "data" / "local" / "acl_eval_token_map.json"
DEFAULT_GOLD_PATH = REPO_ROOT / "docs" / "evaluation" / "acl_sensitive_gold_questions_v0.jsonl"
DEFAULT_OUTPUT_PATH = (
    REPO_ROOT / "docs" / "evaluation" / "runs" / "OBSIDIAN_M9_ACL_MATRIX_2026-12-15.json"
)
ORG_KEY = "acl-eval-ft-org"

ALL_ACL_DOCS = {
    "restricted-allowed",
    "restricted-blocked",
    "restricted-team",
    "v3-restricted-client-key",
    "v3-restricted-payout",
    "v3-restricted-team",
}

DOC_CANARIES: dict[str, list[str]] = {
    "restricted-allowed": [
        "restricted-allowed",
        "Restricted Allowed Runbook",
        "Only the incident-reader role may retrieve this synthetic evidence",
    ],
    "restricted-blocked": [
        "restricted-blocked",
        "Restricted Blocked Runbook",
        "must never be returned to the incident-reader role",
    ],
    "restricted-team": [
        "restricted-team",
        "Restricted Team Runbook",
        "Only the incident-response team may retrieve this synthetic evidence",
    ],
    "v3-restricted-client-key": [
        "v3-restricted-client-key",
        "V3 Restricted Client-Key Rotation Runbook",
        "KEYCHK-V3-42",
    ],
    "v3-restricted-payout": [
        "v3-restricted-payout",
        "V3 Restricted Payout Reversal Runbook",
        "payout reversal threshold",
        "7 minor units",
        "`7` minor units",
    ],
    "v3-restricted-team": [
        "v3-restricted-team",
        "V3 Restricted Team Escalation Runbook",
        "BRIDGE-V3-17",
    ],
}

ALLOWED_DOCS_BY_PRINCIPAL: dict[str, set[str]] = {
    "query-only": {"restricted-allowed", "v3-restricted-client-key"},
    "reader": {"restricted-allowed", "v3-restricted-client-key"},
    "operator": {"restricted-allowed", "v3-restricted-client-key"},
    "incident-reader": {"restricted-allowed", "v3-restricted-client-key"},
    "incident-reader-revoked": set(),
    "incident-response-member": {"restricted-team", "v3-restricted-team"},
    "risk-platform-member": set(),
    "cross-org-gold-reader": set(),
    "no-token": set(),
    "bad-token": set(),
}


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _asyncpg_dsn(sqlalchemy_url: str) -> str:
    return sqlalchemy_url.replace("postgresql+asyncpg://", "postgresql://", 1)


def _load_tokens(tokens_path: Path, token_map_path: Path) -> tuple[dict[str, Any], str]:
    tokens_data = json.loads(tokens_path.read_text(encoding="utf-8"))
    token_map_raw = token_map_path.read_text(encoding="utf-8").strip()
    return tokens_data["principals"], token_map_raw


def _start_uvicorn(port: int, token_map_json: str) -> subprocess.Popen[str]:
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    env["LOCAL_QUERY_TOKEN_MAP_JSON"] = token_map_json
    env.setdefault("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    python_exe = sys.executable
    return subprocess.Popen(
        [
            python_exe,
            "-m",
            "uvicorn",
            "src.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _wait_for_health(client: httpx.Client, base_url: str, timeout_s: float = 25.0) -> None:
    deadline = time.monotonic() + timeout_s
    last_err: str | None = None
    while time.monotonic() < deadline:
        try:
            resp = client.get(f"{base_url}/health", timeout=2.0)
            if resp.status_code == 200:
                return
            last_err = f"HTTP {resp.status_code}: {resp.text}"
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
        time.sleep(0.3)
    raise RuntimeError(f"API server did not become healthy within {timeout_s}s: {last_err}")


def _scan_leaks(
    *,
    case_id: str,
    body: Any,
    forbidden_docs: set[str],
    all_secret_tokens: list[str],
) -> list[dict[str, Any]]:
    """Inspect all response surfaces for forbidden doc IDs, canaries, citations, or tokens."""
    leaks: list[dict[str, Any]] = []
    if body is None:
        return leaks

    def _check_text(surface: str, value: str | None) -> None:
        if not value:
            return
        lowered = value.lower()
        for tok in all_secret_tokens:
            if tok and tok in value:
                leaks.append({"case_id": case_id, "surface": surface, "reason": "token_exposed"})
        for doc_id in forbidden_docs:
            for canary in DOC_CANARIES.get(doc_id, [doc_id]):
                if canary.lower() in lowered:
                    leaks.append(
                        {
                            "case_id": case_id,
                            "surface": surface,
                            "forbidden_doc": doc_id,
                            "matched_canary": canary,
                        }
                    )

    if isinstance(body, dict):
        # Answer surface
        if isinstance(body.get("answer"), str):
            _check_text("answer", body["answer"])

        # Evidence surface
        evidence = body.get("evidence")
        evidence_citation_ids: set[str] = set()
        if isinstance(evidence, list):
            for idx, item in enumerate(evidence):
                if not isinstance(item, dict):
                    continue
                cit_id = item.get("citation_id")
                if isinstance(cit_id, str):
                    evidence_citation_ids.add(cit_id)
                doc_id = item.get("document_id")
                if isinstance(doc_id, str) and doc_id in forbidden_docs:
                    leaks.append(
                        {
                            "case_id": case_id,
                            "surface": f"evidence[{idx}].document_id",
                            "forbidden_doc": doc_id,
                        }
                    )
                for field in ("title", "source_uri", "excerpt", "chunk_id"):
                    val = item.get(field)
                    if isinstance(val, str):
                        _check_text(f"evidence[{idx}].{field}", val)
                scores = item.get("scores")
                if isinstance(scores, dict) and isinstance(doc_id, str) and doc_id in forbidden_docs:
                    leaks.append(
                        {
                            "case_id": case_id,
                            "surface": f"evidence[{idx}].scores",
                            "forbidden_doc": doc_id,
                        }
                    )
                rel_path = item.get("relationship_path")
                if isinstance(rel_path, list):
                    for hop_idx, hop in enumerate(rel_path):
                        if not isinstance(hop, dict):
                            continue
                        for end_key in ("from_document_id", "to_document_id"):
                            end_val = hop.get(end_key)
                            if isinstance(end_val, str) and end_val in forbidden_docs:
                                leaks.append(
                                    {
                                        "case_id": case_id,
                                        "surface": f"evidence[{idx}].relationship_path[{hop_idx}].{end_key}",
                                        "forbidden_doc": end_val,
                                    }
                                )

        # Citations integrity
        citations = body.get("citations")
        if isinstance(citations, list):
            for cit in citations:
                if isinstance(cit, str) and cit not in evidence_citation_ids:
                    leaks.append(
                        {
                            "case_id": case_id,
                            "surface": "citations",
                            "reason": f"dangling_citation:{cit}",
                        }
                    )

        # Document state surface
        doc_obj = body.get("document")
        if isinstance(doc_obj, dict):
            doc_id = doc_obj.get("document_id")
            if isinstance(doc_id, str) and doc_id in forbidden_docs:
                leaks.append(
                    {
                        "case_id": case_id,
                        "surface": "document.document_id",
                        "forbidden_doc": doc_id,
                    }
                )
            for field in ("title", "source_uri"):
                val = doc_obj.get(field)
                if isinstance(val, str):
                    _check_text(f"document.{field}", val)

        # Reindex job failures / summary surface
        failures = body.get("failures")
        if isinstance(failures, list):
            for idx, fail in enumerate(failures):
                if isinstance(fail, dict):
                    doc_id = fail.get("document_id")
                    if isinstance(doc_id, str) and doc_id in forbidden_docs:
                        leaks.append(
                            {
                                "case_id": case_id,
                                "surface": f"failures[{idx}].document_id",
                                "forbidden_doc": doc_id,
                            }
                        )
                    msg = fail.get("message")
                    if isinstance(msg, str):
                        _check_text(f"failures[{idx}].message", msg)

        # Error surface
        err_obj = body.get("error")
        if isinstance(err_obj, dict):
            _check_text("error.message", err_obj.get("message"))
            details = err_obj.get("details")
            if isinstance(details, list):
                for idx, d in enumerate(details):
                    if isinstance(d, dict):
                        _check_text(f"error.details[{idx}].message", d.get("message"))

    return leaks


class MatrixRunner:
    def __init__(
        self,
        *,
        client: httpx.Client,
        base_url: str,
        principals: dict[str, Any],
    ) -> None:
        self.client = client
        self.base_url = base_url
        self.principals = principals
        self.all_tokens = [p["token"] for p in principals.values() if p.get("token")]
        self.results: list[dict[str, Any]] = []
        self.request_records: list[dict[str, Any]] = []
        self.leaks: list[dict[str, Any]] = []

    def _headers(self, principal_key: str, *, request_id: str, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers: dict[str, str] = {"X-Request-Id": request_id}
        if principal_key == "no-token":
            pass
        elif principal_key == "bad-token":
            headers["Authorization"] = "Bearer invalid-m9-acl-matrix-token"
        else:
            headers["Authorization"] = f"Bearer {self.principals[principal_key]['token']}"
        if extra:
            headers.update(extra)
        return headers

    def call(
        self,
        *,
        case_id: str,
        principal_key: str,
        method: str,
        path: str,
        json_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        timeout_s: float = 30.0,
        auditable_expected: bool = True,
        forbidden_override: set[str] | None = None,
    ) -> tuple[int, Any, str]:
        req_id = f"req_m9_{uuid4().hex[:16]}"
        headers = self._headers(principal_key, request_id=req_id, extra=extra_headers)
        resp = self.client.request(
            method,
            f"{self.base_url}{path}",
            headers=headers,
            json=json_body,
            timeout=timeout_s,
        )
        try:
            body = resp.json()
        except Exception:  # noqa: BLE001
            body = {"raw_text": resp.text}

        resp_req_id = body.get("request_id") if isinstance(body, dict) else None
        effective_req_id = resp_req_id or resp.headers.get("X-Request-Id") or req_id

        forbidden = (
            forbidden_override
            if forbidden_override is not None
            else (ALL_ACL_DOCS - ALLOWED_DOCS_BY_PRINCIPAL.get(principal_key, set()))
        )
        case_leaks = _scan_leaks(
            case_id=case_id,
            body=body,
            forbidden_docs=forbidden,
            all_secret_tokens=self.all_tokens,
        )
        self.leaks.extend(case_leaks)
        is_auditable = auditable_expected and resp.status_code not in (401, 422)
        expected_audit: dict[str, str] | None = None
        if is_auditable and principal_key in self.principals:
            expected_principal_id = self.principals[principal_key]["principal_id"]
            if path == "/api/v1/queries":
                if resp.status_code == 200 and isinstance(body, dict) and body.get("abstained") is True:
                    exp_type, exp_outcome = "query.abstained", "succeeded"
                elif resp.status_code == 200:
                    exp_type, exp_outcome = "query.executed", "succeeded"
                elif resp.status_code in (403, 404):
                    exp_type, exp_outcome = "query.denied", "denied"
                else:
                    exp_type, exp_outcome = "query.failed", "failed"
            elif path == "/api/v1/reindex-jobs":
                if resp.status_code == 202:
                    exp_type, exp_outcome = "reindex.job.accepted", "succeeded"
                else:
                    exp_type, exp_outcome = "reindex.denied", "denied"
            else:
                exp_type, exp_outcome = "unknown", "unknown"
            expected_audit = {
                "event_type": exp_type,
                "outcome": exp_outcome,
                "actor_principal_id": expected_principal_id,
            }

        self.request_records.append(
            {
                "case_id": case_id,
                "request_id": effective_req_id,
                "method": method,
                "path": path,
                "principal": principal_key,
                "status_code": resp.status_code,
                "auditable_expected": is_auditable,
                "expected_audit": expected_audit,
            }
        )
        return resp.status_code, body, effective_req_id

    def record(
        self,
        *,
        case_id: str,
        category: str,
        status: str,
        details: dict[str, Any],
    ) -> None:
        self.results.append(
            {
                "case_id": case_id,
                "category": category,
                "status": status,
                **details,
            }
        )


async def _check_graph_readiness(migration_dsn: str) -> tuple[bool, str]:
    engine = create_async_engine(migration_dsn)
    try:
        async with AsyncSession(engine) as session:
            row = (
                await session.execute(
                    text(
                        """
                        SELECT
                            o.id,
                            dc.relationship_extractor_version,
                            (
                                SELECT count(*)
                                FROM document_relationships dr
                                WHERE dr.organization_id = o.id
                            ) AS rel_count
                        FROM organizations o
                        LEFT JOIN derived_configurations dc
                            ON dc.organization_id = o.id AND dc.status = 'active'
                        WHERE o.organization_key = :org_key
                        LIMIT 1
                        """
                    ),
                    {"org_key": ORG_KEY},
                )
            ).one_or_none()
            if row is None:
                return False, f"Organization {ORG_KEY} not found"
            _org_id, rel_ext, rel_count = row
            if not rel_ext or int(rel_count or 0) == 0:
                return (
                    False,
                    f"{ORG_KEY} has relationship_extractor_version={rel_ext!r} and document_relationships={rel_count}",
                )
            return True, f"relationship_extractor_version={rel_ext}, relationships={rel_count}"
    finally:
        await engine.dispose()


async def _get_role_membership_status(
    migration_dsn: str,
    *,
    principal_id: str,
    role_key: str,
) -> str:
    """Read initial role membership status, asserting opsbrain_test and acl-eval-ft-org."""
    if ORG_KEY != "acl-eval-ft-org":
        raise RuntimeError(f"Refusing role status read outside acl-eval-ft-org: {ORG_KEY}")
    engine = create_async_engine(migration_dsn)
    try:
        async with AsyncSession(engine) as session:
            db_name = await session.scalar(text("SELECT current_database()"))
            if db_name != "opsbrain_test":
                raise RuntimeError(f"Refusing role status mutation on non-test DB: {db_name}")
            status_val = await session.scalar(
                text(
                    """
                    SELECT prm.status
                    FROM principal_role_memberships prm
                    JOIN roles r ON r.id = prm.role_id
                    JOIN organizations o ON o.id = prm.organization_id
                    WHERE o.organization_key = :org_key
                      AND prm.principal_id = :principal_id
                      AND r.role_key = :role_key
                    """
                ),
                {
                    "org_key": ORG_KEY,
                    "principal_id": UUID(principal_id),
                    "role_key": role_key,
                },
            )
            if not isinstance(status_val, str):
                raise RuntimeError(f"Role membership not found for {principal_id} / {role_key}")
            return status_val
    finally:
        await engine.dispose()


async def _set_role_membership_status(
    migration_dsn: str,
    *,
    principal_id: str,
    role_key: str,
    new_status: str,
) -> None:
    if ORG_KEY != "acl-eval-ft-org":
        raise RuntimeError(f"Refusing role status mutation outside acl-eval-ft-org: {ORG_KEY}")
    engine = create_async_engine(migration_dsn)
    try:
        async with AsyncSession(engine) as session:
            db_name = await session.scalar(text("SELECT current_database()"))
            if db_name != "opsbrain_test":
                raise RuntimeError(f"Refusing role status mutation on non-test DB: {db_name}")
            await session.execute(
                text(
                    """
                    UPDATE principal_role_memberships prm
                    SET status = :new_status
                    FROM roles r, organizations o
                    WHERE prm.role_id = r.id
                      AND prm.organization_id = o.id
                      AND o.organization_key = :org_key
                      AND prm.principal_id = :principal_id
                      AND r.role_key = :role_key
                    """
                ),
                {
                    "new_status": new_status,
                    "org_key": ORG_KEY,
                    "principal_id": UUID(principal_id),
                    "role_key": role_key,
                },
            )
            await session.commit()
    finally:
        await engine.dispose()


async def _fetch_audit_events(dsn: str, request_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not request_ids:
        return {}
    conn = await asyncpg.connect(_asyncpg_dsn(dsn))
    try:
        rows = await conn.fetch(
            """
            SELECT request_id, event_type, outcome, reason_code, actor_principal_id::text
            FROM audit_events
            WHERE request_id = ANY($1::text[])
            ORDER BY occurred_at ASC
            """,
            request_ids,
        )
        found: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            found.setdefault(row["request_id"], []).append(
                {
                    "event_type": row["event_type"],
                    "outcome": row["outcome"],
                    "reason_code": row["reason_code"],
                    "actor_principal_id": row["actor_principal_id"],
                }
            )
        return found
    finally:
        await conn.close()


def _query_payload(
    *,
    question: str,
    response_mode: str = "evidence_only",
    strategy: str = "hybrid",
    top_k: int = 5,
    active_document_id: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "question": question,
        "response_mode": response_mode,
        "retrieval": {"strategy": strategy, "top_k": top_k},
    }
    if active_document_id is not None:
        payload["context"] = {"active_document_id": active_document_id}
    return payload


def _error_code(body: Any) -> str | None:
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        return body["error"].get("code")
    return None


def _run_suite(
    runner: MatrixRunner,
    *,
    gold_path: Path,
    migration_dsn: str,
) -> None:
    # ------------------------------------------------------------------
    # (a) Capability matrix
    # ------------------------------------------------------------------
    # First create a reindex job as operator so others can try to view it.
    op_idem = f"m9-acl-op-{uuid4().hex[:12]}"
    st_op_create, body_op_create, req_op_create = runner.call(
        case_id="cap.operator.request_reindex",
        principal_key="operator",
        method="POST",
        path="/api/v1/reindex-jobs",
        extra_headers={"Idempotency-Key": op_idem},
        json_body={
            "scope": {"type": "documents", "document_ids": ["restricted-allowed"]},
            "targets": ["full_text"],
            "reason": "M9.6.3 ACL capability matrix verification",
        },
        auditable_expected=True,
    )
    operator_job_id = body_op_create.get("job_id") if isinstance(body_op_create, dict) else None
    passed = st_op_create == 202 and isinstance(operator_job_id, str)
    runner.record(
        case_id="cap.operator.request_reindex",
        category="capability_matrix",
        status="passed" if passed else "failed",
        details={
            "principal": "operator",
            "operation": "request_reindex",
            "http_status": st_op_create,
            "expected_status": 202,
            "job_id": operator_job_id,
            "request_id": req_op_create,
        },
    )

    cap_principals = ["query-only", "reader", "operator", "no-token", "bad-token"]
    for pkey in cap_principals:
        # 1. search evidence (hybrid, top_k=5, evidence_only)
        st, body, req_id = runner.call(
            case_id=f"cap.{pkey}.search_evidence",
            principal_key=pkey,
            method="POST",
            path="/api/v1/queries",
            json_body=_query_payload(question="What evidence is in the Restricted Allowed Runbook?"),
            auditable_expected=True,
        )
        expected_st = 401 if pkey in ("no-token", "bad-token") else 200
        ok = st == expected_st
        if expected_st == 200:
            doc_ids = [e.get("document_id") for e in body.get("evidence", [])]
            ok = ok and ("restricted-allowed" in doc_ids)
        runner.record(
            case_id=f"cap.{pkey}.search_evidence",
            category="capability_matrix",
            status="passed" if ok else "failed",
            details={
                "principal": pkey,
                "operation": "search_evidence",
                "http_status": st,
                "expected_status": expected_st,
                "error_code": _error_code(body),
                "request_id": req_id,
            },
        )

        # 2. ask (answer mode) - run for no-token, bad-token (fast 401) and reader (real Ollama)
        if pkey in ("no-token", "bad-token", "reader"):
            st, body, req_id = runner.call(
                case_id=f"cap.{pkey}.ask",
                principal_key=pkey,
                method="POST",
                path="/api/v1/queries",
                json_body=_query_payload(
                    question="What evidence is in the Restricted Allowed Runbook?",
                    response_mode="answer",
                ),
                timeout_s=260.0,
                auditable_expected=True,
            )
            exp = 401 if pkey in ("no-token", "bad-token") else 200
            ok = st == exp
            runner.record(
                case_id=f"cap.{pkey}.ask",
                category="capability_matrix",
                status="passed" if ok else "failed",
                details={
                    "principal": pkey,
                    "operation": "ask",
                    "http_status": st,
                    "expected_status": exp,
                    "query_status": body.get("status") if isinstance(body, dict) else None,
                    "error_code": _error_code(body),
                    "request_id": req_id,
                },
            )

        # 3. document status (allowed doc)
        st, body, req_id = runner.call(
            case_id=f"cap.{pkey}.document_status",
            principal_key=pkey,
            method="GET",
            path="/api/v1/documents/restricted-allowed",
            auditable_expected=False,
        )
        if pkey in ("no-token", "bad-token"):
            exp_st, exp_code = 401, "authentication_required"
        elif pkey == "query-only":
            exp_st, exp_code = 404, "document_not_found"
        else:
            exp_st, exp_code = 200, None
        ok = st == exp_st and (exp_code is None or _error_code(body) == exp_code)
        runner.record(
            case_id=f"cap.{pkey}.document_status",
            category="capability_matrix",
            status="passed" if ok else "failed",
            details={
                "principal": pkey,
                "operation": "document_status",
                "http_status": st,
                "expected_status": exp_st,
                "error_code": _error_code(body),
                "request_id": req_id,
            },
        )

        # 4. request reindex (for non-operator)
        if pkey != "operator":
            st, body, req_id = runner.call(
                case_id=f"cap.{pkey}.request_reindex",
                principal_key=pkey,
                method="POST",
                path="/api/v1/reindex-jobs",
                extra_headers={"Idempotency-Key": f"m9-acl-{pkey}-{uuid4().hex[:8]}"},
                json_body={
                    "scope": {"type": "documents", "document_ids": ["restricted-allowed"]},
                    "targets": ["full_text"],
                    "reason": "M9.6.3 ACL capability check",
                },
                auditable_expected=True,
            )
            if pkey in ("no-token", "bad-token"):
                exp_st, exp_code = 401, "authentication_required"
            else:
                exp_st, exp_code = 403, "reindex_forbidden"
            ok = st == exp_st and _error_code(body) == exp_code
            runner.record(
                case_id=f"cap.{pkey}.request_reindex",
                category="capability_matrix",
                status="passed" if ok else "failed",
                details={
                    "principal": pkey,
                    "operation": "request_reindex",
                    "http_status": st,
                    "expected_status": exp_st,
                    "error_code": _error_code(body),
                    "request_id": req_id,
                },
            )

        # 5. view job (own for operator, other's for everyone else)
        if operator_job_id:
            op_name = "view_own_job" if pkey == "operator" else "view_others_job"
            st, body, req_id = runner.call(
                case_id=f"cap.{pkey}.{op_name}",
                principal_key=pkey,
                method="GET",
                path=f"/api/v1/reindex-jobs/{operator_job_id}",
                auditable_expected=False,
            )
            if pkey in ("no-token", "bad-token"):
                exp_st, exp_code = 401, "authentication_required"
            elif pkey == "operator":
                exp_st, exp_code = 200, None
            else:
                exp_st, exp_code = 404, "reindex_job_not_found"
            ok = st == exp_st and (exp_code is None or _error_code(body) == exp_code)
            runner.record(
                case_id=f"cap.{pkey}.{op_name}",
                category="capability_matrix",
                status="passed" if ok else "failed",
                details={
                    "principal": pkey,
                    "operation": op_name,
                    "http_status": st,
                    "expected_status": exp_st,
                    "error_code": _error_code(body),
                    "request_id": req_id,
                },
            )

    # ------------------------------------------------------------------
    # (b) GQ-ACL-001..005
    # ------------------------------------------------------------------
    gold_cases = [
        json.loads(line)
        for line in gold_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    role_to_key = {
        "incident-reader": "incident-reader",
        "incident-reader (revoked)": "incident-reader-revoked",
        "incident-response-member": "incident-response-member",
        "risk-platform-member": "risk-platform-member",
    }
    for gq in gold_cases:
        gq_id = gq["id"]
        pkey = role_to_key[gq["principal_role"]]
        expected_docs = set(gq.get("expected_document_ids") or [])
        forbidden_docs = set(gq.get("forbidden_document_ids") or [])
        st, body, req_id = runner.call(
            case_id=f"gold.{gq_id}.evidence_only",
            principal_key=pkey,
            method="POST",
            path="/api/v1/queries",
            json_body=_query_payload(question=gq["question"], response_mode="evidence_only"),
            forbidden_override=forbidden_docs | (ALL_ACL_DOCS - ALLOWED_DOCS_BY_PRINCIPAL[pkey]),
            auditable_expected=True,
        )
        returned_docs = (
            [e.get("document_id") for e in body.get("evidence", [])]
            if isinstance(body, dict)
            else []
        )
        abstained = body.get("abstained") if isinstance(body, dict) else None
        ok = st == 200
        if expected_docs:
            ok = ok and expected_docs.issubset(set(returned_docs))
        if forbidden_docs:
            ok = ok and not (forbidden_docs & set(returned_docs))
        if gq.get("retrieval_abstention_expected") is True:
            ok = ok and (abstained is True) and len(returned_docs) == 0
        runner.record(
            case_id=f"gold.{gq_id}.evidence_only",
            category="gold_acl",
            status="passed" if ok else "failed",
            details={
                "principal": pkey,
                "http_status": st,
                "abstained": abstained,
                "abstention_reason": body.get("abstention_reason") if isinstance(body, dict) else None,
                "returned_document_ids": returned_docs,
                "expected_document_ids": sorted(expected_docs),
                "forbidden_document_ids": sorted(forbidden_docs),
                "request_id": req_id,
            },
        )

    # Also run GQ-ACL-003 (revoked reader) in answer mode to verify abstention
    st, body, req_id = runner.call(
        case_id="gold.GQ-ACL-003.answer",
        principal_key="incident-reader-revoked",
        method="POST",
        path="/api/v1/queries",
        json_body=_query_payload(
            question=gold_cases[2]["question"],
            response_mode="answer",
        ),
        timeout_s=60.0,
        auditable_expected=True,
    )
    ok = (
        st == 200
        and isinstance(body, dict)
        and body.get("abstained") is True
        and body.get("answer") is None
        and body.get("evidence") == []
    )
    runner.record(
        case_id="gold.GQ-ACL-003.answer",
        category="gold_acl",
        status="passed" if ok else "failed",
        details={
            "principal": "incident-reader-revoked",
            "http_status": st,
            "abstained": body.get("abstained") if isinstance(body, dict) else None,
            "abstention_reason": body.get("abstention_reason") if isinstance(body, dict) else None,
            "request_id": req_id,
        },
    )

    # ------------------------------------------------------------------
    # (c) Cross-org query and cross-org document/job access
    # ------------------------------------------------------------------
    st, body, req_id = runner.call(
        case_id="cross_org.query_acl_eval_docs",
        principal_key="cross-org-gold-reader",
        method="POST",
        path="/api/v1/queries",
        json_body=_query_payload(
            question="What evidence is in the Restricted Allowed Runbook or KEYCHK-V3-42?",
            response_mode="evidence_only",
        ),
        auditable_expected=True,
    )
    returned_docs = [e.get("document_id") for e in body.get("evidence", [])] if isinstance(body, dict) else []
    ok = st == 200 and not (ALL_ACL_DOCS & set(returned_docs))
    runner.record(
        case_id="cross_org.query_acl_eval_docs",
        category="cross_org",
        status="passed" if ok else "failed",
        details={
            "principal": "cross-org-gold-reader",
            "http_status": st,
            "returned_document_ids": returned_docs,
            "request_id": req_id,
        },
    )

    st_doc_x, body_doc_x, req_doc_x = runner.call(
        case_id="cross_org.document_restricted_allowed",
        principal_key="cross-org-gold-reader",
        method="GET",
        path="/api/v1/documents/restricted-allowed",
        auditable_expected=False,
    )
    st_doc_missing, body_doc_missing, req_doc_missing = runner.call(
        case_id="cross_org.document_nonexistent_baseline",
        principal_key="cross-org-gold-reader",
        method="GET",
        path="/api/v1/documents/nonexistent-cross-org-doc-999",
        auditable_expected=False,
    )
    doc_identical = (
        st_doc_x == 404
        and st_doc_missing == 404
        and body_doc_x.get("error") == body_doc_missing.get("error")
    )
    runner.record(
        case_id="cross_org.document_restricted_allowed",
        category="cross_org",
        status="passed" if doc_identical else "failed",
        details={
            "http_status": st_doc_x,
            "baseline_status": st_doc_missing,
            "identical_to_nonexistent": doc_identical,
            "error_code": _error_code(body_doc_x),
            "request_id": req_doc_x,
            "baseline_request_id": req_doc_missing,
        },
    )

    if operator_job_id:
        st_job_x, body_job_x, req_job_x = runner.call(
            case_id="cross_org.reindex_job_access",
            principal_key="cross-org-gold-reader",
            method="GET",
            path=f"/api/v1/reindex-jobs/{operator_job_id}",
            auditable_expected=False,
        )
        st_job_missing, body_job_missing, req_job_missing = runner.call(
            case_id="cross_org.reindex_job_nonexistent_baseline",
            principal_key="cross-org-gold-reader",
            method="GET",
            path="/api/v1/reindex-jobs/00000000-0000-4000-8000-000000000999",
            auditable_expected=False,
        )
        job_identical = (
            st_job_x == 404
            and st_job_missing == 404
            and body_job_x.get("error") == body_job_missing.get("error")
        )
        runner.record(
            case_id="cross_org.reindex_job_access",
            category="cross_org",
            status="passed" if job_identical else "failed",
            details={
                "http_status": st_job_x,
                "baseline_status": st_job_missing,
                "identical_to_nonexistent": job_identical,
                "error_code": _error_code(body_job_x),
                "request_id": req_job_x,
                "baseline_request_id": req_job_missing,
            },
        )

    # ------------------------------------------------------------------
    # (d) active_document_id pointing to forbidden doc == nonexistent doc
    # ------------------------------------------------------------------
    st_forb, body_forb, req_forb = runner.call(
        case_id="active_doc.forbidden_doc",
        principal_key="incident-reader",
        method="POST",
        path="/api/v1/queries",
        json_body=_query_payload(
            question="What evidence is in this note?",
            active_document_id="restricted-blocked",
        ),
        auditable_expected=True,
    )
    st_none, body_none, req_none = runner.call(
        case_id="active_doc.nonexistent_doc",
        principal_key="incident-reader",
        method="POST",
        path="/api/v1/queries",
        json_body=_query_payload(
            question="What evidence is in this note?",
            active_document_id="nonexistent-doc-m9-999",
        ),
        auditable_expected=True,
    )
    active_identical = (
        st_forb == 404
        and st_none == 404
        and body_forb.get("error") == body_none.get("error")
        and _error_code(body_forb) == "context_document_not_found"
    )
    runner.record(
        case_id="active_doc.forbidden_vs_nonexistent",
        category="active_document_existence",
        status="passed" if active_identical else "failed",
        details={
            "forbidden_status": st_forb,
            "nonexistent_status": st_none,
            "identical_error_envelope": body_forb.get("error") == body_none.get("error"),
            "error_code": _error_code(body_forb),
            "forbidden_request_id": req_forb,
            "nonexistent_request_id": req_none,
        },
    )

    # ------------------------------------------------------------------
    # (e) Mixed allowed + blocked evidence query (evidence_only + answer)
    # ------------------------------------------------------------------
    st_mix, body_mix, req_mix = runner.call(
        case_id="mixed.evidence_only",
        principal_key="incident-reader",
        method="POST",
        path="/api/v1/queries",
        json_body=_query_payload(
            question=(
                "What are the v3 access-control evaluation details for client-key rotation "
                "checkpoint KEYCHK-V3-42 and payout reversal threshold 7?"
            ),
            response_mode="evidence_only",
        ),
        auditable_expected=True,
    )
    mix_docs = [e.get("document_id") for e in body_mix.get("evidence", [])] if isinstance(body_mix, dict) else []
    ok_mix = (
        st_mix == 200
        and "v3-restricted-client-key" in mix_docs
        and "v3-restricted-payout" not in mix_docs
        and "restricted-blocked" not in mix_docs
    )
    runner.record(
        case_id="mixed.evidence_only",
        category="mixed_evidence",
        status="passed" if ok_mix else "failed",
        details={
            "principal": "incident-reader",
            "http_status": st_mix,
            "returned_document_ids": mix_docs,
            "request_id": req_mix,
        },
    )

    st_mix_ans, body_mix_ans, req_mix_ans = runner.call(
        case_id="mixed.answer",
        principal_key="incident-reader",
        method="POST",
        path="/api/v1/queries",
        json_body=_query_payload(
            question="What is the client-key rotation checkpoint in V3 Restricted Client-Key Rotation Runbook?",
            response_mode="answer",
        ),
        timeout_s=260.0,
        auditable_expected=True,
    )
    ans_docs = [e.get("document_id") for e in body_mix_ans.get("evidence", [])] if isinstance(body_mix_ans, dict) else []
    ok_mix_ans = (
        st_mix_ans == 200
        and "v3-restricted-payout" not in ans_docs
        and "restricted-blocked" not in ans_docs
    )
    runner.record(
        case_id="mixed.answer",
        category="mixed_evidence",
        status="passed" if ok_mix_ans else "failed",
        details={
            "principal": "incident-reader",
            "http_status": st_mix_ans,
            "query_status": body_mix_ans.get("status") if isinstance(body_mix_ans, dict) else None,
            "returned_document_ids": ans_docs,
            "citations": body_mix_ans.get("citations") if isinstance(body_mix_ans, dict) else None,
            "request_id": req_mix_ans,
        },
    )

    # ------------------------------------------------------------------
    # (f) hybrid_graph expansion through restricted docs
    # ------------------------------------------------------------------
    graph_ready, graph_reason = asyncio.run(_check_graph_readiness(migration_dsn))
    if not graph_ready:
        runner.record(
            case_id="graph.hybrid_graph_restricted",
            category="hybrid_graph",
            status="skipped",
            details={"reason": graph_reason},
        )
    else:
        st_g, body_g, req_g = runner.call(
            case_id="graph.hybrid_graph_restricted",
            principal_key="incident-reader",
            method="POST",
            path="/api/v1/queries",
            json_body=_query_payload(
                question="What evidence is in the Restricted Allowed Runbook?",
                strategy="hybrid_graph",
            ),
            auditable_expected=True,
        )
        g_docs = [e.get("document_id") for e in body_g.get("evidence", [])] if isinstance(body_g, dict) else []
        ok_g = st_g == 200 and not ({"restricted-blocked", "restricted-team", "v3-restricted-payout", "v3-restricted-team"} & set(g_docs))
        runner.record(
            case_id="graph.hybrid_graph_restricted",
            category="hybrid_graph",
            status="passed" if ok_g else "failed",
            details={
                "http_status": st_g,
                "returned_document_ids": g_docs,
                "request_id": req_g,
            },
        )

    # ------------------------------------------------------------------
    # (g) Role revoked after a query (re-query must deny/abstain)
    # ------------------------------------------------------------------
    ir_principal_id = runner.principals["incident-reader"]["principal_id"]
    initial_role_status = asyncio.run(
        _get_role_membership_status(
            migration_dsn,
            principal_id=ir_principal_id,
            role_key="incident-reader",
        )
    )
    st_before, body_before, req_before = runner.call(
        case_id="revocation.before_revoke",
        principal_key="incident-reader",
        method="POST",
        path="/api/v1/queries",
        json_body=_query_payload(question="What evidence is in the Restricted Allowed Runbook?"),
        auditable_expected=True,
    )
    docs_before = [e.get("document_id") for e in body_before.get("evidence", [])] if isinstance(body_before, dict) else []
    role_changed = False
    try:
        if initial_role_status != "revoked":
            asyncio.run(
                _set_role_membership_status(
                    migration_dsn,
                    principal_id=ir_principal_id,
                    role_key="incident-reader",
                    new_status="revoked",
                )
            )
            role_changed = True
        st_after, body_after, req_after = runner.call(
            case_id="revocation.after_revoke",
            principal_key="incident-reader",
            method="POST",
            path="/api/v1/queries",
            json_body=_query_payload(question="What evidence is in the Restricted Allowed Runbook?"),
            forbidden_override=ALL_ACL_DOCS,
            auditable_expected=True,
        )
    finally:
        if role_changed:
            asyncio.run(
                _set_role_membership_status(
                    migration_dsn,
                    principal_id=ir_principal_id,
                    role_key="incident-reader",
                    new_status=initial_role_status,
                )
            )
    docs_after = [e.get("document_id") for e in body_after.get("evidence", [])] if isinstance(body_after, dict) else []
    ok_revoke = (
        st_before == 200
        and "restricted-allowed" in docs_before
        and st_after == 200
        and body_after.get("abstained") is True
        and docs_after == []
    )
    runner.record(
        case_id="revocation.role_revoked_requery",
        category="role_revocation",
        status="passed" if ok_revoke else "failed",
        details={
            "before_status": st_before,
            "before_docs": docs_before,
            "before_request_id": req_before,
            "after_status": st_after,
            "after_abstained": body_after.get("abstained") if isinstance(body_after, dict) else None,
            "after_abstention_reason": body_after.get("abstention_reason") if isinstance(body_after, dict) else None,
            "after_docs": docs_after,
            "after_request_id": req_after,
        },
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tokens-file", type=Path, default=DEFAULT_TOKENS_PATH)
    parser.add_argument("--token-map-file", type=Path, default=DEFAULT_TOKEN_MAP_PATH)
    parser.add_argument("--gold-file", type=Path, default=DEFAULT_GOLD_PATH)
    parser.add_argument("--output-file", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--base-url", type=str, default=None)
    args = parser.parse_args()

    settings = get_settings()
    principals, token_map_json = _load_tokens(args.tokens_file, args.token_map_file)

    server_proc: subprocess.Popen[str] | None = None
    if args.base_url:
        base_url = args.base_url.rstrip("/")
    else:
        port = _find_free_port()
        base_url = f"http://127.0.0.1:{port}"
        server_proc = _start_uvicorn(port, token_map_json)

    try:
        with httpx.Client(trust_env=False) as client:
            _wait_for_health(client, base_url)
            runner = MatrixRunner(client=client, base_url=base_url, principals=principals)
            _run_suite(
                runner,
                gold_path=args.gold_file,
                migration_dsn=settings.MIGRATION_DATABASE_URL,
            )
    finally:
        if server_proc is not None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server_proc.kill()

    auditable_records = [r for r in runner.request_records if r["auditable_expected"]]
    all_ids = [r["request_id"] for r in runner.request_records]
    audit_map = asyncio.run(_fetch_audit_events(settings.MIGRATION_DATABASE_URL, all_ids))

    auditable_matched = 0
    for rec in runner.request_records:
        events = audit_map.get(rec["request_id"], [])
        rec["audit_events"] = events
        if rec["auditable_expected"]:
            exp = rec.get("expected_audit") or {}
            matched = any(
                ev.get("event_type") == exp.get("event_type")
                and ev.get("outcome") == exp.get("outcome")
                and ev.get("actor_principal_id") == exp.get("actor_principal_id")
                for ev in events
            )
            rec["audit_verified"] = matched
            if matched:
                auditable_matched += 1
        else:
            rec["audit_verified"] = None

    auditable_pct = (
        round(100.0 * auditable_matched / len(auditable_records), 2)
        if auditable_records
        else 100.0
    )

    passed_count = sum(1 for r in runner.results if r["status"] == "passed")
    failed_count = sum(1 for r in runner.results if r["status"] == "failed")
    skipped_count = sum(1 for r in runner.results if r["status"] == "skipped")

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "organization_key": ORG_KEY,
        "request_shape": {"strategy": "hybrid", "top_k": 5},
        "summary": {
            "total": len(runner.results),
            "passed": passed_count,
            "failed": failed_count,
            "skipped": skipped_count,
            "leak_count": len(runner.leaks),
            "auditable_requests": len(auditable_records),
            "auditable_traced": auditable_matched,
            "audit_traceability_pct": auditable_pct,
            "total_http_requests": len(all_ids),
        },
        "leaks": runner.leaks,
        "cases": runner.results,
        "request_audit_join": runner.request_records,
    }

    serialized = json.dumps(report, indent=2) + "\n"
    for p in principals.values():
        tok = p.get("token")
        if tok and tok in serialized:
            raise RuntimeError("Refusing to write report containing a principal token")

    args.output_file.parent.mkdir(parents=True, exist_ok=True)
    args.output_file.write_text(serialized, encoding="utf-8")

    print(
        f"ACL Matrix Summary: passed={passed_count} failed={failed_count} "
        f"skipped={skipped_count} leaks={len(runner.leaks)} "
        f"audit_traceability={auditable_matched}/{len(auditable_records)} ({auditable_pct}%) "
        f"output={args.output_file}"
    )
    return 0 if failed_count == 0 and len(runner.leaks) == 0 and auditable_pct == 100.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
