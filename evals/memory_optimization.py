"""Bounded synthetic memory experiments using the R3 production evaluation path."""
import argparse
import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from evals.live_r3_harness import (  # noqa: E402
    _norm, _accepted_values,
    FROZEN_DATASET, HELDOUT_DATASET, TrackedProvider, _preflight, _run_dataset,
)
from integrations.n8n.connectors import monitoring_finops as finops  # noqa: E402
from psyche.llm.base import request_via_legacy  # noqa: E402
from psyche.llm.cloud import OpenAICompatibleProvider  # noqa: E402
from psyche.memory.extractor import EXTRACTION_PROMPT_V81, EXTRACTION_PROMPT_V82, EXTRACTION_PROMPT_V83, EXTRACTION_PROMPT_V84, EXTRACTION_PROMPT_V85  # noqa: E402
from psyche.memory.verification import VERIFICATION_PROMPT_VERSION  # noqa: E402
from types import SimpleNamespace  # noqa: E402

RESULTS = Path(os.environ.get("PSYCHE_MEMORY_EXPERIMENT_DIR", ROOT / "evals" / "results" / "memory-optimization"))
MODEL = "deepseek-flash"
MAX_CALLS_PER_CASE = 4
EXPERIMENTS = {"memory-v2": (EXTRACTION_PROMPT_V82, EXTRACTION_PROMPT_V83),
               "memory-v3": (EXTRACTION_PROMPT_V83, EXTRACTION_PROMPT_V84),
               "memory-v4": (EXTRACTION_PROMPT_V83, EXTRACTION_PROMPT_V85)}
CATALOG = {"schema_version": 1, "effective_at": "2026-12-23T00:00:00Z", "rates": [
    {"provider": "deepseek", "model": MODEL, "input_usd_per_million": "0.30",
     "output_usd_per_million": "1.20", "cache_hit_input_usd_per_million": "0.006"}
]}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def pricing_current():
    from datetime import date, datetime, timezone
    return datetime.now(timezone.utc).date() <= date(2026, 12, 30)


def bound_flash_request(max_output_tokens):
    if type(max_output_tokens) is not int or not 0 < max_output_tokens <= 393216 or not pricing_current():
        raise ValueError("unsupported_or_expired_quote")
    # Full context bound at the cache-miss tariff, expressed in nano-USD.
    return 1_048_576 * 300 + max_output_tokens * 1200


class RunGuard:
    """Prevent duplicate dispatch within the exclusively created experiment directory."""
    def __init__(self):
        self.claimed = set()

    def reserve(self, channel, request_id, bound, plan):
        if request_id in self.claimed or bound <= 0:
            raise ValueError("duplicate_or_invalid_dispatch")

    def claim(self, channel, request_id, plan, index):
        if request_id in self.claimed:
            raise ValueError("duplicate_dispatch")
        self.claimed.add(request_id)


def emit(value):
    print(json.dumps(value, sort_keys=True, allow_nan=False), flush=True)


def choose(baseline, candidate):
    """Conservative development-only selection; missing evidence cannot win."""
    higher = ["valid_only_recall"]
    lower = ["unsupported_claim_count", "false_quarantine_label_aligned_count"]
    pairs = [(baseline.get(k), candidate.get(k), 1) for k in higher]
    pairs += [(baseline.get(k), candidate.get(k), -1) for k in lower]
    for field, a in baseline["epistemic_preservation"].items():
        b = candidate["epistemic_preservation"][field]
        if a["rate"] is None and b["rate"] is None and a["eligible"] == b["eligible"] == 0:
            continue  # This field has no labeled examples in either run.
        pairs.append((a["rate"], b["rate"], 1))
    pairs.append((baseline["operational_reliability"]["failed_requests"],
                  candidate["operational_reliability"]["failed_requests"], -1))
    if any(a is None or b is None for a, b, _ in pairs):
        return False
    return all((b - a) * direction >= 0 for a, b, direction in pairs) and any(
        (b - a) * direction > 0 for a, b, direction in pairs)


