"""Live 4V.3 extraction evaluation (synthetic data only).

Runs production DurableExtractor over the labeled extraction dataset and the
historical synthetic onboarding autobiography, using isolated encrypted
databases. The onboarding file is retained only for 4V.3R.4 reproduction; the
4V.D essay benchmark is separate and requires explicit external-processing
authorization before any run.
Records raw structured outputs, validation failures, evidence spans, metrics,
retries, provider failures, token usage, and latency.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from psyche.config import load_config
from psyche.llm.cloud import provider_for
from psyche.memory.durable_extraction import DurableExtractor
from psyche.memory.extractor import EXTRACTION_PROMPT_VERSION
from psyche.storage.database import Database

ROOT = Path(__file__).resolve().parent
DATASET = ROOT / "extraction_dataset.json"
# Historical 4V.3R.4 fixture only; retired from the active benchmark in 4V.D.
ONBOARDING = ROOT / "historical" / "4v2_placeholders" / "onboarding_autobiography.txt"
TEMP_ROOT = Path(os.environ.get("PSYCHE_4V3_TEMP", r"C:\Users\csibi\AppData\Local\Temp\opencode\4v3"))
MAX_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 0.25

SMOKE_CASES = ["ext-001", "ext-011", "ext-015", "ext-018", "ext-012", "ext-013"]

call_records = []
current_context = {"case_id": None, "source_type": None}


def instrument(provider):
    original = provider.client.chat.completions.create

    async def wrapped(*args, **kwargs):
        start = time.perf_counter()
        rec = {
            "case_id": current_context["case_id"],
            "source_type": current_context["source_type"],
            "started_at": time.time(),
            "latency_seconds": None,
            "error": None,
            "raw_content": None,
            "request_messages": kwargs.get("messages"),
            "finish_reason": None,
            "usage": None,
            "model": None,
        }
        try:
            result = await original(*args, **kwargs)
            rec["raw_content"] = result.choices[0].message.content if getattr(result, "choices", None) else None
            rec["finish_reason"] = (
                getattr(result.choices[0], "finish_reason", None)
                if getattr(result, "choices", None) else None
            )
            usage = getattr(result, "usage", None)
            rec["usage"] = {
                "prompt_tokens": getattr(usage, "prompt_tokens", None),
                "completion_tokens": getattr(usage, "completion_tokens", None),
                "total_tokens": getattr(usage, "total_tokens", None),
            } if usage is not None else None
            rec["model"] = getattr(result, "model", None)
            rec["latency_seconds"] = time.perf_counter() - start
            call_records.append(rec)
            return result
        except Exception as exc:  # noqa: BLE001
            rec["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
            rec["latency_seconds"] = time.perf_counter() - start
            call_records.append(rec)
            raise

    provider.client.chat.completions.create = wrapped
    return provider


def parse_span(source_span, text):
    try:
        part = source_span.split(";")[0]
        if not part.startswith("char:"):
            return ""
        nums = part[5:].split("-")
        return text[int(nums[0]):int(nums[1])]
    except Exception:
        return ""


def row_to_pred(row, text):
    # row columns from list_memories (21 cols)
    return {
        "statement": row[2],
        "evidence_quote": parse_span(row[9], text),
        "category": row[1],
        "claimant": row[12],
        "source_stance": row[14],
        "extraction_certainty": row[15],
        "recurrence": row[16],
        "epistemic_status": row[3],
        "importance": row[4],
        "uncertainty": bool(row[13]),
    }


def normalize_case(case):
    """Accept stable labeled-dataset rows or the separate regression-fixture shape."""
    normalized = dict(case)
    if "expected_memories" not in normalized:
        expected = normalized.pop("expected", None)
        normalized["expected_memories"] = [] if expected is None else [expected]
    normalized.setdefault("forbidden_statements", [])
    normalized.setdefault("language", "mixed")
    return normalized


def run_case(case, provider, temp_root, cloud_processing_allowed):
    global current_context
    data_dir = temp_root / case["id"]
    data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(data_dir)
    extractor = DurableExtractor(provider, db, max_attempts=MAX_ATTEMPTS, prompt_version=EXTRACTION_PROMPT_VERSION)
    current_context["case_id"] = case["id"]
    current_context["source_type"] = case["source_type"]
    text = case["text"]
    try:
        totals = asyncio.run(extractor.process_source(
            case["source_type"], case["id"], text,
            cloud_processing_allowed=cloud_processing_allowed,
            max_attempts=MAX_ATTEMPTS, retry_backoff_seconds=RETRY_BACKOFF_SECONDS,
        ))
    except Exception as exc:  # noqa: BLE001
        totals = {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    rows = db.list_memories("pending") if "error" not in totals else []
    preds = [row_to_pred(r, text) for r in rows]
    # job status
    job = db.get_extraction_job(totals["job_id"]) if totals.get("job_id") else None
    job_status = job["status"] if job else None
    job_completed = job["completed_chunks"] if job else None
    job_total = job["total_chunks"] if job else None
    chunks = db.get_extraction_chunks(job["id"]) if job else []
    chunk_results = [{
        "index": chunk["chunk_index"], "start_offset": chunk["start_offset"],
        "end_offset": chunk["end_offset"], "status": chunk["status"],
        "attempt_count": chunk["attempt_count"], "last_error": chunk["last_error"],
    } for chunk in chunks]
    db.close()
    current_context["case_id"] = None
    current_context["source_type"] = None
    return {
        "case_id": case["id"],
        "language": case["language"],
        "source_type": case["source_type"],
        "text": text,
        "expected": case["expected_memories"],
        "forbidden": case.get("forbidden_statements", []),
        "predictions": preds,
        "totals": totals,
        "job_status": job_status,
        "job_completed_chunks": job_completed,
        "job_total_chunks": job_total,
        "chunks": chunk_results,
    }


def run_onboarding(provider, temp_root, cloud_processing_allowed):
    global current_context
    text = ONBOARDING.read_text(encoding="utf-8")
    data_dir = temp_root / "onboarding"
    data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(data_dir)
    extractor = DurableExtractor(provider, db, max_attempts=MAX_ATTEMPTS, prompt_version=EXTRACTION_PROMPT_VERSION)
    current_context["case_id"] = "onboarding"
    current_context["source_type"] = "imported_document"
    try:
        totals = asyncio.run(extractor.process_source(
            "imported_document", "onboarding-autobiography", text,
            cloud_processing_allowed=cloud_processing_allowed,
            max_attempts=MAX_ATTEMPTS, retry_backoff_seconds=RETRY_BACKOFF_SECONDS,
        ))
    except Exception as exc:  # noqa: BLE001
        totals = {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    rows = db.list_memories("pending") if "error" not in totals else []
    preds = [row_to_pred(r, text) for r in rows]
    # profile eligibility: generate profile from approved (none expected)
    approved_count = len(db.list_memories("approved"))
    job = db.get_extraction_job(totals["job_id"]) if totals.get("job_id") else None
    chunks = db.get_extraction_chunks(job["id"]) if job else []
    chunk_results = [{
        "index": chunk["chunk_index"], "start_offset": chunk["start_offset"],
        "end_offset": chunk["end_offset"], "status": chunk["status"],
        "attempt_count": chunk["attempt_count"], "last_error": chunk["last_error"],
    } for chunk in chunks]
    profile = None
    try:
        profile = db.generate_memory_profile()
    except Exception as exc:  # noqa: BLE001
        profile = {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    db.close()
    current_context["case_id"] = None
    current_context["source_type"] = None
    return {
        "word_count": len(text.split()),
        "char_count": len(text),
        "totals": totals,
        "candidate_count": len(preds),
        "approved_count": approved_count,
        "profile_memory_ids": profile.get("memory_ids") if isinstance(profile, dict) else None,
        "predictions": preds,
        "chunks": chunk_results,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--cases", nargs="*", default=None)
    parser.add_argument("--dataset", default=str(DATASET), help="Synthetic labeled dataset or regression fixture JSON.")
    parser.add_argument("--skip-onboarding", action="store_true")
    parser.add_argument("--output-dir", default=str(ROOT / "results"))
    args = parser.parse_args()

    dataset = json.loads(Path(args.dataset).read_text(encoding="utf-8"))
    fixture_mode = "fixture_set" in dataset
    cases = [normalize_case(case) for case in dataset["cases"]]
    if args.cases:
        wanted = set(args.cases)
        cases = [c for c in cases if c["id"] in wanted]
    elif args.smoke and not fixture_mode:
        cases = [c for c in dataset["cases"] if c["id"] in SMOKE_CASES]

    config = load_config()
    if not config.privacy.cloud_processing_allowed:
        raise SystemExit("Cloud processing is disabled in configuration.")
    provider = provider_for(config.llm)
    instrument(provider)

    temp_root = TEMP_ROOT
    temp_root.mkdir(parents=True, exist_ok=True)

    case_results = []
    predictions = {"extraction": {}}
    for i, case in enumerate(cases, 1):
        print(f"[{i}/{len(cases)}] {case['id']} ({case['language']})...", flush=True)
        res = run_case(case, provider, temp_root, config.privacy.cloud_processing_allowed)
        case_results.append(res)
        predictions["extraction"][case["id"]] = res["predictions"]
        print(f"   predicted={len(res['predictions'])} expected={len(res['expected'])} totals={res['totals']} job={res['job_status']}", flush=True)

    onboarding_result = None
    if not args.skip_onboarding and not args.smoke:
        print("Running onboarding...", flush=True)
        onboarding_result = run_onboarding(provider, temp_root, config.privacy.cloud_processing_allowed)
        print(f"   onboarding candidates={onboarding_result['candidate_count']} approved={onboarding_result['approved_count']}", flush=True)

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    # save predictions
    pred_path = out_dir / "4v3_predictions.json"
    pred_path.write_text(json.dumps(predictions, indent=2, ensure_ascii=False), encoding="utf-8")
    # save case results (without full text? keep)
    case_path = out_dir / "4v3_case_results.json"
    case_path.write_text(json.dumps(case_results, indent=2, ensure_ascii=False), encoding="utf-8")
    # save raw calls
    calls_path = out_dir / "4v3_raw_calls.json"
    calls_path.write_text(json.dumps(call_records, indent=2, ensure_ascii=False), encoding="utf-8")
    if onboarding_result is not None:
        (out_dir / "4v3_onboarding.json").write_text(json.dumps(onboarding_result, indent=2, ensure_ascii=False), encoding="utf-8")

    # summary
    total_calls = len(call_records)
    failed_calls = sum(1 for c in call_records if c["error"])
    prompt_tokens = sum((c["usage"] or {}).get("prompt_tokens") or 0 for c in call_records)
    completion_tokens = sum((c["usage"] or {}).get("completion_tokens") or 0 for c in call_records)
    total_tokens = sum((c["usage"] or {}).get("total_tokens") or 0 for c in call_records)
    latencies = [c["latency_seconds"] for c in call_records if c["latency_seconds"] is not None]
    print("\n=== SUMMARY ===")
    print("cases:", len(case_results))
    print("provider calls:", total_calls, "failed:", failed_calls)
    print("prompt tokens:", prompt_tokens, "completion:", completion_tokens, "total:", total_tokens)
    print("avg latency:", (sum(latencies)/len(latencies)) if latencies else None)
    print("artifacts:", pred_path, case_path, calls_path)


if __name__ == "__main__":
    main()
