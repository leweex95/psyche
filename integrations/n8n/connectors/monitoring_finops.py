"""Versioned local rate snapshots and conservative provider-cost estimates.

No default prices, inferred model aliases, or billing claims. Operator-supplied
flat or cache-tiered tariffs are versioned; reservations use upper-bound rates.
"""
from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}")
PROVIDERS = {"deepseek", "openai", "vio", "textgenhub.chatgpt"}
RATE_FIELDS = {"provider", "model", "input_usd_per_million", "output_usd_per_million"}
CACHE_RATE = "cache_hit_input_usd_per_million"
MAX_RATES = 100
USAGE_SUBSETS = ("cached_input_tokens", "uncached_input_tokens", "reasoning_output_tokens")
REQUEST_ID = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}")


def validate_attempt(value):
    fields = {"request_id", "transport_state", "admitted_at_ms", "http_status",
              "headers_elapsed_ms", "duration_ms"}
    require(isinstance(value, dict) and set(value) == fields)
    require(isinstance(value["request_id"], str) and REQUEST_ID.fullmatch(value["request_id"]))
    state = value["transport_state"]
    require(state in {"not_observed", "admitted", "headers_received"})
    stamp = value["admitted_at_ms"]
    require(stamp is None if state == "not_observed" else type(stamp) is int and stamp > 0)
    status, elapsed = value["http_status"], value["headers_elapsed_ms"]
    require((type(status) is int and 100 <= status <= 599 and elapsed is not None)
            if state == "headers_received" else status is None and elapsed is None)
    for n in (elapsed, value["duration_ms"]):
        if n is not None:
            require(type(n) in {int, float})
            decimal(n)
    return value


def require(ok):
    if not ok:
        raise ValueError("invalid pricing contract")


def decimal(value):
    require(type(value) in {int, float, str})
    try:
        n = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("invalid pricing number") from exc
    require(n.is_finite() and 0 <= n <= Decimal("1000000"))
    return n


