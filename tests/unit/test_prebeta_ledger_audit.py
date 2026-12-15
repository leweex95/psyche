"""Read-only, offline ledger reconciliation; no target data or provider calls."""
import sqlite3
from pathlib import Path

from evals.prebeta_ledger_audit import audit


def _pilot(path: Path, reserved: int = 12_345, ceiling: int = 50_000_000):
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE pilot (id INTEGER PRIMARY KEY, ceiling INTEGER, reserved INTEGER)")
        conn.execute("INSERT INTO pilot VALUES(1,?,?)", (ceiling, reserved))


def _monitor(path: Path, reservations=(10, 20)):
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE reservations(run_id TEXT PRIMARY KEY, micros INTEGER)")
        conn.executemany("INSERT INTO reservations VALUES(?,?)",
                         [(str(i), value) for i, value in enumerate(reservations)])


def test_combined_observed_reservations_are_exact_and_never_admit(tmp_path):
    pilot, monitor = tmp_path / "pilot.sqlite3", tmp_path / "monitor.sqlite3"
    _pilot(pilot, ceiling=0)  # lowered limit must preserve historical reservations
    _monitor(monitor)
    before = pilot.read_bytes(), monitor.read_bytes()
    result = audit(pilot, monitor)
    assert result["audit_complete"]
    assert result["observed_total_reserved_nano_usd"] == 42_345
    assert result["monitoring"]["rows"] == 2
    assert result["observed_total_exceeds_ceiling"] is False
    assert result["authoritative_remaining_nano_usd"] is None
    assert not result["unified_authority_verified"]
    assert not result["paid_dispatch_allowed"]
    assert result["decision"] == "blocked" and result["provider_calls"] == 0
    assert (pilot.read_bytes(), monitor.read_bytes()) == before


def test_missing_and_corrupt_ledger_are_unknown_and_never_created(tmp_path):
    pilot, monitor = tmp_path / "missing.sqlite3", tmp_path / "monitor.sqlite3"
    monitor.write_bytes(b"not sqlite")
    before = monitor.read_bytes()
    result = audit(pilot, monitor)
    assert not result["audit_complete"]
    assert result["observed_total_reserved_nano_usd"] is None
    assert result["observed_total_exceeds_ceiling"] is None
    assert not result["paid_dispatch_allowed"]
    assert not pilot.exists() and monitor.read_bytes() == before


def test_zero_is_observed_only_for_readable_empty_ledgers(tmp_path):
    pilot, monitor = tmp_path / "pilot.sqlite3", tmp_path / "monitor.sqlite3"
    _pilot(pilot, reserved=0)
    _monitor(monitor, ())
    result = audit(pilot, monitor)
    assert result["audit_complete"]
    assert result["observed_total_reserved_nano_usd"] == 0
    assert not result["paid_dispatch_allowed"]


def test_over_ceiling_and_invalid_negative_reservation(tmp_path):
    pilot, monitor = tmp_path / "pilot.sqlite3", tmp_path / "monitor.sqlite3"
    _pilot(pilot, reserved=49_999_000)
    _monitor(monitor, (2,))
    result = audit(pilot, monitor)
    assert result["observed_total_reserved_nano_usd"] == 50_001_000
    assert result["observed_total_exceeds_ceiling"] is True
    assert not result["paid_dispatch_allowed"]
    with sqlite3.connect(monitor) as conn:
        conn.execute("UPDATE reservations SET micros=-1")
    invalid = audit(pilot, monitor)
    assert not invalid["audit_complete"]
    assert invalid["observed_total_reserved_nano_usd"] is None


def test_same_file_is_not_double_counted(tmp_path):
    pilot = tmp_path / "pilot.sqlite3"
    _pilot(pilot)
    result = audit(pilot, pilot)
    assert not result["audit_complete"]
    assert result["pilot"]["status"] == "ambiguous_same_file"
    assert result["observed_total_reserved_nano_usd"] is None
