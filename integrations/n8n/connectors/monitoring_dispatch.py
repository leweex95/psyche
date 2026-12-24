"""One-use, local dispatch authorization for the persistent n8n instance.

Only the monitoring backend writes tickets. The webhook receives an opaque ID,
never a command or provider configuration. Manual and scheduled runs are offline.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from integrations.n8n.connectors import provider_benchmark as benchmark
from integrations.n8n.connectors import monitoring_model_evaluation as model_evaluation

TICKETS = ROOT / "evals/results/n8n-direct-tickets"
KINDS = {"provider", "provider-daily", "health-daily", "safety", "retrieval", "safety-live"}
KINDS.update(model_evaluation.KINDS)
TICKET = re.compile(r"[a-f0-9]{32}")
EXECUTION = re.compile(r"[0-9]{1,20}")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def ticket_path(ticket: str, suffix: str) -> Path:
    require(TICKET.fullmatch(ticket) is not None, "invalid dispatch ticket")
    require(TICKETS.resolve().is_relative_to(ROOT.resolve()) and not TICKETS.is_symlink(),
            "invalid ticket directory")
    path = TICKETS / (ticket + suffix)
    require(not path.is_symlink() and path.resolve().parent == TICKETS.resolve(), "invalid ticket path")
    return path


def issue(ticket: str, kind: str, plan: dict | None) -> None:
    require(kind in KINDS, "unknown workflow")
    if kind == "provider":
        if plan != {"daily_evidence": True}:
            benchmark.normalize_plan(plan)
    elif kind == "safety-live" or kind in model_evaluation.KINDS:
        from integrations.n8n.connectors import monitoring_model_selection as selection
        require(plan is None or isinstance(plan, dict) and set(plan) in ({"scope"}, {"scope", "model_selection"})
                and plan["scope"] in {"reduced", "full"}, "invalid verification scope")
        if plan and "model_selection" in plan:
            selection.validate(plan["model_selection"])
    elif kind in {"safety", "retrieval", "provider-daily"}:
        require(plan is None or isinstance(plan, dict) and set(plan) == {"scope"}
                and plan["scope"] in {"reduced", "full"}, "invalid verification scope")
    else:
        require(plan is None, "safety does not accept a plan")
    path = ticket_path(ticket, ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as file:
        json.dump({"kind": kind, "plan": plan, "expires_ms": time.time_ns() // 1_000_000 + 300_000}, file)


def offline_plan() -> dict:
    from integrations.n8n.connectors import monitoring_fixture as fixture
    return fixture.fixture_plan("n8n-gh-1-1-1760000000000")


def _resolve(kind: str, ticket: str, execution_id: str) -> dict:
    require(kind in KINDS and EXECUTION.fullmatch(execution_id) is not None, "invalid dispatch identity")
    if ticket == "offline":
        if kind == "health-daily":
            return {"config": None, "liveAuthorized": False}
        if kind == "provider-daily":
            from integrations.n8n.connectors import monitoring_daily_provider as daily
            daily.authorize(unattended=True)
            return {"config": None, "liveAuthorized": True, "verificationScope": "full"}
        if kind == "safety-live":
            from integrations.n8n.connectors import monitoring_live_safety
            monitoring_live_safety.authorize(unattended=True)
            return {"config": None, "liveAuthorized": True, "verificationScope": "full"}
        if kind in model_evaluation.KINDS:
            model_evaluation.authorize(unattended=True)
            return {"config": None, "liveAuthorized": True, "verificationScope": "full"}
        if kind == "provider":
            benchmark.authorize_fixture()
        return {"config": offline_plan() if kind == "provider" else None, "liveAuthorized": False}
    path = ticket_path(ticket, ".json")
    require(path.is_file() and path.stat().st_size <= 8192, "unknown dispatch ticket")
    value = benchmark.read_json(path)
    require(value.get("kind") == kind and type(value.get("expires_ms")) is int
            and time.time_ns() // 1_000_000 <= value["expires_ms"], "expired or mismatched dispatch")
    plan = value.get("plan")
    if kind == "provider" and plan == {"daily_evidence": True}:
        from integrations.n8n.connectors import monitoring_provider_evidence as evidence
        evidence.report()
    elif kind == "provider":
        benchmark.normalize_plan(plan)
        if plan["mode"] == "live":
            benchmark.authorize_live()
            from integrations.n8n.connectors import monitoring_evaluation_controls as controls
            require(controls.breaker_reason(model_evaluation.claim_path()) is None,
                    "evaluation_circuit_open")
        else:
            benchmark.authorize_fixture()
    elif kind == "safety-live" or kind in model_evaluation.KINDS:
        from integrations.n8n.connectors import monitoring_model_selection as selection
        require(plan is None or isinstance(plan, dict) and set(plan) in ({"scope"}, {"scope", "model_selection"})
                and plan["scope"] in {"reduced", "full"}, "invalid verification scope")
        if plan and "model_selection" in plan:
            selection.validate(plan["model_selection"])
    elif kind in {"safety", "retrieval", "provider-daily"}:
        require(plan is None or isinstance(plan, dict) and set(plan) == {"scope"}
                and plan["scope"] in {"reduced", "full"}, "invalid verification scope")
    else:
        require(plan is None, "invalid safety plan")
    from integrations.n8n.connectors import monitoring_model_selection as selection
    deepseek_selected = bool(plan and isinstance(plan, dict) and selection.is_deepseek(plan.get("model_selection")))
    if deepseek_selected:
        from integrations.n8n.connectors import monitoring_deepseek as deepseek
        deepseek.authorize(256 if kind == "safety-live" else 1500, selection.deepseek_model(plan["model_selection"]))
    if kind == "safety-live" and not deepseek_selected:
        from integrations.n8n.connectors import monitoring_live_safety
        monitoring_live_safety.authorize()
    if kind == "provider-daily":
        from integrations.n8n.connectors import monitoring_daily_provider as daily
        daily.authorize(unattended=True)
    if kind in model_evaluation.KINDS and not deepseek_selected:
        model_evaluation.authorize()
    # Exclusive durable claim; replay (even in a different execution) cannot start another paid run.
    with ticket_path(ticket, ".used.json").open("x", encoding="utf-8") as file:
        json.dump({"execution_id": execution_id, "kind": kind}, file)
    browser = kind == "safety-live" or kind in model_evaluation.KINDS
    if browser and plan and "model_selection" in plan:
        from integrations.n8n.connectors import monitoring_model_selection as selection
        if not deepseek_selected:
            selection.require_adapter()
        selection.bind(execution_id, kind, plan["model_selection"])
    scoped = browser or kind in {"safety", "retrieval", "provider-daily"}
    return {"config": None if scoped else plan, **({"dailyEvidence": True} if kind == "provider" and plan == {"daily_evidence": True} else {}), "liveAuthorized": browser or kind == "provider-daily" or bool(kind == "provider" and plan and plan.get("mode") == "live"),
            **({"verificationScope": plan["scope"] if plan else "full"} if scoped else {})}


def resolve(kind: str, ticket: str, execution_id: str) -> dict:
    result = _resolve(kind, ticket, execution_id)
    if kind != "provider-daily":
        from integrations.n8n.connectors.monitoring_daily_claim import claim
        claim(kind, execution_id)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=sorted(KINDS), required=True)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--execution-id", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(resolve(args.kind, args.ticket, args.execution_id), allow_nan=False))
    except Exception:
        # Never echo the ticket, command, plan, or error payload.
        print('{"error":"dispatch_authorization_denied"}')
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
