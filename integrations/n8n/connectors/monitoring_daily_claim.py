"""Durable, fail-closed daily admission for scheduled and manual executions."""
from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import os
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Budapest")
ROOT = Path(__file__).resolve().parents[3]
DB = ROOT / "evals/results/n8n-direct-monitor/daily-claims.sqlite3"
# Only the isolated n8n fixture harness may use a temporary ledger.
if os.environ.get("PSYCHE_N8N_CI_FIXTURES") == "1" and os.environ.get("PSYCHE_N8N_CI_CLAIM_DB"):
    DB = Path(os.environ["PSYCHE_N8N_CI_CLAIM_DB"])


def day_at(timestamp_ms, kind=None):
    zone = timezone.utc if kind in {"provider-daily", "provider"} else ZONE
    return datetime.fromtimestamp(timestamp_ms / 1000, zone).date().isoformat()


def today(kind, now=None):
    zone = timezone.utc if kind in {"provider-daily", "provider"} else ZONE
    return (now or datetime.now(timezone.utc)).astimezone(zone).date().isoformat()


@contextmanager
def connect(path):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("invalid_daily_claim_store")
    db = sqlite3.connect(path, timeout=15)
    try:
        db.execute("PRAGMA synchronous=FULL")
        with db:
            yield db
    finally:
        db.close()


def initialize(records, path=None):
    """Import verified n8n execution metadata before enabling the scheduler.

    A failed or uncertain execution consumes its day too. Never erase claims.
    """
    path = path or DB
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS claims (kind TEXT, day TEXT, execution TEXT NOT NULL, PRIMARY KEY(kind, day))")
        db.execute("CREATE TABLE IF NOT EXISTS initialized (id INTEGER PRIMARY KEY CHECK(id=1))")
        db.execute("CREATE TABLE IF NOT EXISTS reservations (kind TEXT, day TEXT, ticket TEXT NOT NULL, PRIMARY KEY(kind, day))")
        for kind, started_ms, execution in records:
            if type(started_ms) is not int or started_ms <= 0 or not str(execution).isdigit():
                raise ValueError("invalid_execution_history")
            db.execute("INSERT OR IGNORE INTO claims VALUES(?,?,?)", (kind, day_at(started_ms, kind), str(execution)))
        db.execute("INSERT OR IGNORE INTO initialized VALUES(1)")


def available(kind, *, path=None, now=None):
    path = path or DB
    if not path.is_file():
        return False
    with connect(path) as db:
        if not db.execute("SELECT 1 FROM initialized WHERE id=1").fetchone():
            return False
        day = today(kind, now)
        return not any(db.execute(f"SELECT 1 FROM {table} WHERE kind=? AND day=?", (kind, day)).fetchone()
                       for table in ("claims", "reservations"))


def reserve(kind, ticket, *, path=None, now=None):
    """Reserve before the webhook. An uncertain response permanently consumes the day."""
    path = path or DB
    if not path.is_file() or not isinstance(ticket, str) or not ticket:
        raise ValueError("daily_claim_store_not_initialized")
    day = today(kind, now)
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM initialized WHERE id=1").fetchone():
            raise ValueError("daily_claim_store_not_initialized")
        if db.execute("SELECT 1 FROM claims WHERE kind=? AND day=?", (kind, day)).fetchone():
            raise ValueError("workflow_already_claimed_today")
        try:
            db.execute("INSERT INTO reservations VALUES(?,?,?)", (kind, day, ticket))
        except sqlite3.IntegrityError:
            raise ValueError("workflow_already_claimed_today") from None


def claim(kind, execution, *, path=None, now=None):
    path = path or DB
    if not path.is_file() or not str(execution).isdigit():
        raise ValueError("daily_claim_store_not_initialized")
    day = today(kind, now)
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM initialized WHERE id=1").fetchone():
            raise ValueError("daily_claim_store_not_initialized")
        try:
            db.execute("INSERT INTO claims VALUES(?,?,?)", (kind, day, str(execution)))
        except sqlite3.IntegrityError:
            raise ValueError("workflow_already_claimed_today") from None
