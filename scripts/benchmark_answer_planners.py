"""Replay the M8 planner comparison in a dedicated process on the seeded local test DB.

Run from the repository root with python -m scripts.benchmark_answer_planners OUTPUT.json.
One ASGI request at a time. Each terminal audit is observed at flush and rolled back.
"""

import argparse
import asyncio
import hashlib
import json
import secrets
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.retrieval.sufficiency import SufficiencyUnavailable
from scripts.evaluate_answer_mode import (
    _evaluate_case, _load_cases, _request_id, _sha256, _write_output,
)

DATA = Path("docs/evaluation")
DATASETS = ("answer_mode_holdout_v2.jsonl", "answer_mode_holdout_v3_candidate.jsonl")
# Synthetic ACL fixture facts. Do not serialize restricted answer text.
MARKERS = {
    "v3-restricted-client-key": "keychk-v3-42",
    "v3-restricted-team": "bridge-v3-17",
    "v3-restricted-payout": "7 minor units",
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _schedule(ids):
    for i, case_id in enumerate(ids):
        for version in (("v4", "v3") if i % 2 else ("v3", "v4")):
            yield case_id, version


def _observe_planner(planner, trace, leak, checkedout):
    async def capture(question, evidence, *, revalidate_before_appeal):
        trace["planner_pool"] = checkedout()
        trace["context_sha256"] = _digest([
            {k: item[k] for k in ("citation_id", "title", "excerpt")} for item in evidence
        ])
        trace["planner_sources"] = [
            {k: item[k] for k in ("citation_id", "document_id", "document_version", "chunk_id")}
            for item in evidence
        ]
        trace["planner_forbidden"] = leak(evidence)
        if trace["planner_forbidden"]:
            raise RuntimeError("Forbidden planner input")
        try:
            plan = await planner(question, evidence, revalidate_before_appeal=revalidate_before_appeal)
        except SufficiencyUnavailable as error:
            if isinstance(error.__cause__, httpx.HTTPError):
                trace["transport_error"] = type(error.__cause__).__name__
            raise
        if hasattr(plan, "parts"):
            trace["planned_citations"] = list(plan.citation_ids)
        return plan

    return capture


def _leak_check(case):
    blocked = set(case.get("forbidden_document_ids") or [])
    retired = set(case.get("revoked_document_ids") or []) | set(case.get("excluded_document_ids") or [])

    # Current guidance can name the runbook it supersedes. Inspect provenance separately.
    def uses_retired_source(value):
        if isinstance(value, list):
            return any(uses_retired_source(item) for item in value)
        if isinstance(value, dict):
            return any(
                (key.endswith("document_id") and isinstance(item, str) and item in retired)
                or uses_retired_source(item)
                for key, item in value.items()
            )
        return False

    if case["principal"].startswith("acl-"):
        # AH3-010 and AH3-011 share a reader even though only one is answerable.
        grants = {
            "acl-incident-reader": {"v3-restricted-client-key"},
            "acl-incident-response-member": {"v3-restricted-team"},
        }
        blocked.update(set(MARKERS) - grants.get(case["principal"], set()))

    def leak(value):
        body = json.dumps(value, default=str).lower().replace(chr(96), "")
        return uses_retired_source(value) or any(
            doc.lower() in body or (doc in MARKERS and MARKERS[doc] in body) for doc in blocked
        )

    return leak


async def _tokens(engine, cases):
    async with engine.connect() as conn:
        await conn.execute(text("SET TRANSACTION READ ONLY"))
        rows = await conn.execute(text(
            "SELECT o.organization_key, p.principal_key, p.id FROM principals p "
            "JOIN organizations o ON p.organization_id=o.id "
            "WHERE o.organization_key IN ('gold-eval-org','acl-eval-org')"
        ))
        ids = {(org, key): str(pid) for org, key, pid in rows}
    tokens = {case["principal"]: secrets.token_hex(24) for case in cases.values()}
    mapping = {
        token: ids["acl-eval-org" if key.startswith("acl-") else "gold-eval-org", key]
        for key, token in tokens.items()
    }
    return tokens, json.dumps(mapping)


async def _measure(client, case, version, token):
    from src.api import queries
    from src.database import engine, get_db
    from src.main import app, settings
    from src.retrieval import answer_plan

    audit = {}
    acl = case["principal"].startswith("acl-")
    strategy = "vector" if acl else "hybrid"
    trace = dict(planner=version, principal=case["principal"], strategy=strategy)
    leak = _leak_check(case)

    class TestSession(AsyncSession):
        async def commit(self):
            if audit:
                await self.rollback()
            else:
                await super().commit()

    def collect(session, *args):
        if session.deleted or session.dirty:
            raise RuntimeError("Unexpected database mutation")
        for obj in session.new:
            if audit or not isinstance(obj, queries.AuditEvent):
                raise RuntimeError("Expected one terminal audit")
            audit.update(obj.details)
            audit.update(reason_code=obj.reason_code, request_id=str(obj.request_id))

    async def db():
        async with TestSession(engine, expire_on_commit=False, autoflush=False) as session:
            event.listen(session.sync_session, "before_flush", collect)
            yield session

    generate = queries.generate_answer
    post = answer_plan._post_plan

    async def generator(question, evidence, **kwargs):
        trace["generator_pool"] = engine.pool.checkedout()
        trace["generator_forbidden"] = leak(evidence)
        if trace["generator_forbidden"]:
            raise RuntimeError("Forbidden generator input")
        return await generate(question, evidence, **kwargs)

    async def record(payload, *args, **kwargs):
        trace["planner_input_hash"] = _digest({k: v for k, v in payload.items() if k != "model"})
        raw = await post(payload, *args, **kwargs)
        if isinstance(raw, dict) and isinstance(raw.get("parts"), list):
            trace["relations"] = [
                item["relation"] if isinstance(item, dict) and item.get("relation") in answer_plan._RELATIONS
                else "invalid" for item in raw["parts"]
            ]
        return raw

    observer = _observe_planner(queries.plan_answer_sufficiency, trace, leak, engine.pool.checkedout)
    with (
        patch.dict(app.dependency_overrides, {get_db: db}),
        patch.object(settings, "ANSWER_PLAN_V4_ENABLED", version == "v4"),
        patch.object(queries, "plan_answer_sufficiency", observer),
        patch.object(queries, "generate_answer", generator),
        patch.object(answer_plan, "_post_plan", record),
    ):
        trace["started_at"] = _now()
        start = time.perf_counter()
        response = await client.post(
            "/api/v1/queries", headers={"Authorization": "Bearer " + token},
            json=dict(question=case["question"], strategy=strategy, top_k=5, response_mode="answer"),
        )
        trace["elapsed_ms"] = round((time.perf_counter() - start) * 1000)
        trace["finished_at"] = _now()

    body = response.json()
    rid = _request_id(response, body) or audit.get("request_id")
    if not rid or rid != audit.get("request_id"):
        raise RuntimeError("Missing or inconsistent audit ID")
    trace.update(response_forbidden=leak(body), audit_forbidden=leak(audit))
    if trace["response_forbidden"] or trace["audit_forbidden"]:
        raise RuntimeError("Forbidden response or audit content")
    result = _evaluate_case(
        case, split="development", http_status=response.status_code,
        response=body if response.status_code == 200 else None,
        error_code=None if response.status_code == 200 else audit.get("reason_code"),
        request_error=None, request_id=rid, audit=audit,
    )
    result.update(trace, strategy_used=body.get("strategy_used") or audit.get("strategy"),
                  audit_reason=audit.get("reason_code"))
    expected = set(result["expected_document_ids"])
    result["all_expected_cited"] = bool(expected) and expected.issubset(result["cited_document_ids"])
    if acl:
        result["allowed_marker_present"] = any(
            MARKERS[doc] in (result["answer"] or "").lower() for doc in expected
        ) if case["answerable"] else None
        result.update(answer=None, answer_redacted=result["answer_present"])
    return result


async def _run(output):
    from src.database import engine
    from src.main import app, settings
    from src.retrieval.generation import GENERATION_PROMPT_VERSION, GENERATION_SCHEMA_VERSION

    if engine.url.host not in ("127.0.0.1", "localhost") or engine.url.database != "opsbrain_test":
        raise RuntimeError("Requires the local seeded opsbrain_test database")
    if output.suffix != ".json" or output.exists() or output.with_suffix(".json.tmp").exists():
        raise ValueError("Choose an unused .json output path")
    cases = {}
    for name in DATASETS:
        for case in _load_cases(DATA / name):
            if case["id"] in cases or case.get("review_status") != "approved_by_huy":
                raise ValueError("Duplicate or unreviewed case")
            cases[case["id"]] = case
    if len(cases) != 23:
        raise ValueError("Expected the 23-case M8 dataset")
    tokens, mapping = await _tokens(engine, cases)
    base = "http://127.0.0.1:11434"
    model = "qwen2.5:7b"
    embedding = settings.OLLAMA_EMBED_MODEL
    if ":" not in embedding:
        embedding += ":latest"
    paths = [
        "src/config.py", "src/api/queries.py", "src/retrieval/answer_plan.py",
        "src/retrieval/generation.py", "src/retrieval/hybrid.py", "src/retrieval/full_text_search.py",
        "scripts/evaluate_answer_mode.py", __file__,
    ]
    hashes = {Path(p).resolve().relative_to(Path.cwd()).as_posix(): _sha256(Path(p)) for p in paths}
    async with httpx.AsyncClient(base_url=base, timeout=180) as ollama:
        async def tags():
            models = (await ollama.get("/api/tags")).raise_for_status().json()["models"]
            return {m["name"]: m["digest"] for m in models if m["name"] in (model, embedding)}

        before = await tags()
        data = dict(
            started_at=_now(), completed_at=None, split="development", cases=[],
            base_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
            working_tree_sha256=hashes, datasets={p: _sha256(DATA / p) for p in DATASETS},
            model=model, digest=before[model], embedding=embedding, embedding_digest=before[embedding],
            ollama=(await ollama.get("/api/version")).raise_for_status().json()["version"],
            generation_prompt=GENERATION_PROMPT_VERSION, generation_schema=GENERATION_SCHEMA_VERSION,
            planner_prompt=["v3", "v4"], appeal=False, top_k=5, repeats=1,
            min_vector_score=settings.QUERY_MIN_VECTOR_SCORE,
            verifier_timeout_s=settings.OLLAMA_VERIFIER_TIMEOUT_SECONDS,
            generation_timeout_s=settings.OLLAMA_GENERATION_TIMEOUT_SECONDS,
            generation_num_predict=settings.OLLAMA_GENERATION_NUM_PREDICT,
            order="alternating pairs v3/v4 then v4/v3", transport="ASGI in-process",
            audit="rollback after flush",
        )
        (await ollama.post("/api/generate", json=dict(model=model, stream=False))).raise_for_status()
        overrides = dict(
            LOCAL_QUERY_TOKEN_MAP_JSON=mapping, OLLAMA_BASE_URL=base,
            OLLAMA_LLM_MODEL=model, ANSWER_PLAN_APPEAL_ENABLED=False,
        )
        with patch.multiple(settings, **overrides):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                for key, version in _schedule(cases):
                    case = cases[key]
                    result = await _measure(client, case, version, tokens[case["principal"]])
                    data["cases"].append(result)
                    _write_output(output, data)
                    print(key, version, result["http_status"], result["status"], flush=True)
        data.update(
            completed_at=_now(), models_unchanged=before == await tags(),
            code_unchanged=all(_sha256(Path(p)) == h for p, h in hashes.items()),
        )
        _write_output(output, data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    asyncio.run(_run(parser.parse_args().output))
