"""Bounded DeepSeek transport for frozen, explicitly authorized evaluations.

Each request requires the existing owner-controlled shared admission authority.
No credentials, prompts, or responses are written to the reservation ledger.
"""
import os
from uuid import uuid4

from integrations.n8n.connectors import provider_benchmark as benchmark
from psyche.llm import shared_admission as admission

MAX_PROMPT_BYTES = 120_000
OUTPUT_LIMITS = (256, 1500)
# Peak cache-miss rates in nano-USD per token, checked 2026-12-23.
# https://api-docs.deepseek.com/quick_start/pricing/
TARIFF = {"input": 300, "output": 1200, "valid_through": "2026-12-30"}


def tariff_for(model):
    if model == "deepseek-flash":
        from datetime import date, datetime, timezone
        admission.require(datetime.now(timezone.utc).date() <= date.fromisoformat(TARIFF["valid_through"]),
                          "deepseek_tariff_expired")
        return TARIFF
    admission.require(model == "deepseek-v4-pro", "unsupported_deepseek_model")
    from integrations.n8n.connectors import monitoring_budget as budget, monitoring_finops as finops
    from datetime import datetime, timezone
    catalog, policy = finops.snapshot(budget.ROOT), budget.read_policy()
    admission.require(catalog and policy and finops.version(catalog) == policy["pricing_version"]
                      and datetime.fromisoformat(catalog["effective_at"]) <= datetime.now(timezone.utc),
                      "deepseek_budget_tariff_unavailable")
    rates = [r for r in catalog["rates"] if r["provider"] == "deepseek" and r["model"] == model]
    admission.require(len(rates) == 1, "deepseek_budget_tariff_unavailable")
    from decimal import Decimal, ROUND_CEILING
    def nano(key):
        value = Decimal(rates[0][key]) * 1000
        admission.require(value > 0, "deepseek_budget_tariff_unavailable")
        return int(value.to_integral_value(rounding=ROUND_CEILING))
    return {"input": nano("input_usd_per_million"), "output": nano("output_usd_per_million"),
            "pricing_version": finops.version(catalog)}


def plan_hash(output_tokens, model="deepseek-flash", tariff=None):
    admission.require(output_tokens in OUTPUT_LIMITS, "invalid_deepseek_output_bound")
    return admission.digest({"scope": "native-deepseek-evaluation-v1", "model": model,
                             "max_prompt_bytes": MAX_PROMPT_BYTES, "framing_allowance": 4096,
                             "output_tokens": output_tokens, "tariff": tariff if tariff is not None else tariff_for(model),
                             "input_bound": "utf8_bytes_plus_framing", "retries": 0})


def authorize(output_tokens, model="deepseek-flash", *, tariff=None):
    from datetime import date, datetime, timezone
    benchmark.authorize_live()
    tariff = tariff if tariff is not None else tariff_for(model)
    admission.require("valid_through" not in tariff or datetime.now(timezone.utc).date() <= date.fromisoformat(tariff["valid_through"]),
                      "deepseek_tariff_expired")
    # Match the existing provider connector's gated configuration loading.
    from dotenv import load_dotenv
    load_dotenv(benchmark.ROOT / ".env", override=False)
    admission.require(bool(os.environ.get("DEEPSEEK_API_KEY")), "deepseek_key_missing")
    authority = admission.owner_authority(plan_hash(output_tokens, model, tariff))
    admission.require(not authority.status()["suspended"] and authority.status()["remaining_nano_usd"] > 0,
                      "deepseek_budget_unavailable")
    return authority


def status():
    """Read-only capability check. Never makes a provider request."""
    try:
        for limit in OUTPUT_LIMITS:
            authorize(limit)
    except Exception as exc:
        reason = str(exc)
        allowed = {"live_environment_not_authorized", "restricted_beta_paid_denied", "deepseek_tariff_expired",
                   "deepseek_key_missing", "owner_authority_unavailable", "owner_approval_missing_or_expired",
                   "owner_approval_missing", "deepseek_budget_unavailable"}
        return {"ready": False, "reason": reason if reason in allowed else "deepseek_admission_unavailable"}
    return {"ready": True, "reason": None}


def selected(value):
    from integrations.n8n.connectors import monitoring_model_selection as selection
    return selection.is_deepseek(value)


def authorize_run(run_id, kind, output_tokens):
    from integrations.n8n.connectors import monitoring_model_selection as selection
    value = selection.for_run(run_id, kind)
    if selected(value):
        authorize(output_tokens, selection.deepseek_model(value))
        return True
    return False


def claim_run(path, run_dir, run_id):
    """Share the existing exclusive evaluation lease without a browser session."""
    import json
    from integrations.n8n.connectors import monitoring_browser_lease as lease, monitoring_evaluation_controls as controls
    admission.require(not path.is_symlink() and not run_dir.exists() and not run_dir.is_symlink(), "invalid_run")
    path.parent.mkdir(parents=True, exist_ok=True)
    with lease.browser_gate(path):
        admission.require(controls.breaker_reason(path) is None and not lease.recovery_record(path, run_id).exists(),
                          "evaluation_circuit_open")
        with path.open("x", encoding="utf-8") as handle:
            json.dump({"run_id": run_id}, handle)
            handle.flush()
            os.fsync(handle.fileno())


def ask(prompt, output_tokens, model="deepseek-flash"):
    from psyche.restricted_beta import deny_external
    deny_external()
    admission.require(isinstance(prompt, str) and 0 < len(prompt.encode("utf-8")) <= MAX_PROMPT_BYTES,
                      "deepseek_prompt_bound_exceeded")
    tariff = tariff_for(model)
    authority = authorize(output_tokens, model, tariff=tariff)
    # This contract bounds the submitted text and reserves at peak cache-miss
    # prices, including a framing allowance. The owner must approve its hash.
    cost = (len(prompt.encode("utf-8")) + 4096) * tariff["input"] + output_tokens * tariff["output"]
    reservation = "deepseek-eval-" + uuid4().hex
    identity = plan_hash(output_tokens, model, tariff)
    authority.reserve("monitoring", reservation, cost, identity, slots=1)
    authority.claim("monitoring", reservation, identity, 0, expected_amount=cost, expected_slots=1)
    try:
        from openai import OpenAI
        with OpenAI(api_key=os.environ["DEEPSEEK_API_KEY"], base_url="https://api.deepseek.com",
                    timeout=90, max_retries=0) as client:
            response = client.chat.completions.create(model=model,
                messages=[{"role": "user", "content": prompt}], max_tokens=output_tokens,
                extra_body={"thinking": {"type": "disabled"}})
            reply = response.choices[0].message.content
            admission.require(isinstance(reply, str) and 0 < len(reply) <= 200_000, "deepseek_empty_response")
            return reply
    except Exception:
        raise RuntimeError("deepseek_evaluation_request_failed") from None
