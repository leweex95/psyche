"""Shared durable reservation engine; provisioning is explicit, never implicit.

The engine is not an invoice or live provider permission. The restricted beta
transport gate remains closed until owner migration and complete plan approval.
"""
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import re
import sqlite3

CAP = 50_000_000
ID = re.compile(r"[a-zA-Z0-9._:-]{1,128}")
SHA = re.compile(r"[a-f0-9]{64}")


class AdmissionDenied(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise AdmissionDenied(reason)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def amount(value):
    require(type(value) is int and 0 <= value <= CAP, "invalid_amount")
    return value


class Authority:
    def __init__(self, path, identity):
        self.path = Path(path)
        require(isinstance(identity, str) and SHA.fullmatch(identity), "invalid_authority_identity")
        self.identity = identity

    def _open(self):
        require(self.path.is_file() and not self.path.is_symlink() and not self.path.parent.is_symlink(),
                "authority_missing")
        for suffix in ("-wal", "-shm", "-journal"):
            require(not Path(str(self.path) + suffix).is_symlink(), "authority_sidecar_invalid")
        return sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw", uri=True, timeout=10)

    @classmethod
    def provision(cls, path, identity, *, pilot_nano, monitoring_micros, receipt, confirmed_quiescent):
        """One-time, explicit import of reconciled opening balances.

        Caller must establish exact historical source identity, completeness,
        exclusive ownership and quiescence. Never invoke on production from CI.
        """
        obj = cls(path, identity)
        require(confirmed_quiescent is True and isinstance(receipt, str) and SHA.fullmatch(receipt),
                "migration_not_confirmed")
        require(type(monitoring_micros) is int and monitoring_micros >= 0, "invalid_monitoring_balance")
        opening = amount(pilot_nano) + amount(monitoring_micros * 1000)
        require(opening <= CAP, "opening_exceeds_cap")
        require(obj.path.parent.is_dir() and not obj.path.parent.is_symlink(), "authority_parent_invalid")
        # Exclusive create. If initialization fails, retain the incomplete file
        # as a blocker; never recreate a possibly previously funded authority.
        with obj.path.open("xb"):
            pass
        try:
            with closing(obj._open()) as conn, conn:
                conn.execute("PRAGMA synchronous=FULL")
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("CREATE TABLE authority (id INTEGER PRIMARY KEY CHECK(id=1), "
                             "identity TEXT NOT NULL, receipt TEXT NOT NULL, opening INTEGER NOT NULL, "
                             "suspended INTEGER NOT NULL CHECK(suspended IN (0,1)))")
                conn.execute("CREATE TABLE reservations (id TEXT PRIMARY KEY, channel TEXT NOT NULL, "
                             "amount INTEGER NOT NULL CHECK(amount>0), plan TEXT NOT NULL, "
                             "slots INTEGER NOT NULL CHECK(slots>0))")
                conn.execute("CREATE TABLE claims (reservation_id TEXT NOT NULL REFERENCES reservations(id), "
                             "slot INTEGER NOT NULL CHECK(slot>=0), PRIMARY KEY(reservation_id,slot))")
                conn.execute("INSERT INTO authority VALUES(1,?,?,?,0)", (identity, receipt, opening))
        except (sqlite3.Error, OSError):
            raise AdmissionDenied("authority_provision_failed") from None
        return obj

    @contextmanager
    def transaction(self):
        try:
            with closing(self._open()) as conn:
                conn.execute("PRAGMA foreign_keys=ON")
                conn.execute("PRAGMA synchronous=FULL")
                conn.execute("BEGIN IMMEDIATE")
                rows = conn.execute("SELECT id,identity,receipt,opening,suspended FROM authority LIMIT 2").fetchall()
                require(len(rows) == 1, "authority_invalid")
                ident, actual, receipt, opening, suspended = rows[0]
                require(ident == 1 and actual == self.identity and SHA.fullmatch(receipt)
                        and type(suspended) is int and suspended in (0, 1), "authority_identity_mismatch")
                require(conn.execute("PRAGMA quick_check(1)").fetchall() == [("ok",)]
                        and not conn.execute("PRAGMA foreign_key_check").fetchall(), "authority_corrupt")
                invalid = conn.execute("SELECT count(*) FROM reservations WHERE typeof(amount)!='integer' "
                                       "OR amount<=0 OR amount>? OR typeof(slots)!='integer' OR slots NOT BETWEEN 1 AND 120 "
                                       "OR channel NOT IN ('pilot','monitoring')", (CAP,)).fetchone()[0]
                invalid_slots = conn.execute("SELECT count(*) FROM claims c JOIN reservations r "
                                             "ON r.id=c.reservation_id WHERE typeof(c.slot)!='integer' "
                                             "OR c.slot<0 OR c.slot>=r.slots").fetchone()[0]
                total = amount(opening) + conn.execute("SELECT coalesce(sum(amount),0) FROM reservations").fetchone()[0]
                require(not invalid and not invalid_slots and 0 <= total <= CAP, "authority_invalid_balance")
                try:
                    yield conn, total, bool(suspended)
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise
        except (sqlite3.Error, OSError, TypeError, OverflowError):
            raise AdmissionDenied("authority_unavailable") from None

    def status(self):
        with self.transaction() as (_, total, suspended):
            return {"cap_nano_usd": CAP, "reserved_nano_usd": total,
                    "remaining_nano_usd": CAP - total, "suspended": suspended,
                    "provider_calls": 0, "dispatch_authorized": False}

    def reserve(self, channel, reservation_id, nano, plan_hash, slots=1):
        require(channel in {"pilot", "monitoring"} and isinstance(reservation_id, str)
                and ID.fullmatch(reservation_id), "invalid_reservation")
        require(isinstance(plan_hash, str) and SHA.fullmatch(plan_hash)
                and type(slots) is int and 1 <= slots <= 120 and amount(nano) > 0, "invalid_plan")
        if channel == "pilot":
            require(slots == 1, "pilot_one_slot")
        with self.transaction() as (conn, total, suspended):
            require(not suspended and total + nano <= CAP, "shared_cap_or_suspension")
            require(conn.execute("SELECT 1 FROM reservations WHERE id=?", (reservation_id,)).fetchone() is None,
                    "reservation_already_exists")
            conn.execute("INSERT INTO reservations VALUES(?,?,?,?,?)",
                         (reservation_id, channel, nano, plan_hash, slots))

    def claim(self, channel, reservation_id, plan_hash, slot):
        """Durable, single-use slot consumed BEFORE a simulated dispatch."""
        require(type(slot) is int and slot >= 0, "invalid_slot")
        with self.transaction() as (conn, _, suspended):
            row = conn.execute("SELECT channel,plan,slots FROM reservations WHERE id=?", (reservation_id,)).fetchone()
            require(not suspended and row is not None and row[:2] == (channel, plan_hash)
                    and slot < row[2], "reservation_invalid")
            require(conn.execute("SELECT 1 FROM claims WHERE reservation_id=? AND slot=?",
                                 (reservation_id, slot)).fetchone() is None, "slot_already_claimed")
            conn.execute("INSERT INTO claims VALUES(?,?)", (reservation_id, slot))

    def suspend(self):
        with self.transaction() as (conn, _, __):
            conn.execute("UPDATE authority SET suspended=1 WHERE id=1")


def bound_flash_request(max_output_tokens):
    """Use the full provider context bound, not a byte/token approximation."""
    from psyche.llm.pilot_budget import RATES, pricing_current
    require(pricing_current() and type(max_output_tokens) is int and 0 < max_output_tokens <= 393216,
            "unsupported_or_expired_quote")
    input_rate, output_rate = RATES[("deepseek", "deepseek-flash")]
    return 1_048_576 * input_rate + max_output_tokens * output_rate


def reserve_pilot_request(authority, request_id, plan_hash, max_output_tokens):
    authority.reserve("pilot", request_id, bound_flash_request(max_output_tokens), plan_hash)
    authority.claim("pilot", request_id, plan_hash, 0)


def reserve_monitoring_plan(authority, run_id, plan_hash, output_bounds):
    require(isinstance(output_bounds, (tuple, list)) and 1 <= len(output_bounds) <= 120, "invalid_plan")
    total = sum(bound_flash_request(n) for n in output_bounds)
    authority.reserve("monitoring", run_id, total, plan_hash, slots=len(output_bounds))
