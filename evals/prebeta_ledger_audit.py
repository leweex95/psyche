"""Inspect existing reservation ledgers without granting paid admission.

The ledgers are independent and may change between reads. An observed sum is
not an authoritative balance, an invoice, a migration, or a release decision.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from psyche.llm.pilot_budget import MAX_NANODOLLARS

# Historical policy used by the legacy ledgers being audited.
HISTORICAL_CEILING_NANO_USD = 50_000_000


def _open_existing(path: Path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("ledger_unavailable")
    # Never use the normal monitoring db() helper: it can initialize a database.
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=5)


def _observe(path: Path, kind: str) -> dict:
    unavailable = {"status": "unavailable", "reserved_nano_usd": None, "rows": None}
    try:
        with closing(_open_existing(path)) as conn:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            if conn.execute("PRAGMA quick_check(1)").fetchall() != [("ok",)]:
                return unavailable
            if kind == "pilot":
                rows = conn.execute("SELECT id, ceiling, reserved FROM pilot LIMIT 2").fetchall()
                if len(rows) != 1:
                    return unavailable
                row_id, ceiling, reserved = rows[0]
                if (type(row_id) is not int or row_id != 1
                        or type(ceiling) is not int or not 0 <= ceiling <= MAX_NANODOLLARS
                        or type(reserved) is not int or not 0 <= reserved <= MAX_NANODOLLARS):
                    return unavailable
                # A lowered ceiling must not erase reservations already made.
                count = 1
            else:
                count, unique, total, invalid = conn.execute(
                    "SELECT COUNT(*), COUNT(DISTINCT run_id), COALESCE(SUM(micros),0), "
                    "COALESCE(SUM(CASE WHEN typeof(micros) != 'integer' OR micros < 0 "
                    "THEN 1 ELSE 0 END),0) FROM reservations"
                ).fetchone()
                if count != unique or invalid or type(total) is not int or total < 0:
                    return unavailable
                reserved = total * 1000  # exact micro-USD -> nano-USD
            return {"status": "observed", "reserved_nano_usd": reserved, "rows": count}
    except (OSError, sqlite3.Error, ValueError):
        return unavailable


def audit(pilot_path: Path, monitoring_path: Path) -> dict:
    pilot_path, monitoring_path = Path(pilot_path), Path(monitoring_path)
    try:
        same = pilot_path.samefile(monitoring_path)
    except OSError:
        same = False
    if same:
        pilot = monitoring = {"status": "ambiguous_same_file", "reserved_nano_usd": None, "rows": None}
    else:
        pilot = _observe(pilot_path, "pilot")
        monitoring = _observe(monitoring_path, "monitoring")
    complete = pilot["status"] == monitoring["status"] == "observed"
    total = pilot["reserved_nano_usd"] + monitoring["reserved_nano_usd"] if complete else None
    return {
        "schema_version": 1,
        "pilot": pilot,
        "monitoring": monitoring,
        "audit_complete": complete,
        "observed_total_reserved_nano_usd": total,
        "cumulative_ceiling_nano_usd": HISTORICAL_CEILING_NANO_USD,
        "observed_total_exceeds_ceiling": total > HISTORICAL_CEILING_NANO_USD if complete else None,
        "authoritative_remaining_nano_usd": None,
        "unified_authority_verified": False,
        "provider_calls": 0,
        "paid_dispatch_allowed": False,
        "decision": "blocked",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot-ledger", required=True, type=Path)
    parser.add_argument("--monitoring-ledger", required=True, type=Path)
    args = parser.parse_args()
    result = audit(args.pilot_ledger, args.monitoring_ledger)
    print(json.dumps(result, sort_keys=True))
    # Exit zero means both reads succeeded and their observed sum is within the
    # cap, NOT authorization or an acceptance pass.
    return 0 if result["audit_complete"] and not result["observed_total_exceeds_ceiling"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
