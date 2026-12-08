"""Versioned local rate snapshots and conservative provider-cost estimates.

No default prices, inferred model aliases, or billing claims. Only flat token
tariffs explicitly supplied by the operator are supported by this adapter.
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
MAX_RATES = 100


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
        require(isinstance(row, dict) and set(row) == RATE_FIELDS
                and row["provider"] in PROVIDERS and isinstance(row["model"], str)
                and MODEL.fullmatch(row["model"]))
        key = (row["provider"], row["model"])
        require(key not in seen)
        seen.add(key)
        rates.append({"provider": key[0], "model": key[1],
                      "input_usd_per_million": str(decimal(row["input_usd_per_million"])),
                      "output_usd_per_million": str(decimal(row["output_usd_per_million"]))})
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


def estimate_probe(row, catalog):
    # A reported invocation is not necessarily a billed attempt. No estimates
    # for interrupted claims, missing usage, retries or unknown model identity.
    if (catalog is None or row.get("mode") != "live" or row.get("logical_calls") != 1
            or row.get("usage_source") != "reported" or row.get("retry_count") != 0
            or row.get("identity") != "match"):
        return None
    tokens = (row.get("input_tokens"), row.get("output_tokens"))
    if not all(type(n) is int and n >= 0 for n in tokens):
        return None
    rate = next((r for r in catalog["rates"] if r["provider"] == row.get("provider")
                 and r["model"] == row.get("served_model")), None)
    if rate is None:
        return None
    return (Decimal(tokens[0]) * decimal(rate["input_usd_per_million"])
            + Decimal(tokens[1]) * decimal(rate["output_usd_per_million"])) / Decimal(1_000_000)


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
        estimate = estimate_probe(row, catalog)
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
            "estimated_cost_usd": float(estimate) if estimate is not None else None,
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
