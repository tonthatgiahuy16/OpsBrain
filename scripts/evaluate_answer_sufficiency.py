"""Evaluate the answer sufficiency verifier against a saved evidence-only run.

This evaluates the verifier, not the query API or answer synthesis. Output
contains decisions and metrics but no question text or evidence excerpts.
"""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path

from src.config import get_settings
from src.retrieval.sufficiency import (
    SUFFICIENCY_PROMPT_VERSION,
    SUFFICIENCY_GATE_VERSION,
    SufficiencyUnavailable,
    check_answer_sufficiency,
)


async def evaluate(
    raw_run: dict, gold: dict[str, dict], *, only_unanswerable: bool = False,
) -> dict:
    results = []
    for case in raw_run["cases"]:
        case_id = case["id"]
        expected = gold[case_id]
        if only_unanswerable and expected["answerable"]:
            continue
        evidence = case["response"]["evidence"]
        try:
            sufficient = await check_answer_sufficiency(expected["question"], evidence)
            error = None
        except SufficiencyUnavailable:
            sufficient = None
            error = "generation_unavailable"
        results.append({
            "id": case_id,
            "answerable": expected["answerable"],
            "sufficient": sufficient,
            "error": error,
            "evidence_count": len(evidence),
        })
    scored = [case for case in results if case["sufficient"] is not None]
    return {
        "dataset_version": raw_run.get("dataset_version"),
        "source_strategy": raw_run.get("strategy"),
        "source_response_mode": raw_run.get("response_mode"),
        "source_top_k": raw_run.get("top_k"),
        "selection": "unanswerable_only" if only_unanswerable else "all",
        "verifier_model": get_settings().OLLAMA_LLM_MODEL,
        "verifier_prompt_version": SUFFICIENCY_PROMPT_VERSION,
        "verifier_gate_version": SUFFICIENCY_GATE_VERSION,
        "metrics": {
            "case_count": len(results),
            "scored_count": len(scored),
            "unavailable_count": len(results) - len(scored),
            "answerable_pass": sum(c["answerable"] and c["sufficient"] for c in scored),
            "answerable_abstain": sum(c["answerable"] and not c["sufficient"] for c in scored),
            "unanswerable_pass": sum(not c["answerable"] and c["sufficient"] for c in scored),
            "unanswerable_abstain": sum(not c["answerable"] and not c["sufficient"] for c in scored),
        },
        "cases": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-run", type=Path)
    parser.add_argument("--gold", type=Path)
    parser.add_argument("--holdout", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--only-unanswerable", action="store_true")
    args = parser.parse_args()
    if args.holdout is not None:
        if args.raw_run is not None or args.gold is not None:
            parser.error("--holdout cannot be combined with --raw-run or --gold")
        holdout_cases = [
            json.loads(line)
            for line in args.holdout.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        gold = {case["id"]: case for case in holdout_cases}
        raw_run = {
            "dataset_version": args.holdout.stem,
            "strategy": "provided_evidence",
            "response_mode": "provided_evidence",
            "top_k": max((len(case["evidence"]) for case in holdout_cases), default=0),
            "cases": [
                {"id": case["id"], "response": {"evidence": case["evidence"]}}
                for case in holdout_cases
            ],
        }
    else:
        if args.raw_run is None or args.gold is None:
            parser.error("--raw-run and --gold are required without --holdout")
        raw_run = json.loads(args.raw_run.read_text(encoding="utf-8"))
        if raw_run.get("response_mode") != "evidence_only":
            parser.error("raw run must use response_mode=evidence_only")
        gold = {
            case["id"]: case
            for line in args.gold.read_text(encoding="utf-8").splitlines()
            if line.strip()
            if (case := json.loads(line))
        }
    result = asyncio.run(evaluate(
        raw_run, gold, only_unanswerable=args.only_unanswerable,
    ))
    if args.holdout is not None:
        result["holdout_sha256"] = hashlib.sha256(args.holdout.read_bytes()).hexdigest()
    else:
        result["source_run_sha256"] = hashlib.sha256(args.raw_run.read_bytes()).hexdigest()
        result["gold_sha256"] = hashlib.sha256(args.gold.read_bytes()).hexdigest()
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result["metrics"], sort_keys=True))


if __name__ == "__main__":
    main()
