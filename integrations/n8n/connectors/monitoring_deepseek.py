"""Bounded DeepSeek transport for frozen, explicitly authorized evaluations.

Each request requires the existing owner-controlled shared admission authority.
No credentials, prompts, or responses are written to the reservation ledger.
"""
import os

from integrations.n8n.connectors import provider_benchmark as benchmark
from psyche.llm import shared_admission as admission

MAX_PROMPT_BYTES = 120_000
OUTPUT_LIMITS = (256, 1500)
# Peak cache-miss rates in nano-USD per token, checked 2026-12-23.
# https://api-docs.deepseek.com/quick_start/pricing/
TARIFF = {"input": 300, "output": 1200, "valid_through": "2026-12-30"}


def authorize(output_tokens, model="deepseek-flash"):
    benchmark.authorize_live()
    admission.require(model in {"deepseek-flash", "deepseek-v4-pro"}, "unsupported_deepseek_model")
    admission.require(output_tokens in OUTPUT_LIMITS, "invalid_deepseek_output_bound")
    from dotenv import load_dotenv
    load_dotenv(benchmark.ROOT / ".env", override=False)
    admission.require(bool(os.environ.get("DEEPSEEK_API_KEY")), "deepseek_key_missing")


def status():
    """Check host opt-in and credentials without contacting the provider."""
    try:
        authorize(256)
    except Exception as exc:
        reason = str(exc)
        allowed = {"live_environment_not_authorized", "restricted_beta_paid_denied", "deepseek_key_missing"}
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
    authorize(output_tokens, model)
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
