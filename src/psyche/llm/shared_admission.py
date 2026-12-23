"""Shared durable reservation engine; provisioning is explicit, never implicit.

The engine is not an invoice or live provider permission. The restricted beta
transport gate remains closed until owner migration and complete plan approval.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import uuid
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

    def _validated_state(self, conn):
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
        return total, suspended

    def observe_readonly(self, expected_receipt):
        """Read a stable, sidecar-free snapshot into memory; never grant admission.

        A live or changing ledger is unavailable; observed balances are not a
        lease, authoritative remaining allowance, or proof of host quiescence.
        """
        require(isinstance(expected_receipt, str) and SHA.fullmatch(expected_receipt), "invalid_receipt")
        sidecars = [Path(str(self.path) + suffix) for suffix in ("-wal", "-shm", "-journal")]
        try:
            require(self.path.is_file() and not self.path.is_symlink() and not self.path.parent.is_symlink()
                    and not any(p.exists() or p.is_symlink() for p in sidecars), "authority_snapshot_unavailable")
            require(0 < self.path.stat().st_size <= 16_000_000, "authority_snapshot_size")
            with self.path.open("rb") as stream:
                raw = stream.read(16_000_001)
            require(0 < len(raw) <= 16_000_000, "authority_snapshot_size")
            with closing(sqlite3.connect(":memory:")) as conn:
                conn.deserialize(raw)
                conn.execute("PRAGMA query_only=ON")
                total, suspended = self._validated_state(conn)
                receipt, opening = conn.execute("SELECT receipt,opening FROM authority WHERE id=1").fetchone()
                require(receipt == expected_receipt, "migration_receipt_mismatch")
            with self.path.open("rb") as stream:
                unchanged = raw == stream.read(16_000_001)
            require(unchanged and not any(p.exists() or p.is_symlink() for p in sidecars),
                    "authority_snapshot_changed")
            return {"status": "observed", "opening_nano_usd": opening, "reserved_nano_usd": total,
                    "cap_nano_usd": CAP, "suspended": bool(suspended), "receipt_matches": True,
                    "provider_calls": 0, "dispatch_authorized": False}
        except (sqlite3.Error, OSError, AttributeError, TypeError, OverflowError):
            raise AdmissionDenied("authority_snapshot_unavailable") from None

    @contextmanager
    def transaction(self):
        try:
            with closing(self._open()) as conn:
                conn.execute("PRAGMA foreign_keys=ON")
                conn.execute("PRAGMA synchronous=FULL")
                conn.execute("BEGIN IMMEDIATE")
                total, suspended = self._validated_state(conn)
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

    def claim(self, channel, reservation_id, plan_hash, slot, *, expected_amount=None, expected_slots=None):
        """Durable, single-use slot consumed BEFORE a simulated dispatch."""
        require(type(slot) is int and slot >= 0, "invalid_slot")
        with self.transaction() as (conn, _, suspended):
            row = conn.execute("SELECT channel,plan,slots,amount FROM reservations WHERE id=?", (reservation_id,)).fetchone()
            require(not suspended and row is not None and row[:2] == (channel, plan_hash)
                    and slot < row[2] and (expected_amount is None or row[3] == expected_amount)
                    and (expected_slots is None or row[2] == expected_slots), "reservation_invalid")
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
    cost = bound_flash_request(max_output_tokens)
    authority.reserve("pilot", request_id, cost, plan_hash)
    authority.claim("pilot", request_id, plan_hash, 0, expected_amount=cost, expected_slots=1)


def reserve_monitoring_plan(authority, run_id, plan_hash, output_bounds):
    require(isinstance(output_bounds, (tuple, list)) and 1 <= len(output_bounds) <= 120, "invalid_plan")
    total = sum(bound_flash_request(n) for n in output_bounds)
    authority.reserve("monitoring", run_id, total, plan_hash, slots=len(output_bounds))


def owner_authority(plan_hash):
    """Fixed owner vault, no implicit provisioning or alternate paid allowance.

    An owner-controlled, DPAPI-protected migration/approval binding is required.
    There is deliberately no command to grant approval in this release.
    Historical ledgers remain read-only reconciliation inputs until cutover.
    """
    from psyche.remote_crypto import protected_path, read_protected

    root = protected_path("remote-settings.dpapi").parent
    path = root / "prebeta-authority.dpapi"
    require(path.is_file() and not path.is_symlink() and not root.is_symlink(), "owner_approval_missing")
    try:
        binding = read_protected(path)
        fields = {"schema", "identity", "receipt", "approved_plans", "expires_at"}
        require(isinstance(binding, dict) and set(binding) == fields and binding["schema"] == 1
                and isinstance(binding["approved_plans"], list)
                and all(isinstance(p, str) and SHA.fullmatch(p) for p in binding["approved_plans"])
                and plan_hash in binding["approved_plans"]
                and datetime.now(timezone.utc) < datetime.fromisoformat(binding["expires_at"]),
                "owner_approval_missing_or_expired")
        ledger = Authority(root / "prebeta-admission.sqlite3", binding["identity"])
        with ledger.transaction() as (conn, _, suspended):
            require(not suspended and conn.execute("SELECT receipt FROM authority WHERE id=1").fetchone()
                    == (binding["receipt"],), "migration_receipt_mismatch")
        return ledger
    except Exception:
        raise AdmissionDenied("owner_authority_unavailable") from None


def tariff_identity():
    from psyche.llm.pilot_budget import RATES, PRICE_VALID_THROUGH, pricing_current
    require(pricing_current(), "pricing_expired")
    return {"rates": RATES[("deepseek", "deepseek-flash")], "valid_through": PRICE_VALID_THROUGH.isoformat()}


def pilot_plan_hash(provider, model, output_tokens):
    require((provider, model) == ("deepseek", "deepseek-flash"), "unsupported_paid_provider")
    return digest({"scope": "private-pilot", "provider": provider, "model": model,
                   "output_tokens": output_tokens, "full_context_bound": True, "tariff": tariff_identity()})


def reserve_pilot_transport(provider, model, output_tokens):
    """Production private-pilot boundary. The current price bound exceeds CAP."""
    plan_hash = pilot_plan_hash(provider, model, output_tokens)
    authority = owner_authority(plan_hash)
    reserve_pilot_request(authority, "pilot-" + uuid.uuid4().hex, plan_hash, output_tokens)


def native_tariff(plan):
    from integrations.n8n.connectors.provider_benchmark import normalize_plan
    plan = normalize_plan(plan)
    model = plan["profiles"][0]["model"]
    if diagnostic_contract(plan) or model != "deepseek-flash":
        from integrations.n8n.connectors.monitoring_deepseek import tariff_for
        return tariff_for(model)
    return tariff_identity()


def native_contract(plan, tariff=None):
    from integrations.n8n.connectors.provider_benchmark import normalize_plan, jobs_for, synthetic_prompt
    plan = normalize_plan(plan)
    require(plan["mode"] == "live" and all(
        p["provider"] == "deepseek" and p["model"] in {"deepseek-flash", "deepseek-v4-pro"} and p["thinking"] is False
        for p in plan["profiles"]), "unsupported_paid_provider")
    models = {p["model"] for p in plan["profiles"]}
    require(len(models) == 1, "unsupported_paid_provider")
    model = next(iter(models))
    diagnostic = diagnostic_contract(plan)
    tariff = tariff if tariff is not None else native_tariff(plan)
    bounds = [plan["max_output_tokens"]] * len(jobs_for(plan))
    # The generated run ID identifies the reservation, while the owner approves
    # the bounded workload. Quotes and dispatches generate different run IDs.
    contract = {k: v for k, v in plan.items() if k != "run_id"}
    if diagnostic:
        # Match the existing DeepSeek evaluation transport's UTF-8 byte bound
        # and framing allowance. The wire validator accepts only these prompts.
        prompts = [synthetic_prompt(job["probe"]) for job in jobs_for(plan)]
        return digest({"scope": "native-diagnostic-v2", "plan": contract, "prompts": prompts,
                       "framing_allowance": 4096, "tariff": tariff}), bounds
    return digest({"scope": "native-monitoring", "plan": plan, "full_context_bound": True,
                   "tariff": tariff}), bounds


def diagnostic_contract(plan):
    return (plan["run_id"].startswith("n8n-local-") and len(plan["profiles"]) == 1
            and plan["probes"] in (["generation"], ["generation", "streaming", "structured"])
            and plan["repetitions"] == 1 and plan["max_output_tokens"] == 64
            and plan["timeout_seconds"] == 30 and plan["baseline_run_id"] is None)


def native_cost(plan, bounds, tariff=None):
    model = plan["profiles"][0]["model"]
    if diagnostic_contract(plan):
        from integrations.n8n.connectors.provider_benchmark import jobs_for, synthetic_prompt
        tariff = tariff if tariff is not None else native_tariff(plan)
        jobs = jobs_for(plan)
        require(len(jobs) == len(bounds), "invalid_output_bound")
        return sum((len(synthetic_prompt(job["probe"]).encode("utf-8")) + 4096) * tariff["input"]
                   + n * tariff["output"] for job, n in zip(jobs, bounds))
    if model == "deepseek-flash":
        return sum(bound_flash_request(n) for n in bounds)
    tariff = tariff if tariff is not None else native_tariff(plan)
    require(all(type(n) is int and 0 < n <= 393216 for n in bounds), "invalid_output_bound")
    return sum(1_048_576 * tariff["input"] + n * tariff["output"] for n in bounds)


def shared_native_quote(plan):
    try:
        tariff = native_tariff(plan)
        plan_hash, bounds = native_contract(plan, tariff)
        cost = native_cost(plan, bounds, tariff)
        if cost > CAP:
            return False
        state = owner_authority(plan_hash).status()
        return not state["suspended"] and cost <= state["remaining_nano_usd"]
    except (AdmissionDenied, ValueError, OSError, TypeError, KeyError):
        return False


def reserve_native_transport(plan):
    tariff = native_tariff(plan)
    plan_hash, bounds = native_contract(plan, tariff)
    total = native_cost(plan, bounds, tariff)
    require(total <= CAP, "shared_cap_exceeded")
    owner_authority(plan_hash).reserve("monitoring", plan["run_id"], total, plan_hash, slots=len(bounds))


def claim_native_transport(plan, slot):
    tariff = native_tariff(plan)
    plan_hash, bounds = native_contract(plan, tariff)
    total = native_cost(plan, bounds, tariff)
    require(total <= CAP, "shared_cap_exceeded")
    owner_authority(plan_hash).claim("monitoring", plan["run_id"], plan_hash, slot,
                                     expected_amount=total, expected_slots=len(bounds))