class AccountedProvider(TrackedProvider):
    def __init__(self, raw, authority, plan_hash, log_path, prompt, dataset_hash):
        super().__init__(raw)
        self.authority = authority
        self.plan_hash = plan_hash
        self.log_path = log_path
        self.prompt = prompt
        self.dataset_hash = dataset_hash
        self.records = []
        self.pricing_rows = []
        self.case_calls = 0
        self.request_defaults = {"max_output_tokens": 1500, "temperature": 0}

    async def request(self, request):
        return await request_via_legacy(self, request)

    def begin_case(self):
        super().begin_case()
        self.case_calls = 0
        self.case_start = len(self.records)

    def end_case(self, case_id):
        rows = self.records[self.case_start:]
        emit({"phase": "case_completed", "case_id": case_id, "prompt_version": self.prompt,
              "dataset_sha256": self.dataset_hash, "requests": len(rows),
              "estimated_cost_usd": sum(r["estimated_cost_usd"] for r in rows)
              if rows and all(r["estimated_cost_usd"] is not None for r in rows) else None})

    async def generate_structured(self, messages, response_model, max_output_tokens=1500, temperature=0):
        if ((RESULTS / "STOP").exists()
                or (os.environ.get("PSYCHE_MEMORY_STOP") and Path(os.environ["PSYCHE_MEMORY_STOP"]).exists())
                or self.case_calls >= MAX_CALLS_PER_CASE):
            raise asyncio.CancelledError("Synthetic experiment stopped")
        self.case_calls += 1
        index = len(self.records)
        request_id = f"memory-{self.plan_hash}-{index}"
        if not 0 < max_output_tokens <= 1500:
            raise asyncio.CancelledError("Synthetic output bound exceeded")
        bound = bound_flash_request(max_output_tokens)
        self.authority.reserve("monitoring", request_id, bound, self.plan_hash)
        self.authority.claim("monitoring", request_id, self.plan_hash, 0)
        emit({"phase": "before_request", "request_id": request_id,
              "estimated_upper_bound_usd": bound / 1e9, "model": MODEL,
              "prompt_version": self.prompt if response_model.__name__ == "ExtractionResult"
              else VERIFICATION_PROMPT_VERSION, "dataset_sha256": self.dataset_hash})
        self.raw_provider.last_structured_call = None
        succeeded = False
        try:
            result = await super().generate_structured(messages, response_model, max_output_tokens, temperature)
            succeeded = True
            return result
        finally:
            telemetry = self.raw_provider.last_structured_call or {}
            matched = telemetry.get("served_model") == MODEL
            row = {"index": 0, "provider": "deepseek", "requested_model": MODEL,
                   "served_model": telemetry.get("served_model"), "mode": "live",
                   "logical_calls": 1, "retry_count": 0, "identity": "match" if matched else "unknown",
                   "usage_source": "reported" if telemetry.get("prompt_tokens") is not None
                   and telemetry.get("completion_tokens") is not None else "unknown",
                   "input_tokens": telemetry.get("prompt_tokens"),
                   "output_tokens": telemetry.get("completion_tokens"),
                   "cached_input_tokens": telemetry.get("cached_input_tokens"),
                   "uncached_input_tokens": telemetry.get("uncached_input_tokens"),
                   "reasoning_output_tokens": telemetry.get("reasoning_output_tokens")}
            row.update({"index": len(self.pricing_rows), "probe": "structured",
                        "status": "passed" if succeeded else "failed"})
            self.pricing_rows.append(row)
            cost, method = finops.priced_probe(row, CATALOG) if pricing_current() else (None, None)
            if cost is None and pricing_current():
                # Missing cache breakdown is priced at the higher cache-miss rate.
                flat = {**CATALOG, "rates": [{k: v for k, v in CATALOG["rates"][0].items()
                                             if k != "cache_hit_input_usd_per_million"}]}
                cost, method = finops.priced_probe(row, flat)
                if cost is not None:
                    method = "conservative_flat_missing_cache_details"
            record = {"request_id": request_id, "model": MODEL, "served_model": row["served_model"],
                      "prompt_version": self.prompt if response_model.__name__ == "ExtractionResult"
                      else VERIFICATION_PROMPT_VERSION, "dataset_sha256": self.dataset_hash,
                      "input_tokens": row["input_tokens"], "output_tokens": row["output_tokens"],
                      "cached_input_tokens": row["cached_input_tokens"],
                      "uncached_input_tokens": row["uncached_input_tokens"],
                      "reasoning_output_tokens": row["reasoning_output_tokens"],
                      "pricing_version": finops.version(CATALOG), "cost_method": method,
                      "estimated_cost_usd": float(cost) if cost is not None else None,
                      "actual_cost_usd": None, "reservation_nano_usd": bound}
            self.records.append(record)
            with self.log_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, sort_keys=True) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            emit({"phase": "after_request", **record,
                  "cumulative_estimated_usd": sum(r["estimated_cost_usd"] or 0 for r in self.records),
                  "unpriced_requests": sum(r["estimated_cost_usd"] is None for r in self.records)})


def historical_cost():
    history = Path(os.environ.get("PSYCHE_MEMORY_HISTORY", ROOT / "evals" / "experiments" / "memory-history.jsonl"))
    rows = [json.loads(line) for line in history.read_text(encoding="utf-8").splitlines() if line.strip()] if history.exists() else []
    for path in RESULTS.glob("*/usage.jsonl"):
        rows.extend(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())
    return {"estimated_usd": sum(r["estimated_cost_usd"] or 0 for r in rows),
            "unpriced_requests": sum(r["estimated_cost_usd"] is None for r in rows),
            "scope": "configured synthetic memory experiment history and current run"}


