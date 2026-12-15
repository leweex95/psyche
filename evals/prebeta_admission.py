"""Offline pre-beta admission evidence, not a billing estimate or authorization.

The legacy 4V.R live CLI predates the shared cumulative acceptance gate. Do
not open an SDK provider or workspace from its --execute path until there is
an explicitly approved, fully bounded runner with one authoritative ledger.
"""
from __future__ import annotations

import argparse
import json

from psyche.llm import pilot_budget
from integrations.n8n.connectors.monitoring_budget import CONTEXT_LIMITS

PHASE_CASES = {"heldout-baseline": 30, "heldout-revised": 30, "original-revised": 60}
TARGET = ("deepseek", "deepseek-flash")


def report(phase="all"):
    if phase not in (*PHASE_CASES, "all"):
        raise ValueError("unknown frozen acceptance phase")
    count = sum(PHASE_CASES.values()) if phase == "all" else PHASE_CASES[phase]
    rate = pilot_budget.RATES.get(TARGET)
    context = CONTEXT_LIMITS.get(TARGET)
    current = pilot_budget.pricing_current()
    # Full-context input reservation only. Output, retries, actual ledger
    # state, other suites and final approved model/prompt are not included.
    # This is a conservative POLICY reservation floor, not actual billed usage.
    floor = context * rate[0] if rate and context and current else None
    exceeds = floor is not None and floor > pilot_budget.MAX_NANODOLLARS
    reasons = ["explicit_paid_release_authorization_missing",
               "unified_cumulative_ledger_not_verified",
               "full_acceptance_plan_not_approved"]
    if floor is None:
        reasons.append("current_conservative_tariff_bound_unavailable")
    elif exceeds:
        reasons.append("single_full_context_input_reservation_exceeds_cumulative_cap")
    return {"schema_version": 1, "phase": phase, "frozen_extraction_case_count": count,
            "provider": TARGET[0], "model": TARGET[1], "pricing_valid_through": pilot_budget.PRICE_VALID_THROUGH.isoformat(),
            "pricing_current": current, "context_token_ceiling": context,
            "cumulative_ceiling_nano_usd": pilot_budget.MAX_NANODOLLARS,
            "one_call_input_reservation_floor_nano_usd": floor,
            "one_call_per_case_input_reservation_scenario_nano_usd": None if floor is None else floor * count,
            "full_acceptance_quote_nano_usd": None, "actual_cost_nano_usd": None,
            "remaining_budget_nano_usd": None, "provider_calls": 0, "paid_dispatch_allowed": False,
            "decision": "blocked", "reasons": reasons}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=(*PHASE_CASES, "all"), default="all")
    args = parser.parse_args()
    print(json.dumps(report(args.phase), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
