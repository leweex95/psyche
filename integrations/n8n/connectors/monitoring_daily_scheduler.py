"""Run each registered daily workflow once when the local n8n host is available."""
import argparse
import os
import time
from urllib.request import ProxyHandler, build_opener

from integrations.n8n.connectors import monitoring_daily_claim as claims
from integrations.n8n.connectors import monitoring_direct as direct
from integrations.n8n.connectors import monitoring_model_evaluation as models
from integrations.n8n.connectors import monitoring_live_safety as safety
from integrations.n8n.connectors import monitoring_daily_provider as daily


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
    # The legacy provider benchmark has a hard output-budget contract that
    # TextGenHub cannot enforce. Never silently substitute a paid API provider.
    return None


def tick(monitor):
    """One read/dispatch pass. Monitor.launch reserves before sending a webhook."""
    for kind, reg in sorted(monitor.history.registration().items(), key=lambda item: (item[0] != "provider-daily", item[0])):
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
            monitor.launch({"workflow_id": reg["id"], "plan": plan})
            # The next pass waits for the active execution to finish.
            return kind
        except (ValueError, OSError):
            # Preflight failures can be checked again. A reserved or uncertain
            # dispatch stays consumed and cannot issue another webhook.
            continue
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=5678)
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    if os.environ.get("PSYCHE_N8N_DAILY_AUTOMATION") != "1":
        return 2
    from psyche.remote_crypto import protected_path, read_protected
    key = read_protected(protected_path("n8n-monitoring.dpapi"))["api_key"]
    monitor = direct.Monitor(args.port, allow_live=True)
    opener = build_opener(ProxyHandler({}))
    while True:
        try:
            with opener.open(f"http://127.0.0.1:{args.port}/healthz/readiness", timeout=3):
                pass
            if monitor.client is None:
                monitor.connect(key)
            else:
                monitor.sync()
            if monitor.error is None and not monitor.limited:
                tick(monitor)
        except (ValueError, OSError):
            pass
        if not args.watch:
            return 0
        time.sleep(60)


if __name__ == "__main__":
    raise SystemExit(main())