def diagnose_case(case, result):
    """Content-free indicators for investigation. Alignment is a proxy for cause."""
    expected = case.get("expected_memories", [])
    mismatches = {"statement_only": 0, "quote_only": 0, "neither": 0}
    for candidate in result["candidates"]:
        if candidate["matched_expected_claim"]:
            continue
        statement = any(_norm(candidate.get("statement")) == _norm(v)
                        for item in expected for v in _accepted_values(item, "statement"))
        quote = any(_norm(candidate.get("evidence_quote")) == _norm(v)
                    for item in expected for v in _accepted_values(item, "evidence_quote"))
        mismatches["statement_only" if statement else "quote_only" if quote else "neither"] += 1
    return {"case_id": case["id"], "expected": result["expected_claim_count"],
            "matched": result["matched_expected_claims"],
            "valid_matched": result["valid_evidence_matched_claims"],
            "candidates": result["candidate_count"], "alignment_mismatches": mismatches,
            "category": result["matched_category"], "epistemic": result["epistemic_preservation"],
            "verification_kinds": result["verification_kinds"]}


async def execute(raw, dataset, path, output, authority, plan_hash, prompts):
    config = SimpleNamespace(privacy=SimpleNamespace(cloud_processing_allowed=True),
                             llm=SimpleNamespace(provider="deepseek"))
    metrics, analysis, accounting = {}, {}, {}
    with tempfile.TemporaryDirectory(prefix="synthetic-memory-") as temp:
        for prompt in prompts:
            run_hash = digest({"plan": plan_hash, "prompt": prompt})
            provider = AccountedProvider(raw, authority, run_hash, output / "usage.jsonl", prompt,
                                         hashlib.sha256(path.read_bytes()).hexdigest())
            # Keep request IDs unique across prompt versions and preserve partial usage on failure.
            result = await _run_dataset(dataset, path, Path(temp) / prompt, "full_verification",
                                        provider, config, prompt_version=prompt, max_attempts=1)
            metrics[prompt] = result["metrics"]
            cases = list(result["cases"].values())
            by_id = {case["id"]: case for case in dataset["cases"]}
            diagnostics = [diagnose_case(by_id[case_id], case_result)
                           for case_id, case_result in result["cases"].items()]
            (output / (prompt + "-diagnostics.json")).write_text(
                json.dumps(diagnostics, indent=2), encoding="utf-8")
            analysis[prompt] = {
                "cases": len(cases),
                "cases_with_missed_claims": sum(c["valid_evidence_matched_claims"] < c["expected_claim_count"] for c in cases),
                "cases_with_unmatched_candidates": sum(c["candidate_count"] > c["matched_expected_claims"] for c in cases),
                "cases_with_invalid_evidence": sum(c["valid_evidence_matched_claims"] < c["matched_expected_claims"] for c in cases),
                "verification_failures": sum(c["verification_kinds"]["contract_failure"] + c["verification_kinds"]["provider_failure"] for c in cases),
            }
            # The existing FinOps projection accepts at most 120 entries per ledger.
            accounting[prompt] = []
            for start in range(0, len(provider.pricing_rows), 120):
                rows = [dict(row, index=i) for i, row in enumerate(provider.pricing_rows[start:start + 120])]
                summary = finops.summarize(rows, CATALOG if pricing_current() else None)
                accounting[prompt].append(finops.validate_summary(summary))
            emit({"phase": "failure_analysis", "prompt_version": prompt, **analysis[prompt]})
            emit({"phase": "evaluated", "prompt_version": prompt,
                  "valid_only_recall": metrics[prompt]["valid_only_recall"],
                  "cost_per_case_estimated_usd": (sum(r["estimated_cost_usd"] for r in provider.records)
                      / len(dataset["cases"]) if provider.records and all(r["estimated_cost_usd"] is not None
                      for r in provider.records) else None),
                  "historical": historical_cost()})
    return metrics, analysis, accounting


