"""Local-only reconciliation of abandoned native browser runs.

This never resubmits, logs into, or navigates a browser and does not infer a
remote response from an absent lock. An operator must independently verify
that the previous browser is idle and old unguarded workers have stopped.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import time

from integrations.n8n.connectors import monitoring_browser_lease as lease
from integrations.n8n.connectors import monitoring_model_evaluation as model

TERMINAL = {"success", "error", "canceled", "crashed"}


def execution_for(run_id):
    match = re.fullmatch(r"n8n-(live-safety|daily-provider|eval-[a-z0-9-]+)-([0-9]{1,20})-[0-9]{13}", run_id)
    if not match or (match[1] not in {"live-safety", "daily-provider"} and match[1] not in model.KINDS):
        raise ValueError("invalid_browser_run_identity")
    return match[2]


def reconcile(client, run_id, *, confirmed_quiescent=False):
    """Abandon an exact terminal run, preserving uncertainty and all evidence.

    The caller's confirmation is a human attestation, not a measured browser
    property. The OS guard protects updated workers; old workers must already
    have been stopped. Future cases with this same identity cannot be replayed.
    """
    if confirmed_quiescent is not True:
        raise ValueError("operator_quiescence_confirmation_required")
    execution = execution_for(run_id)
    claim = model.claim_path()
    with lease.browser_gate(claim):
        if model.read(claim) != {"run_id": run_id}:
            raise ValueError("browser_claim_identity_mismatch")
        data = client.request("GET", "/api/v1/executions/" + execution,
                              query={"includeData": "false"})
        if (not isinstance(data, dict) or str(data.get("id")) != execution
                or data.get("status") not in TERMINAL
                or not isinstance(data.get("stoppedAt"), str) or not data["stoppedAt"]):
            raise ValueError("n8n_terminal_execution_not_verified")
        if lease.browser_session_lock() != "none_observed":
            raise ValueError("textgenhub_session_lock_present_or_unavailable")
        record = lease.recovery_record(claim, run_id)
        record.parent.mkdir(exist_ok=True)
        if record.parent.is_symlink():
            raise ValueError("invalid_browser_reconciliation_path")
        evidence = {"schema_version": 1, "run_id": run_id, "execution_id": execution,
                    "n8n_status": data["status"], "disposition": "abandoned_inconclusive",
                    "operator_confirmed_quiescence": True,
                    "remote_completion_verified": False, "replay_permitted": False}
        if record.exists():
            prior = model.read(record)
            if set(prior) != set(evidence) | {"recorded_ms"} or any(prior[k] != v for k, v in evidence.items()):
                raise ValueError("browser_reconciliation_record_mismatch")
        else:
            evidence["recorded_ms"] = time.time_ns() // 1_000_000
            model.exclusive(record, evidence)
        # Re-check external lock after writing the tombstone. An absent lock
        # is still not evidence of remote completion.
        if lease.browser_session_lock() != "none_observed":
            raise ValueError("textgenhub_session_lock_present_or_unavailable")
        if model.read(claim) != {"run_id": run_id}:
            raise ValueError("browser_claim_identity_mismatch")
        claim.unlink()
        return model.read(record)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--port", type=int, default=5678)
    parser.add_argument("--confirm-quiescent-and-abandon", action="store_true")
    args = parser.parse_args()
    if not args.confirm_quiescent_and_abandon:
        parser.error("Verify browser idleness and stop old workers; explicitly confirm abandonment")
    try:
        from integrations.n8n.connectors.monitoring_direct import N8n
        key = os.environ.get("PSYCHE_N8N_API_KEY") or getpass.getpass("Local n8n API key: ")
        report = reconcile(N8n(args.port, key), args.run_id, confirmed_quiescent=True)
        print(json.dumps(report, allow_nan=False))
        return 0
    except Exception:
        print('{"error":"browser_reconciliation_denied_or_unavailable"}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
