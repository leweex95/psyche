"""Conservative, durable monetary admission control for provider benchmarks.

Reservations are not invoices. A host operator must confirm that the configured
cache-miss/flat input and output tariffs are upper bounds for the exact model and all billed tokens.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
from pathlib import Path

from integrations.n8n.connectors import monitoring_finops as finops

ROOT = Path(__file__).resolve().parents[3]
# Match the explicit built-in adapter context contracts; unknown providers,
# aliases, custom endpoints and thinking models are not admitted by this policy.
CONTEXT_LIMITS = {("deepseek", "deepseek-flash"): 1_048_576,
                  ("deepseek", "deepseek-v4-pro"): 1_048_576}
SCALE = Decimal(1_000_000)
MAX_USD = Decimal(1000)
SETTINGS_LOCK = threading.RLock()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def path_for(name):
    directory = ROOT / "evals/results"
    require(not directory.is_symlink() and directory.resolve().is_relative_to(ROOT.resolve()), "budget_storage_invalid")
    path = directory / name
    require(not path.is_symlink() and path.resolve().parent == directory.resolve(), "budget_storage_invalid")
    return path


def money(value):
    amount = finops.decimal(value)
    require(amount <= MAX_USD, "budget_limit_invalid")
    # Operator limits must have at most six decimal places; do not round them up.
    scaled = amount * SCALE
    require(scaled == scaled.to_integral_value(), "budget_limit_invalid")
    return int(scaled)


def usd(micros):
    return float(Decimal(micros) / SCALE)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def validate_policy(value):
    fields = {"schema_version", "pricing_version", "max_run_usd", "max_daily_reserved_usd", "upper_bound_tariffs_confirmed"}
    require(isinstance(value, dict) and set(value) in (fields, fields | {"max_total_reserved_usd"})
            and value["schema_version"] == 1 and value["upper_bound_tariffs_confirmed"] is True,
            "budget_policy_invalid")
    run, daily = money(value["max_run_usd"]), money(value["max_daily_reserved_usd"])
    require(0 < run <= daily and isinstance(value["pricing_version"], str)
            and len(value["pricing_version"]) == 64
            and all(c in "0123456789abcdef" for c in value["pricing_version"]), "budget_policy_invalid")
    total = value.get("max_total_reserved_usd")
    if total is not None:
        total = money(total)
        require(0 < run <= total, "budget_policy_invalid")
    return {**value, "max_run_usd": usd(run), "max_daily_reserved_usd": usd(daily),
            "max_total_reserved_usd": usd(total) if total is not None else None}


def read_policy():
    path = path_for("n8n-budget.json")
    if not path.exists():
        return None
    require(path.is_file() and path.stat().st_size <= 8192, "budget_policy_invalid")
    return validate_policy(json.loads(path.read_text(encoding="utf-8")))


def settings(body):
    """Same-origin operator action only; no provider calls or arbitrary paths."""
    from integrations.n8n.connectors.provider_benchmark import atomic_json

    fields = {"authorized", "catalog", "max_run_usd", "max_daily_reserved_usd"}
    require(isinstance(body, dict) and set(body) in (fields, fields | {"max_total_reserved_usd"})
            and body["authorized"] is True, "budget_configuration_authorization_required")
    catalog = finops.validate_catalog(body["catalog"])
    policy = validate_policy({"schema_version": 1, "pricing_version": finops.version(catalog),
                             "max_run_usd": body["max_run_usd"], "max_daily_reserved_usd": body["max_daily_reserved_usd"],
                             "max_total_reserved_usd": body.get("max_total_reserved_usd"),
                             "upper_bound_tariffs_confirmed": True})
    with SETTINGS_LOCK:
        pricing, target = path_for("n8n-pricing.json"), path_for("n8n-budget.json")
        pricing.parent.mkdir(parents=True, exist_ok=True)
        for file in (pricing, target):
            require(not file.with_suffix(file.suffix + ".tmp").is_symlink(), "budget_storage_invalid")
        # A crash or concurrent reader between these writes sees a mismatch and
        # fails closed, rather than authorizing against mismatched tariffs.
        atomic_json(pricing, catalog)
        atomic_json(target, policy)
    return state()


def day():
    return datetime.now(timezone.utc).date().isoformat()


def db():
    path = path_for("n8n-budget.sqlite3")
    path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("-journal", "-wal", "-shm"):
        require(not Path(str(path) + suffix).is_symlink(), "budget_storage_invalid")
    conn = sqlite3.connect(path, timeout=10)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS reservations "
                     "(run_id TEXT PRIMARY KEY, day TEXT NOT NULL, micros INTEGER NOT NULL, "
                     "plan_hash TEXT NOT NULL, policy_hash TEXT NOT NULL, pricing_hash TEXT NOT NULL, "
                     "suspended INTEGER NOT NULL DEFAULT 0)")
        conn.commit()
        return conn
    except Exception:
        conn.close()
        raise


def reserved(conn, utc_day):
    return conn.execute("SELECT COALESCE(SUM(micros),0) FROM reservations WHERE day=?", (utc_day,)).fetchone()[0]


def reserved_total(conn):
    return conn.execute("SELECT COALESCE(SUM(micros),0) FROM reservations").fetchone()[0]


def within_limits(total, used, cumulative, policy):
    cap = policy.get("max_total_reserved_usd")
    return (total <= money(policy["max_run_usd"])
            and total + used <= money(policy["max_daily_reserved_usd"])
            and (cap is None or total + cumulative <= money(cap)))


def forecast(plan, catalog, policy):
    from integrations.n8n.connectors.provider_benchmark import normalize_plan, jobs_for

    plan = normalize_plan(plan)
    require(plan["mode"] == "live", "budget_live_plan_required")
    require(policy is not None and catalog is not None, "budget_not_configured")
    policy = validate_policy(policy)
    catalog = finops.validate_catalog(catalog)
    require(finops.version(catalog) == policy["pricing_version"], "budget_pricing_changed")
    require(datetime.fromisoformat(catalog["effective_at"]) <= datetime.now(timezone.utc), "budget_pricing_not_effective")
    rates = {(r["provider"], r["model"]): r for r in catalog["rates"]}
    total = 0
    for job in jobs_for(plan):
        p = job["profile"]
        key = (p["provider"], p["model"])
        require(key in CONTEXT_LIMITS and not p["thinking"], "budget_provider_bound_unavailable")
        require(key in rates, "budget_rate_unavailable")
        rate = rates[key]
        require(finops.decimal(rate["input_usd_per_million"]) > 0
                and finops.decimal(rate["output_usd_per_million"]) > 0, "budget_rate_unavailable")
        # In micro-USD: context ceiling * rate per million, plus max output.
        # Full context is intentionally conservative, not character estimation.
        bound = Decimal(CONTEXT_LIMITS[key]) * finops.decimal(rate["input_usd_per_million"])
        bound += Decimal(plan["max_output_tokens"]) * finops.decimal(rate["output_usd_per_million"])
        total += int(bound.to_integral_value(rounding=ROUND_CEILING))
    return total


def capacity(policy, used, cumulative, forecast_micros=0):
    """Advisory 80% warnings; integer micro-USD arithmetic, not billed spend."""
    if policy is None:
        return None
    daily = money(policy["max_daily_reserved_usd"])
    total = policy.get("max_total_reserved_usd")
    total = money(total) if total is not None else None
    remaining_daily = max(0, daily - used)
    remaining_total = None if total is None else max(0, total - cumulative)
    warnings = []
    if (used + forecast_micros) * 5 >= daily * 4:
        warnings.append("daily")
    if total is not None and (cumulative + forecast_micros) * 5 >= total * 4:
        warnings.append("cumulative")
    return {"daily_remaining_usd": usd(remaining_daily),
            "total_remaining_usd": usd(remaining_total) if remaining_total is not None else None,
            "daily_after_forecast_usd": usd(max(0, remaining_daily - forecast_micros)),
            "total_after_forecast_usd": usd(max(0, remaining_total - forecast_micros)) if remaining_total is not None else None,
            "soft_limit_percent": 80, "warnings": warnings}


def state():
    try:
        catalog = finops.snapshot(ROOT)
        policy = read_policy()
        utc_day = day()
        conn = db()
        try:
            used = reserved(conn, utc_day)
            cumulative = reserved_total(conn)
        finally:
            conn.close()
        ready = bool(policy and catalog and policy["pricing_version"] == finops.version(catalog)
                     and datetime.fromisoformat(catalog["effective_at"]) <= datetime.now(timezone.utc))
        return {"schema_version": 1, "currency": "USD", "configured": ready,
                "catalog": catalog, "policy": policy, "utc_day": utc_day, "reserved_usd": usd(used),
                "total_reserved_usd": usd(cumulative),
                "capacity": capacity(policy, used, cumulative) if ready else None}
    except (OSError, ValueError, sqlite3.Error):
        return {"schema_version": 1, "currency": "USD", "configured": False,
                "catalog": None, "policy": None, "utc_day": day(), "reserved_usd": None, "total_reserved_usd": None, "capacity": None}


def quote(plan):
    from psyche.restricted_beta import restricted
    try:
        require(not restricted(), "restricted_beta_paid_denied")
        catalog, policy = finops.snapshot(ROOT), read_policy()
        total = forecast(plan, catalog, policy)
        conn = db()
        try:
            used = reserved(conn, day())
            cumulative = reserved_total(conn)
        finally:
            conn.close()
        from psyche.llm.shared_admission import shared_native_quote
        local_permitted = within_limits(total, used, cumulative, policy)
        permitted = local_permitted and shared_native_quote(plan)
        return {"schema_version": 1, "currency": "USD", "allowed": permitted,
                "reason": None if permitted else ("shared_authority_denied" if local_permitted else "budget_limit_exceeded"), "reservation_usd": usd(total),
                "daily_reserved_usd": usd(used), "max_run_usd": policy["max_run_usd"],
                "max_daily_reserved_usd": policy["max_daily_reserved_usd"], "pricing_version": policy["pricing_version"],
                "total_reserved_usd": usd(cumulative), "max_total_reserved_usd": policy.get("max_total_reserved_usd"),
                "bound_basis": "full_context_upper_bound", "capacity": capacity(policy, used, cumulative, total)}
    except (OSError, ValueError, sqlite3.Error) as exc:
        known = {"budget_not_configured", "budget_pricing_changed", "budget_pricing_not_effective",
                 "budget_provider_bound_unavailable", "budget_rate_unavailable", "budget_policy_invalid",
                 "restricted_beta_paid_denied"}
        return {"schema_version": 1, "currency": "USD", "allowed": False,
                "reason": str(exc) if str(exc) in known else "budget_unavailable", "reservation_usd": None,
                "daily_reserved_usd": None, "max_run_usd": None, "max_daily_reserved_usd": None, "pricing_version": None,
                "total_reserved_usd": None, "max_total_reserved_usd": None, "bound_basis": None, "capacity": None}


def reserve(plan, catalog):
    from psyche.restricted_beta import restricted
    require(not restricted(), "restricted_beta_paid_denied")
    policy = read_policy()
    total = forecast(plan, catalog, policy)
    utc_day = day()
    conn = db()
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            used = reserved(conn, utc_day)
            require(within_limits(total, used, reserved_total(conn), policy), "budget_limit_exceeded")
            # No release or credit on errors, interrupted executions, or retries.
            conn.execute("INSERT INTO reservations(run_id,day,micros,plan_hash,policy_hash,pricing_hash) VALUES(?,?,?,?,?,?)",
                         (plan["run_id"], utc_day, total, digest(plan), digest(policy), finops.version(catalog)))
    except sqlite3.IntegrityError:
        raise ValueError("budget_reservation_already_exists") from None
    finally:
        conn.close()
    return {"schema_version": 1, "currency": "USD", "reserved_usd": usd(total),
            "utc_day": utc_day, "pricing_version": finops.version(catalog),
            "policy_version": digest(policy)}


def authorize_probe(plan, manifest):
    from psyche.restricted_beta import restricted
    require(not restricted(), "restricted_beta_paid_denied")
    catalog, policy = finops.snapshot(ROOT), read_policy()
    total = forecast(plan, catalog, policy)
    conn = db()
    try:
        row = conn.execute("SELECT micros,plan_hash,policy_hash,pricing_hash,suspended,day FROM reservations WHERE run_id=?",
                           (plan["run_id"],)).fetchone()
    finally:
        conn.close()
    require(row is not None and row[:5] == (total, digest(plan), digest(policy), finops.version(catalog), 0),
            "budget_reservation_invalid")
    require(manifest.get("pricing_snapshot") == catalog and manifest.get("budget_reservation") == {
        "schema_version": 1, "currency": "USD", "reserved_usd": usd(total),
        "utc_day": row[5], "pricing_version": row[3], "policy_version": row[2]},
        "budget_reservation_invalid")


def observe_probe(plan, job, record):
    """Suspend remaining probes when an observed result contradicts the bound."""
    if record.get("logical_calls") != 1:
        return
    context = CONTEXT_LIMITS[(job["profile"]["provider"], job["profile"]["model"])]
    input_count, output_count = record.get("input_tokens"), record.get("output_tokens")
    violated = (record.get("identity") == "mismatch"
                or record.get("retry_count") not in {None, 0}
                or input_count is not None and input_count > context
                or output_count is not None and output_count > plan["max_output_tokens"])
    if violated:
        conn = db()
        try:
            with conn:
                conn.execute("UPDATE reservations SET suspended=1 WHERE run_id=?", (plan["run_id"],))
        finally:
            conn.close()
