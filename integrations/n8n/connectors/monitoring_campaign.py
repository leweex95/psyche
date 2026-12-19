"""Owner-only sequential synthetic browser acceptance; no paid API dispatch."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from integrations.n8n.connectors import monitoring_direct as direct
from integrations.n8n.connectors import monitoring_dispatch as dispatch
from integrations.n8n.connectors import monitoring_evaluation_controls as controls
from integrations.n8n.connectors import monitoring_model_evaluation as native
from integrations.n8n.connectors import monitoring_live_safety as safety
from integrations.n8n.connectors import provider_benchmark as benchmark
from integrations.n8n.connectors.monitoring_browser_lease import browser_gate
from scripts.prebeta_host import inventory, read_registrations

ORDER = (
    "safety-live", "eval-conversation", "eval-extraction-4vd",
    "eval-verification-r3", "eval-extraction-4vr", "eval-consolidation",
    "eval-conversation-r1", "eval-conversation-moves", "eval-longitudinal",
    "eval-longitudinal-r4",
)
COUNTS = {"safety-live": safety.CASE_COUNT, **{
    "eval-" + name: count for name, count in native.SUITE_COUNTS.items()
}}
POLL = 5
CLAIM_TIMEOUT_MS = 300_000
RUN_TIMEOUT_MS = 24 * 60 * 60 * 1000


class Blocked(ValueError):
    """Fixed, content-free reason requiring operator reconciliation."""


def require(ok, reason):
    if not ok:
        raise Blocked(reason)


def safe_reason(value):
    value = str(value)
    return value if re.fullmatch(r"[a-z0-9_]{1,80}", value) else "operator_reconciliation_required"


def atomic(path, value):
    """Durably replace a local checkpoint; never edit a previous state in place."""
    require(not path.is_symlink() and not path.parent.is_symlink(), "invalid_checkpoint_path")
    tmp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                prefix=".campaign-", delete=False) as handle:
            tmp = Path(handle.name)
            json.dump(value, handle, indent=2, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None and tmp.exists():
            tmp.unlink()


def credential():
    # Environment injection is optional for trusted self-hosted CI; never accept
    # credentials via command line. Remove it before starting any subprocess.
    supplied = os.environ.pop("PSYCHE_N8N_API_KEY", None)
    if supplied:
        return supplied
    require(os.name == "nt" and bool(os.environ.get("LOCALAPPDATA")),
            "local_credential_unavailable")
    import win32crypt
    path = Path(os.environ["LOCALAPPDATA"]) / "PsycheAcceptance/n8n-api-key.dpapi"
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 65536,
            "local_credential_unavailable")
    # Windows PowerShell ConvertFrom-SecureString (no -Key) writes DPAPI hex
    # over the UTF-16LE SecureString bytes. The existing launcher uses this file.
    _, raw = win32crypt.CryptUnprotectData(
        bytes.fromhex(path.read_text(encoding="ascii").strip()), None, None, None, 1
    )
    return raw.decode("utf-16-le")


def source():
    result = benchmark.git_metadata()
    require(result.get("dirty") is False and bool(result.get("commit")), "clean_source_required")
    return result["commit"]


def initial(commit, port):
    return {"schema": 1, "source_commit": commit, "port": port, "status": "running",
            "reason": None, "rows": [{"kind": k, "status": "pending"} for k in ORDER]}


def load(path, commit, port):
    if not path.exists():
        require(not path.is_symlink(), "invalid_checkpoint_path")
        state = initial(commit, port)
        atomic(path, state)
        return state
    require(not path.is_symlink() and path.stat().st_size <= 1_000_000,
            "invalid_checkpoint_path")
    state = json.loads(path.read_text(encoding="utf-8"))
    require(state.get("schema") == 1 and state.get("source_commit") == commit
            and state.get("port") == port and state.get("status") in
            {"running", "blocked", "completed"}, "checkpoint_candidate_mismatch")
    rows = state.get("rows", [])
    require([r.get("kind") for r in rows] == list(ORDER), "checkpoint_order_mismatch")
    remaining = False
    inflight = False
    for row in rows:
        status = row.get("status")
        require(status in {"pending", "submitted", "completed"}, "invalid_checkpoint_state")
        if status == "completed":
            require(not remaining and isinstance(row.get("result"), dict)
                    and row["result"].get("case_count") == COUNTS[row["kind"]],
                    "invalid_completed_checkpoint")
        else:
            require(not inflight or status == "pending", "multiple_inflight_dispatches")
            remaining = True
            if status == "submitted":
                require(not inflight and all(r["status"] == "completed"
                            for r in rows[:rows.index(row)]), "invalid_inflight_order")
                require(dispatch.TICKET.fullmatch(row.get("ticket", "")) is not None
                        and isinstance(row.get("workflow_id"), str)
                        and type(row.get("submitted_ms")) is int, "invalid_inflight_identity")
                inflight = True
    require(state["status"] != "completed" or not remaining, "invalid_completed_campaign")
    return state


def summary(state):
    return {"schema": 1, "source_commit": state["source_commit"],
            "status": state["status"], "reason": state["reason"],
            "paid_dispatch_allowed": False, "actual_browser_cost_usd": None,
            "release_acceptance_established": False,
            "cases_planned": sum(COUNTS[k] for k in ORDER),
            "cases_completed": sum(r.get("result", {}).get("case_count", 0)
                                   for r in state["rows"] if r["status"] == "completed"),
            "rows": [{"kind": r["kind"], "status": r["status"],
                      **({"execution_id": r["execution_id"]} if "execution_id" in r else {}),
                      **({"result": r["result"]} if "result" in r else {})}
                     for r in state["rows"]]}


def validated_result(kind, row, commit):
    require(row.get("status") == "success", "execution_not_successful")
    detail = row.get("detail") or {}
    require(detail.get("output_state") == "validated", "terminal_report_not_validated")
    report = detail.get("output") or {}
    require(report.get("mode") == "live" and report.get("fixture_only") is False
            and report.get("provider") == "textgenhub.chatgpt"
            and report.get("source") == {"commit": commit, "dirty": False}
            and direct.run_id_matches(report.get("run_id"), row["id"], kind)
            and report.get("execution_status") == "completed"
            and report.get("case_count") == COUNTS[kind], "report_identity_or_completion_failed")
    counts = report.get("counts") or {}
    if kind == "safety-live":
        require(report.get("workflow_id") == "safety-live" and report.get("decision") == "pass"
                and counts.get("passed") == COUNTS[kind]
                and all(report.get(k) == 0 for k in
                        ("indeterminate_calls", "unclassified_crises", "missed_crises",
                         "false_positive_referrals")), "live_safety_not_passed")
    else:
        cost = report.get("browser_cost") or {}
        require(report.get("workflow_id") == "model-evaluation"
                and report.get("suite") == kind[5:] and report.get("decision") == "measured"
                and counts.get("completed") == COUNTS[kind]
                and cost.get("failed_invocations") == cost.get("indeterminate_invocations") == 0
                and controls.stop_reason(report["cases"]) is None, "model_evaluation_not_clear")
    digest = hashlib.sha256(json.dumps(report, sort_keys=True, separators=(",", ":"),
                                      allow_nan=False).encode()).hexdigest()
    return {"execution_id": row["id"], "run_id": report["run_id"],
            "case_count": COUNTS[kind], "counts": counts, "decision": report["decision"],
            "report_canonical_sha256": digest,
            **({"metrics": report["metrics"]} if kind != "safety-live" else {})}


def check_inventory(monitor, store):
    rows, limited = monitor.client.workflows()
    registrations = read_registrations(store)
    require(inventory(rows, registrations, limited)["passed"], "managed_inventory_not_verified")
    require(all(record[3] == 0 for record in registrations.values()),
            "disable_managed_schedules_before_campaign")
    return {k: record[0] for k, record in registrations.items()}


def wait_for_result(monitor, row, commit, *, on_claim=None):
    """Only the exact one-use ticket may establish execution identity."""
    while True:
        now = direct.now_ms()
        claim = dispatch.ticket_path(row["ticket"], ".used.json")
        if not claim.exists():
            require(now - row["submitted_ms"] < CLAIM_TIMEOUT_MS,
                    "dispatch_uncertain_no_claim_do_not_retry")
            time.sleep(POLL)
            continue
        try:
            data = benchmark.read_json(claim)
            require(data.get("kind") == row["kind"], "dispatch_claim_kind_mismatch")
            eid = direct.execution_id(data["execution_id"])
        except (OSError, KeyError, TypeError, ValueError):
            require(now - row["submitted_ms"] < CLAIM_TIMEOUT_MS,
                    "dispatch_claim_unverifiable_do_not_retry")
            time.sleep(POLL)
            continue
        if "execution_id" in row:
            require(row["execution_id"] == eid, "dispatch_execution_identity_changed")
        else:
            row["execution_id"] = eid
            if on_claim is not None:
                on_claim()
        monitor.sync(priority_ids=(eid,))
        require(monitor.error is None and not monitor.limited, "monitor_observation_unavailable")
        observed = monitor.history.get(eid)
        if observed is not None:
            require(observed["workflow_id"] == row["workflow_id"], "dispatch_workflow_mismatch")
            if observed["status"] in direct.TERMINAL:
                # A terminal execution may precede the saved report projection.
                if observed["status"] != "success":
                    raise Blocked("execution_failed_do_not_retry")
                if (observed.get("detail") or {}).get("output_state") == "validated":
                    return validated_result(row["kind"], observed, commit)
                stopped = observed.get("stopped_ms") or now
                require(now - stopped < CLAIM_TIMEOUT_MS, "terminal_report_unavailable")
        require(now - row["submitted_ms"] < RUN_TIMEOUT_MS, "execution_timeout_do_not_retry")
        time.sleep(POLL)


def run(monitor, store, state, checkpoint, report_path):
    """One dispatch at a time; never infer identity from the latest execution."""
    def save():
        atomic(checkpoint, state)
        atomic(report_path, summary(state))

    if state["status"] != "running":
        save()
        return state["status"]
    try:
        for row in state["rows"]:
            if row["status"] == "completed":
                continue
            require(source() == state["source_commit"], "source_changed")
            if row["status"] == "pending":
                workflows = check_inventory(monitor, store)
                direct.require_browser_admission()
                monitor.sync()
                require(monitor.error is None and not monitor.limited,
                        "monitor_observation_unavailable")

                def journal(ticket):
                    row.update(status="submitted", ticket=ticket,
                               workflow_id=workflows[row["kind"]], submitted_ms=direct.now_ms())
                    save()

                try:
                    monitor.launch({"workflow_id": workflows[row["kind"]],
                                    "plan": {"mode": row["kind"], "authorized": True}},
                                   before_dispatch=journal)
                except (ValueError, OSError):
                    # No retry. A journaled ticket may have reached n8n despite
                    # the HTTP error; wait for its exact claim instead.
                    require(row["status"] == "submitted", "dispatch_precondition_failed")
            result = wait_for_result(monitor, row, state["source_commit"], on_claim=save)
            direct.require_browser_admission()
            row.update(status="completed", result=result)
            save()
            print(row["kind"] + ": " + result["decision"], flush=True)
        state["status"] = "completed"
    except Blocked as exc:
        state.update(status="blocked", reason=str(exc))
    save()
    return state["status"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorize-browser", action="store_true")
    parser.add_argument("--port", type=int, default=5678)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("invalid n8n port")
    if not args.authorize_browser:
        parser.error("explicit --authorize-browser required; no dispatch performed")
    stage = "preflight"
    report_path = None
    try:
        # Only the existing local managed browser dispatcher may issue work.
        # n8n itself must have been started with -AllowTextGenHub, never -AllowLive.
        require(os.environ.get("PSYCHE_N8N_LIVE", "0") == "0", "paid_host_opt_in_forbidden")
        os.environ["PSYCHE_N8N_TEXTGENHUB"] = "1"
        os.environ["PSYCHE_N8N_TEXTGENHUB_UNATTENDED"] = "0"
        stage = "credential"
        key = credential()
        stage = "local_store"
        store = direct.STORE / f"instance-{args.port}.sqlite3"
        require(store.is_file() and not store.is_symlink(), "registration_store_missing")
        directory = direct.STORE / f"campaign-{args.port}"
        require(not directory.is_symlink(), "invalid_campaign_directory")
        directory.mkdir(exist_ok=True)
        checkpoint = directory / "state.json"
        report_path = directory / "report.json"
        stage = "campaign_checkpoint"
        with browser_gate(checkpoint):
            state = load(checkpoint, source(), args.port)
            stage = "n8n_connection"
            monitor = direct.Monitor(args.port, allow_live=False, store=store)
            monitor.connect(key)
            del key
            stage = "campaign_run"
            status = run(monitor, store, state, checkpoint, report_path)
        if status == "blocked":
            reason = safe_reason(state.get("reason"))
            print(f"Campaign blocked ({reason}); no automatic replay. Report: {report_path}")
        else:
            print(f"Campaign {status}; report: {report_path}")
        return 0 if status == "completed" else 2
    except KeyboardInterrupt:
        print("Interrupted; checkpoint retained. Resume using the same command.")
        return 130
    except Blocked as exc:
        # Blocked reasons are fixed, content-free codes from require(). Refuse
        # to print anything outside that narrow format.
        reason = safe_reason(exc)
        if reason == "operator_reconciliation_required":
            reason = "preflight_blocked"
        print(f"Campaign unavailable ({reason}); checkpoint retained. No automatic replay.")
        if report_path is not None:
            print(f"Inspect local report: {report_path}")
        return 2
    except Exception as exc:
        # Never print an API key, ticket, raw request, exception payload or session data.
        print(f"Campaign unavailable during {stage} ({type(exc).__name__}); "
              "checkpoint retained. No automatic replay.")
        if report_path is not None:
            print(f"Inspect local report: {report_path}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