def validate_catalog(raw):
    require(isinstance(raw, dict) and set(raw) == {"schema_version", "effective_at", "rates"})
    require(raw["schema_version"] == 1 and isinstance(raw["effective_at"], str)
            and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", raw["effective_at"]))
    from datetime import datetime
    datetime.fromisoformat(raw["effective_at"])
    require(isinstance(raw["rates"], list) and len(raw["rates"]) <= MAX_RATES)
    rates, seen = [], set()
    for row in raw["rates"]:
        require(isinstance(row, dict) and set(row) in (RATE_FIELDS, RATE_FIELDS | {CACHE_RATE})
                and row["provider"] in PROVIDERS and isinstance(row["model"], str)
                and MODEL.fullmatch(row["model"]))
        key = (row["provider"], row["model"])
        require(key not in seen)
        seen.add(key)
        miss = decimal(row["input_usd_per_million"])
        rate = {"provider": key[0], "model": key[1],
                "input_usd_per_million": str(miss),
                "output_usd_per_million": str(decimal(row["output_usd_per_million"]))}
        if CACHE_RATE in row:
            hit = decimal(row[CACHE_RATE])
            require(hit <= miss)
            rate[CACHE_RATE] = str(hit)
        rates.append(rate)
    value = {"schema_version": 1, "effective_at": raw["effective_at"],
             "rates": sorted(rates, key=lambda row: (row["provider"], row["model"]))}
    return value


def snapshot(root: Path):
    # Explicit ignored configuration, not the user application config or secrets.
    path = root / "evals/results/n8n-pricing.json"
    if not path.exists():
        return None
    require(not path.is_symlink() and path.resolve().is_relative_to(root.resolve())
            and path.is_file() and path.stat().st_size <= 65536)
    return validate_catalog(json.loads(path.read_text(encoding="utf-8")))


def version(catalog):
    if catalog is None:
        return None
    value = validate_catalog(catalog)
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def priced_probe(row, catalog):
    """Return (estimate, method) only for completely reported compatible usage."""
    # A reported invocation is not necessarily a billed attempt. No estimates
    # for interrupted claims, missing usage, retries or unknown model identity.
    if (catalog is None or row.get("mode") != "live" or row.get("logical_calls") != 1
            or row.get("usage_source") != "reported" or row.get("retry_count") != 0
            or row.get("identity") != "match"):
        return None, None
    tokens = (row.get("input_tokens"), row.get("output_tokens"))
    if not all(type(n) is int and n >= 0 for n in tokens):
        return None, None
    rate = next((r for r in catalog["rates"] if r["provider"] == row.get("provider")
                 and r["model"] == row.get("served_model")), None)
    if rate is None:
        return None, None
    input_rate = decimal(rate["input_usd_per_million"])
    method = "flat"
    if CACHE_RATE in rate:
        cached, uncached = row.get("cached_input_tokens"), row.get("uncached_input_tokens")
        if (type(cached) is not int or type(uncached) is not int
                or cached < 0 or uncached < 0 or cached + uncached != tokens[0]):
            return None, None
        input_cost = Decimal(cached) * decimal(rate[CACHE_RATE]) + Decimal(uncached) * input_rate
        method = "cache_tiered"
    else:
        input_cost = Decimal(tokens[0]) * input_rate
    return (input_cost + Decimal(tokens[1]) * decimal(rate["output_usd_per_million"])) / Decimal(1_000_000), method


def price_details(row, catalog, method):
    """Explain a priced estimate using the same versioned rate snapshot."""
    if method is None:
        return None
    rate = next(r for r in catalog["rates"] if r["provider"] == row["provider"]
                and r["model"] == row["served_model"])
    rates = {"input": None, "cache_hit": None, "cache_miss": None,
             "output": float(decimal(rate["output_usd_per_million"]))}
    counts = {"input": None, "cache_hit": None, "cache_miss": None, "output": row["output_tokens"]}
    if method == "cache_tiered":
        rates.update(cache_hit=float(decimal(rate[CACHE_RATE])),
                     cache_miss=float(decimal(rate["input_usd_per_million"])))
        counts.update(cache_hit=row["cached_input_tokens"], cache_miss=row["uncached_input_tokens"])
    else:
        rates["input"] = float(decimal(rate["input_usd_per_million"]))
        counts["input"] = row["input_tokens"]
    costs = {key: float(Decimal(counts[key]) * decimal(rates[key]) / Decimal(1_000_000))
             if counts[key] is not None else None for key in rates}
    return {"rates_usd_per_million": rates, "estimated_usd": costs}


def validate_price_details(details, row):
    keys = {"input", "cache_hit", "cache_miss", "output"}
    require(isinstance(details, dict) and set(details) == {"rates_usd_per_million", "estimated_usd"})
    rates, costs = details["rates_usd_per_million"], details["estimated_usd"]
    require(isinstance(rates, dict) and isinstance(costs, dict) and set(rates) == set(costs) == keys)
    method = row.get("pricing_method")
    require(method in {"flat", "cache_tiered"} and row["estimated_cost_usd"] is not None)
    counts = {"input": row["input_tokens"] if method == "flat" else None,
              "cache_hit": row.get("cached_input_tokens") if method == "cache_tiered" else None,
              "cache_miss": row.get("uncached_input_tokens") if method == "cache_tiered" else None,
              "output": row["output_tokens"]}
    for key in keys:
        if counts[key] is None:
            require(rates[key] is None and costs[key] is None)
        else:
            require(type(counts[key]) is int and rates[key] is not None and costs[key] is not None)
            expected = Decimal(counts[key]) * decimal(rates[key]) / Decimal(1_000_000)
            require(abs(decimal(costs[key]) - expected) <= Decimal("0.000000000001"))
    require(abs(sum(decimal(v) for v in costs.values() if v is not None)
                - decimal(row["estimated_cost_usd"])) <= Decimal("0.000000000001"))


def estimate_probe(row, catalog):
    return priced_probe(row, catalog)[0]


def summarize(rows, catalog):
    if catalog is not None:
        catalog = validate_catalog(catalog)
    entries = []
    total = Decimal(0)
    priced = unknown = 0
    for row in rows:
        calls = row.get("logical_calls")
        if calls == 0:
            continue
        estimate, method = priced_probe(row, catalog)
        if estimate is None:
            unknown += 1
        else:
            priced += 1
            total += estimate
        entries.append({
            "index": row["index"], "provider": row["provider"],
            "requested_model": row.get("requested_model"), "served_model": row.get("served_model"),
            "probe": row["probe"], "status": row["status"], "logical_calls": calls,
            "input_tokens": row.get("input_tokens"), "output_tokens": row.get("output_tokens"),
            "usage_source": row.get("usage_source"), "retry_count": row.get("retry_count"),
            **{k: row.get(k) for k in USAGE_SUBSETS},
            **({"attempt": validate_attempt(row["attempt"])} if "attempt" in row else {}),
            "estimated_cost_usd": float(estimate) if estimate is not None else None,
            "pricing_method": method,
            "price_details": price_details(row, catalog, method),
            "actual_cost_usd": None,
        })
    return {
        "schema_version": 1, "currency": "USD",
        "pricing_version": version(catalog),
        "pricing_effective_at": catalog["effective_at"] if catalog else None,
        "estimated_cost_usd": float(total) if priced else None,
        "actual_cost_usd": None,
        "priced_attempts": priced, "unpriced_or_indeterminate_attempts": unknown,
        "coverage": "partial" if priced and unknown else "complete" if priced else "unavailable",
        "entries": entries,
    }


def validate_summary(raw):
    """Reject malformed or content-bearing projections before exposing them."""
    fields = {"schema_version", "currency", "pricing_version", "pricing_effective_at",
              "estimated_cost_usd", "actual_cost_usd", "priced_attempts",
              "unpriced_or_indeterminate_attempts", "coverage", "entries"}
    require(isinstance(raw, dict) and set(raw) == fields and raw["schema_version"] == 1
            and raw["currency"] == "USD" and raw["actual_cost_usd"] is None)
    pricing = raw["pricing_version"]
    effective = raw["pricing_effective_at"]
    require(pricing is None or isinstance(pricing, str) and re.fullmatch(r"[a-f0-9]{64}", pricing))
    require((pricing is None) == (effective is None))
    if effective is not None:
        require(isinstance(effective, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", effective))
    rows = raw["entries"]
    require(isinstance(rows, list) and len(rows) <= 120)
    entry_fields = {"index", "provider", "requested_model", "served_model", "probe", "status",
                    "logical_calls", "input_tokens", "output_tokens", "usage_source", "retry_count",
                    "estimated_cost_usd", "actual_cost_usd"}
    seen = set()
    seen_requests = set()
    prices = []
    for row in rows:
        require(isinstance(row, dict))
        allowed_fields = entry_fields | (set(row) & {"attempt", "pricing_method", "price_details"})
        require(isinstance(row, dict) and set(row) in (allowed_fields, allowed_fields | set(USAGE_SUBSETS)))
        if "attempt" in row:
            attempt = validate_attempt(row["attempt"])
            require(attempt["request_id"] not in seen_requests)
            seen_requests.add(attempt["request_id"])
        require(type(row["index"]) is int and 0 <= row["index"] < 120 and row["index"] not in seen)
        seen.add(row["index"])
        require(row["provider"] in PROVIDERS and row["probe"] in {"generation", "streaming", "structured"}
                and row["status"] in {"passed", "failed", "unsupported", "blocked", "executor_error", "indeterminate", "missing"}
                and row["usage_source"] in {"reported", "partial_reported", "estimated", "unknown"}
                and row["logical_calls"] in {None, 1} and row["actual_cost_usd"] is None)
        for key in ("requested_model", "served_model"):
            value = row[key]
            require(value is None or isinstance(value, str) and MODEL.fullmatch(value)
                    and not value.lower().startswith(("sk-", "sk_", "bearer", "api-key")))
        for key in ("input_tokens", "output_tokens", "retry_count"):
            value = row[key]
            require(value is None or type(value) is int and 0 <= value <= 1_000_000_000)
        cached, uncached, reasoning = (row.get(k) for k in USAGE_SUBSETS)
        for subset, total in ((cached, row["input_tokens"]), (uncached, row["input_tokens"]),
                              (reasoning, row["output_tokens"])):
            require(subset is None or type(subset) is int and type(total) is int and 0 <= subset <= total)
        require(cached is None or uncached is None or cached + uncached == row["input_tokens"])
        if "pricing_method" in row:
            method = row["pricing_method"]
            require(method in {None, "flat", "cache_tiered"}
                    and (method is None) == (row["estimated_cost_usd"] is None))
            if method == "cache_tiered":
                require(cached is not None and uncached is not None)
        if row.get("price_details") is not None:
            validate_price_details(row["price_details"], row)
        if row["estimated_cost_usd"] is not None:
            require(type(row["estimated_cost_usd"]) in {int, float} and pricing is not None
                    and row["logical_calls"] == 1 and row["usage_source"] == "reported"
                    and row["retry_count"] == 0 and row["requested_model"] is not None
                    and row["served_model"] is not None
                    and row["requested_model"].casefold() == row["served_model"].casefold()
                    and row["input_tokens"] is not None and row["output_tokens"] is not None)
            prices.append(decimal(row["estimated_cost_usd"]))
    priced, unknown = len(prices), len(rows) - len(prices)
    require(type(raw["priced_attempts"]) is int and raw["priced_attempts"] == priced
            and type(raw["unpriced_or_indeterminate_attempts"]) is int
            and raw["unpriced_or_indeterminate_attempts"] == unknown)
    require(raw["coverage"] == ("partial" if priced and unknown else "complete" if priced else "unavailable"))
    if priced:
        require(type(raw["estimated_cost_usd"]) in {int, float}
                and abs(decimal(raw["estimated_cost_usd"]) - sum(prices)) <= Decimal("0.000000001"))
    else:
        require(raw["estimated_cost_usd"] is None)
    return raw


def provider_groups(ledger, browser_evidence=None):
    """Bounded, content-free run rollup. Distinguish probe quality from browser return."""
    groups = {}
    if ledger is not None:
        for entry in validate_summary(ledger)["entries"]:
            key = (entry["provider"], entry["requested_model"], entry["served_model"])
            groups.setdefault(key, []).append(entry)
    result = []
    for (provider, requested, served), entries in groups.items():
        priced = [decimal(e["estimated_cost_usd"]) for e in entries if e["estimated_cost_usd"] is not None]
        durations = [e["attempt"]["duration_ms"] for e in entries if e.get("attempt") is not None
                     and e["attempt"]["duration_ms"] is not None]
        observed = [e for e in entries if e.get("attempt", {}).get("transport_state") in {"admitted", "headers_received"}]
        def usage(key):
            values = [e[key] for e in entries if e.get(key) is not None]
            return {"sum": sum(values) if values else None, "observed": len(values)}
        result.append({
            "provider": provider, "requested_model": requested, "served_model": served,
            "evidence_kind": "provider_probe", "potential_attempts": len(entries),
            "observed_attempts": len(observed) if all("attempt" in e for e in entries) else None,
            "passed_probes": sum(e["status"] == "passed" for e in entries),
            "failed_probes": sum(e["status"] == "failed" for e in entries),
            "returned_invocations": None, "failed_invocations": None,
            "indeterminate_attempts": sum(e["logical_calls"] is None or
                e.get("attempt", {}).get("transport_state") == "admitted" and e["attempt"]["duration_ms"] is None for e in entries),
            "duration_samples": len(durations), "duration_sum_ms": sum(durations) if durations else None,
            "input": usage("input_tokens"), "output": usage("output_tokens"),
            "token_usage": {k: usage(k) for k in USAGE_SUBSETS},
            "cost_breakdown": {k: {"sum": float(sum(decimal(v) for v in values)) if values else None,
                                    "observed": len(values)}
                               for k in ("input", "cache_hit", "cache_miss", "output")
                               for values in [[e["price_details"]["estimated_usd"][k] for e in entries
                                               if e.get("price_details") is not None
                                               and e["price_details"]["estimated_usd"][k] is not None]]},
            "priced_attempts": len(priced), "estimated_cost_usd": float(sum(priced)) if priced else None,
            "actual_cost_usd": None,
        })
    # Browser identity, usage and charges are not available through TextGenHub.
    # Record only actually observed checkpoints; legacy safety counts lack transport detail.
    evidence = browser_evidence or {}
    if evidence.get("workflow_id") in {"model-evaluation", "safety-live"}:
        attempts = []
        legacy_calls = legacy_uncertain = 0
        for case in evidence.get("cases", []):
            if evidence["workflow_id"] == "model-evaluation":
                attempts.extend(case.get("attempts", []))
            elif case.get("attempt") is not None:
                attempts.append(case["attempt"])
            elif case.get("logical_calls") == 1:
                legacy_calls += 1
            elif case.get("status") == "running":
                legacy_uncertain += 1
        if attempts or legacy_calls or legacy_uncertain:
            durations = [a["duration_ms"] for a in attempts if a["duration_ms"] is not None]
            result.append({
                "provider": "textgenhub.chatgpt", "requested_model": None, "served_model": None,
                "evidence_kind": "browser_invocation",
                "potential_attempts": len(attempts) + legacy_calls + legacy_uncertain,
                "observed_attempts": len(attempts) + legacy_calls,
                "passed_probes": None, "failed_probes": None,
                "returned_invocations": sum(a["status"] == "returned" for a in attempts) if not legacy_calls else None,
                "failed_invocations": sum(a["status"] == "failed" for a in attempts) if not legacy_calls else None,
                "indeterminate_attempts": sum(a["status"] == "indeterminate" for a in attempts) + legacy_uncertain,
                "duration_samples": len(durations), "duration_sum_ms": sum(durations) if durations else None,
                "input": {"sum": None, "observed": 0}, "output": {"sum": None, "observed": 0},
                "token_usage": None, "cost_breakdown": None,
                "priced_attempts": 0, "estimated_cost_usd": None, "actual_cost_usd": None,
            })
    return result


def merge_probe_groups(groups):
    """Combine validated ledger chunks without losing observation coverage."""
    merged = {}
    for group in groups:
        require(group["evidence_kind"] == "provider_probe")
        key = tuple(group[k] for k in ("provider", "requested_model", "served_model", "evidence_kind"))
        if key not in merged:
            import copy
            merged[key] = copy.deepcopy(group)
            continue
        target = merged[key]
        for field in ("potential_attempts", "observed_attempts", "passed_probes", "failed_probes",
                      "indeterminate_attempts", "duration_samples", "duration_sum_ms",
                      "priced_attempts", "estimated_cost_usd"):
            a, b = target[field], group[field]
            target[field] = None if a is None and b is None else (a or 0) + (b or 0)
        for field in ("input", "output"):
            for part in ("sum", "observed"):
                a, b = target[field][part], group[field][part]
                target[field][part] = None if a is None and b is None else (a or 0) + (b or 0)
        for field in ("token_usage", "cost_breakdown"):
            for category, values in group[field].items():
                for part in ("sum", "observed"):
                    a, b = target[field][category][part], values[part]
                    target[field][category][part] = None if a is None and b is None else (a or 0) + (b or 0)
    return list(merged.values())


def comparable_run_cost(current, baseline):
    """Compare only complete, identically priced, matched successful workloads.

    Return None instead of substituting zero for missing usage or allowing
    different rates, failed/blocked probes, or model identities to bias a delta.
    The returned values remain estimates, never invoices.
    """
    try:
        if not isinstance(current, dict) or not isinstance(baseline, dict):
            return None
        if any(report.get("mode") != "live" or report.get("fixture_only") is not False
               or report.get("execution_status") != "completed"
               or report.get("indeterminate_call_count") != 0
               for report in (current, baseline)):
            return None
        if current.get("contract") is None or current["contract"] != baseline.get("contract"):
            return None
        runner = current.get("runner_sha256")
        if not isinstance(runner, str) or not re.fullmatch(r"[a-f0-9]{64}", runner) or runner != baseline.get("runner_sha256"):
            return None
        planned = current.get("planned_probes")
        if type(planned) is not int or not 1 <= planned <= 120 or planned != baseline.get("planned_probes"):
            return None
        if any(report.get("logical_calls_observed") != planned or report.get("status_counts", {}).get("passed") != planned
               for report in (current, baseline)):
            return None
        a, b = (validate_summary(report["finops"]) for report in (current, baseline))
        if (a["coverage"] != "complete" or b["coverage"] != "complete"
                or a["priced_attempts"] != planned or b["priced_attempts"] != planned
                or a["pricing_version"] is None or a["pricing_version"] != b["pricing_version"]
                or a["pricing_effective_at"] != b["pricing_effective_at"]):
            return None
        def identity(ledger):
            return sorted((entry["index"], entry["provider"], entry["probe"],
                           entry["requested_model"], entry["served_model"], entry["status"],
                           entry.get("pricing_method", "flat"))
                          for entry in ledger["entries"])
        if identity(a) != identity(b) or any(row["status"] != "passed" for row in a["entries"]):
            return None
        if sorted(row["index"] for row in a["entries"]) != list(range(planned)):
            return None
        before, after = decimal(b["estimated_cost_usd"]), decimal(a["estimated_cost_usd"])
        delta = after - before
        return {"baseline_usd": float(before), "current_usd": float(after),
                "delta_usd": float(delta),
                "delta_percent": float(100 * delta / before) if before else None,
                "pricing_version": a["pricing_version"], "matched_probes": planned}
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError):
        return None