def frozen_prompt():
    selection = json.loads((ROOT / "evals/experiments/memory-selection-v1.json").read_text(encoding="utf-8"))
    evidence_name = selection["evidence_file"]
    if not re.fullmatch(r"memory-iteration-[0-9]+\.json", evidence_name):
        raise ValueError("Invalid frozen evidence path")
    evidence_bytes = (ROOT / "evals/experiments" / evidence_name).read_bytes().replace(b"\r\n", b"\n")
    blob = hashlib.sha1(b"blob " + str(len(evidence_bytes)).encode() + b"\0" + evidence_bytes).hexdigest()
    evidence = json.loads(evidence_bytes)
    prompt = selection["selected_prompt"]
    if (prompt not in (EXTRACTION_PROMPT_V81, EXTRACTION_PROMPT_V82, EXTRACTION_PROMPT_V83, EXTRACTION_PROMPT_V84, EXTRACTION_PROMPT_V85)
            or blob != selection["evidence_git_blob_sha"]
            or evidence["selection"]["selected_prompt"] != prompt
            or prompt not in evidence["metrics"]
            or evidence["plan"]["dataset_sha256"] != selection["development_dataset_sha256"]
            or selection["development_dataset_sha256"] != hashlib.sha256(FROZEN_DATASET.read_bytes()).hexdigest()):
        raise ValueError("Invalid frozen development selection")
    return prompt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--experiment", choices=sorted(EXPERIMENTS), default="memory-v2")
    parser.add_argument("--held-out", action="store_true",
                        help="Evaluate the development-selected prompt once on the frozen held-out set.")
    args = parser.parse_args(argv)
    if args.held_out:
        prompt = frozen_prompt()
        path, prompts = HELDOUT_DATASET, [prompt]
    else:
        path, prompts = FROZEN_DATASET, list(EXPERIMENTS[args.experiment])
    dataset = json.loads(path.read_text(encoding="utf-8"))
    _preflight([(path, dataset)])
    plan = {"experiment_version": "memory-final-v1" if args.held_out else args.experiment, "dataset_sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "prompts": prompts,
            "model": MODEL, "max_calls_per_case": MAX_CALLS_PER_CASE,
            "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    plan_hash = digest(plan)
    calls = len(dataset["cases"]) * len(prompts) * MAX_CALLS_PER_CASE
    emit({"phase": "forecast", **plan, "cases": len(dataset["cases"]),
          "max_requests": calls, "estimated_upper_bound_usd": calls * bound_flash_request(1500) / 1e9,
          "planning_estimate_usd": sum((len(c["text"].encode("utf-8")) / 3 + 1200) * 0.30 / 1e6
                                       + 2 * 400 * 1.20 / 1e6 for c in dataset["cases"]) * len(prompts),
          "planning_assumptions": "approximate input tokens, two calls and 400 output tokens each per case; peak rates, no cache discount",
          "pricing_version": finops.version(CATALOG),
          "historical": historical_cost(), "pricing_source": "https://api-docs.deepseek.com/quick_start/pricing/"})
    if not args.execute:
        return 0
    if os.environ.get("PSYCHE_RESTRICTED_BETA") or not pricing_current():
        raise ValueError("Restricted mode or expired pricing")
    # Construct the official adapter before creating the run, so missing credentials cause no dispatch.
    raw = OpenAICompatibleProvider(MODEL, base_url="https://api.deepseek.com",
                                   key_env="DEEPSEEK_API_KEY", provider_name="DeepSeek",
                                   max_retries=0, context_window_tokens=1048576,
                                   max_output_tokens=393216, deepseek_thinking=False,
                                   structured_output_tokens=1500)
    if args.held_out:
        state = os.environ.get("PSYCHE_MEMORY_QUALIFICATION_STATE")
        if not state:
            raise ValueError("Persistent qualification state is required")
        marker = Path(state) / digest({"dataset": plan["dataset_sha256"], "model": MODEL})
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.mkdir(exist_ok=False)  # A previous uncertain run must never be replayed automatically.
        (marker / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
    RESULTS.mkdir(parents=True, exist_ok=True)
    output = RESULTS / ("held-out" if args.held_out else "development")
    output.mkdir(exist_ok=False)  # Never replay an uncertain run or tune on held-out results.
    (output / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
    authority = RunGuard()
    async def run_and_close():
        try:
            return await execute(raw, dataset, path, output, authority, plan_hash, prompts)
        finally:
            try:
                await raw.client.close()
            except Exception:
                emit({"phase": "client_cleanup_failed"})
    metrics, analysis, accounting = asyncio.run(run_and_close())
    report = {"plan": plan, "metrics": metrics, "failure_analysis": analysis, "finops_ledgers": accounting,
              "historical": historical_cost(),
              "actual_cost_usd": None, "acceptance_claimed": False}
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if not args.held_out:
        selected = prompts[1] if choose(metrics[prompts[0]], metrics[prompts[1]]) else prompts[0]
        (RESULTS / "development-selection.json").write_text(
            json.dumps({"selected_prompt": selected, "plan_sha256": plan_hash}), encoding="utf-8")
    emit({"phase": "completed", "report": str(output / "report.json"), "historical": historical_cost()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
