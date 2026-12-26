"""Run each registered daily workflow once when the local n8n host is available."""
import argparse
import logging
from logging.handlers import RotatingFileHandler
import os
import sqlite3
import time
from urllib.request import ProxyHandler, build_opener

from integrations.n8n.connectors import monitoring_daily_claim as claims
from integrations.n8n.connectors import monitoring_direct as direct
from integrations.n8n.connectors import monitoring_model_evaluation as models
from integrations.n8n.connectors import monitoring_live_safety as safety
from integrations.n8n.connectors import monitoring_daily_provider as daily

log = logging.getLogger("psyche.daily_scheduler")


def initialize_claims(monitor):
    """Seed a new ledger from complete n8n history before any dispatch."""
    if claims.DB.is_file():
        return
    raw, limited = monitor.client.executions()
    if limited:
        raise ValueError("complete_execution_history_required")
    kinds = {reg["id"]: kind for kind, reg in monitor.history.registration().items()}
    records = []
    for execution in raw:
        row = direct.metadata(execution)
        if row["workflow_id"] not in kinds:
            continue
        if row["status"] in {"new", "running", "waiting", "unknown"} or row["started_ms"] is None:
            raise ValueError("idle_execution_history_required")
        records.append((kinds[row["workflow_id"]], row["started_ms"], row["id"]))
    claims.initialize(records)


def plan_for(kind):
    if kind == "provider-daily":
        daily.authorize(unattended=True)
        return {"mode": kind, "authorized": True}
    if kind == "safety-live":
        safety.authorize(unattended=True)
        return {"mode": kind, "authorized": True}
    if kind in models.KINDS:
        models.authorize(unattended=True)
        return {"mode": kind, "authorized": True}
    if kind in {"safety", "retrieval", "health-daily"}:
        return {"mode": kind}
    if kind == "provider":
        from integrations.n8n.connectors import monitoring_provider_evidence as evidence
        evidence.report()  # Wait for the authoritative daily probe; never repeat it.
        return {"mode": "provider-daily-evidence"}
    return None


def tick(monitor, *, provider_only=False):
    """One read/dispatch pass. Monitor.launch reserves before sending a webhook."""
    accepted = []
    for kind, reg in sorted(monitor.history.registration().items(), key=lambda item: (item[0] != "provider-daily", item[0])):
        if provider_only and kind != "provider-daily":
            continue
        if not reg["schedule"] or not claims.available(kind):
            continue
        workflow = monitor.workflows.get(reg["id"]) or {}
        if not workflow.get("managed") or not workflow.get("active"):
            continue
        if any(n["type"] == "n8n-nodes-base.scheduleTrigger" for n in workflow["graph"]["nodes"]):
            continue  # Never race a still-active native schedule.
        try:
            plan = plan_for(kind)
            if plan is None:
                continue
            monitor.launch({"workflow_id": reg["id"], "plan": plan}, queued=True)
            log.info("Daily launch accepted for %s", kind)
            accepted.append(kind)
        except (ValueError, OSError):
            # Preflight failures can be checked again. A reserved or uncertain
            # dispatch stays consumed and cannot issue another webhook.
            log.warning("Daily launch deferred or reserved for %s", kind)
            continue
    return accepted


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=5678)
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--provider-only", action="store_true")
    args = parser.parse_args()
    if os.environ.get("PSYCHE_N8N_DAILY_AUTOMATION") != "1":
        return 2
    direct.STORE.mkdir(parents=True, exist_ok=True)
    from integrations.n8n.connectors.monitoring_browser_lease import browser_gate
    try:
        with browser_gate(direct.STORE / "daily-scheduler"):
            return serve(args)
    except FileExistsError:
        return 0


def serve(args):
    from psyche.remote_crypto import protected_path, read_protected
    handler = RotatingFileHandler(direct.STORE / "daily-scheduler.log", maxBytes=256_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    monitor = direct.Monitor(args.port, allow_live=True)
    opener = build_opener(ProxyHandler({}))
    while True:
        try:
            with opener.open(f"http://127.0.0.1:{args.port}/healthz/readiness", timeout=3):
                pass
            if monitor.client is None:
                # The monitor may not have been connected on first startup.
                # Keep watching until its protected key has been saved.
                key = read_protected(protected_path("n8n-monitoring.dpapi"))
                if not key or not key.get("api_key"):
                    log.warning("Daily scheduler waiting for monitor connection")
                    if not args.watch:
                        return 2
                    time.sleep(60)
                    continue
                monitor.connect(key["api_key"])
            else:
                monitor.sync()
            if monitor.error is None and not monitor.limited:
                initialize_claims(monitor)
                tick(monitor, provider_only=args.provider_only)
        except (ValueError, OSError, sqlite3.Error):
            log.warning("Local scheduler waiting for n8n or its daily claim store")
        except Exception:
            # Keep polling after an unexpected local failure. Do not log secrets
            # or retry a reserved dispatch; the durable claim remains authoritative.
            log.error("Local scheduler pass failed; awaiting next poll")
        if not args.watch:
            return 0
        time.sleep(60)


if __name__ == "__main__":
    raise SystemExit(main())
