"""Persistent conservative request reservations for the private pilot.

Not a provider invoice or account-wide cap. No prompts, keys, or responses
are stored. Never release reservations automatically, even after failures.
"""
from datetime import date, timezone, datetime
import json
from pathlib import Path
import sqlite3

from .errors import ProviderError


def pricing_current():
    return datetime.now(timezone.utc).date() <= PRICE_VALID_THROUGH


def estimate_reservation(provider, model, messages, output_tokens):
    rate = RATES.get((provider, model))
    if rate is None or type(output_tokens) is not int or output_tokens <= 0:
        raise ProviderError("No supported pilot pricing or output bound for this request.")
    input_bound = len(json.dumps(messages, ensure_ascii=False).encode("utf-8")) + 4096
    return input_bound * rate[0] + output_tokens * rate[1]


MAX_NANODOLLARS = 50_000_000  # USD 0.05, cumulative, not a recurring allowance.
# Official peak cache-miss/output tariff, checked 2026-12-14.
# https://api-docs.deepseek.com/quick_start/pricing/
PRICE_VALID_THROUGH = date(2026, 12, 21)
RATES = {("deepseek", "deepseek-flash"): (300, 1200)}


class PilotBudget:
    def __init__(self, path: Path):
        self.path = Path(path)

    def _connect(self):
        # mode=rw is deliberate: a missing ledger cannot silently reset spend.
        return sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw", uri=True, timeout=5)

    def status(self):
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT ceiling, reserved FROM pilot WHERE id=1").fetchone()
            if row is None or any(type(v) is not int for v in row) or not 0 <= row[1] <= MAX_NANODOLLARS or not 0 <= row[0] <= MAX_NANODOLLARS:
                raise ValueError("invalid ledger")
            limit, reserved = row
            return {"available": True, "limit_nano_usd": limit, "reserved_nano_usd": reserved,
                    "remaining_nano_usd": max(0, limit - reserved)}
        except (sqlite3.Error, OSError, ValueError):
            return {"available": False, "limit_nano_usd": 0, "reserved_nano_usd": 0,
                    "remaining_nano_usd": 0}

    def configure(self, ceiling):
        if type(ceiling) is not int or not 0 <= ceiling <= MAX_NANODOLLARS:
            raise ProviderError("Pilot ceiling must be between USD 0 and USD 0.05.")
        # Explicit owner setup is the only initial creation. Never replace
        # an existing unreadable ledger, and never reset its reservations.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if not self.path.exists():
                with sqlite3.connect(self.path, timeout=5) as conn:
                    conn.execute("CREATE TABLE IF NOT EXISTS pilot (id INTEGER PRIMARY KEY CHECK(id=1), ceiling INTEGER NOT NULL, reserved INTEGER NOT NULL)")
                    conn.execute("INSERT OR IGNORE INTO pilot VALUES(1,0,0)")
            if not self.status()["available"]:
                raise ValueError("invalid ledger")
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("UPDATE pilot SET ceiling=? WHERE id=1", (ceiling,))
        except (sqlite3.Error, OSError, ValueError):
            raise ProviderError("Pilot budget ledger unavailable; no paid requests admitted.") from None
        return self.status()

    def reserve(self, provider, model, messages, output_tokens):
        if not pricing_current():
            raise ProviderError("Pilot pricing expired. Update verified rates before paid requests.")
        # Conservative reservation, not a provider invoice bound.
        cost = estimate_reservation(provider, model, messages, output_tokens)
        try:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                changed = conn.execute(
                    "UPDATE pilot SET reserved=reserved+? WHERE id=1 AND ceiling BETWEEN 0 AND ? "
                    "AND reserved BETWEEN 0 AND ceiling AND reserved+?<=ceiling",
                    (cost, MAX_NANODOLLARS, cost),
                ).rowcount
                if changed != 1:
                    raise ProviderError("Pilot budget exhausted; request blocked before provider dispatch.")
        except (sqlite3.Error, OSError):
            raise ProviderError("Pilot budget ledger unavailable; request blocked.") from None
        return cost
