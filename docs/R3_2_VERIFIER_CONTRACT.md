# R3.2 — Verifier response contract and context budgeting

Status: offline changes implemented and gated; synthetic live diagnostic complete. No R3.1/R4.1 full-suite rerun; no semantic, clinical, or acceptance claim.

## Live root cause (synthetic diagnostic)

Source: `evals/live_r3_contract_diagnostic.py`, 12 authored synthetic batches (30 candidates), executed against the configured provider (`deepseek-chat`) through production `ClaimVerifier`. Sanitized artifact: `evals/r3_2_contract_diagnostics.json` (no prompt text, no model content, no personal data).

| Run | Attempts | Response shape | Unresolved contract failures |
|---|---:|---|---:|
| Before fix | 12 | 11 × `{"results": [...]}`, 1 × flat `{"verdict", "reason", "type"}` | 30 / 30 candidates |
| After fix | 12 | 12 × `{"items": [...]}` canonical | 0 |

Confirmed provider drift (structure only):

- Envelope key `results` instead of `items` in 11/12 baseline responses.
- Verdict value sometimes under `label` or a boolean `supported` key; `verdict` absent.
- One single-candidate batch returned a bare verdict object instead of an envelope.
- `finish_reason` = `stop` in 12/12; no truncation. Latency ≤ 1.7 s.

Production defect: `VerificationBatchResponse` used `extra="ignore"` with `items` defaulting to `[]`. Any drifted envelope validated to an empty list, so `verify_many` reported `verification result count mismatch` for every batch while the response was structurally usable. This matches the R3.1 audit pattern (268/275 indeterminate, all with that one reason).

Observability defects found at the same time:

- Structured calls never copied usage, finish reason, or served model into telemetry.
- Requested `deepseek-chat` was served as `deepseek-flash` in every diagnostic call; no artifact recorded this before.
- Cost is not configured anywhere, so cost remains `None` rather than estimated.

## Implemented

Verifier (`src/psyche/memory/verification.py`):

- Explicit response contract appended to every request: exact `items` envelope, exact verdict count, required `candidate_index` echo, allowed verdict values, no alternate envelope keys.
- `ClaimVerificationVerdict` requires `candidate_index: int` and a canonical `verdict` literal; `VerificationBatchResponse.items` requires at least one item. Missing envelope/index/verdict now fails validation instead of defaulting.
- One-to-one mapping validates count, presence, duplicates, and index range; order-only responses are rejected.
- Bounded corrective retries: attempt 1, one same-batch corrective retry, then smaller-batch isolation (single-candidate final attempts). `CONTRACT_MAX_ATTEMPTS = 3`; `batch_size` now bounds initial batches.
- Terminal contract failures are quarantined with `verification contract failure after N attempts: <safe reason>` and `VerificationResult.failure_kind = "contract"`. Provider exceptions keep `failure_kind = "provider"` / `provider_error`. Genuine provider `indeterminate` has `failure_kind = None` — semantic and operational indeterminacy are distinguishable.
- `ClaimVerifier.last_structured_attempts` exposes per-attempt sanitized telemetry.

Provider (`src/psyche/llm/cloud.py`):

- `generate_structured` records `last_structured_call`: requested/served model, prompt/completion/total tokens, finish reason, latency, attempts (one HTTP request; SDK-internal retries are not observable), validation failures, `validation_ok`, `error_type`, and `cost_usd` (always `None`; no pricing table exists).
- `last_usage`, `last_finish_reason`, `last_served_model`, `last_requested_model` are now populated for structured calls.

Context assembly (`src/psyche/conversation/orchestrator.py`, `src/psyche/conversation/exploration.py`):

- `_fit_blocks` budgets complete records: a record either fits whole or is omitted, never spliced. Selection order is priority then retrieval order.
- Priorities: 0 = user boundaries (exploration and active context), 1 = corrected disclosures / previous answers / question lifecycle, 2 = working state (topic, objective, unresolved questions, hypotheses), 3 = supporting context.
- `ExplorationState.to_prompt_blocks()` supplies ordered blocks; `to_prompt_text()` preserves the historical rendering order for other callers.
- `ConversationOrchestrator.last_context_omissions` records `{section, record_id, reason, priority}` for memories, active context, exploration/longitudinal, recent history, current turn, and system policy truncation. Prompts include a compact omission marker when it fits.

## Verification

- Offline: `python scripts/check.py` (ruff, unit + integration, compileall, whitespace) — passing; see commit message for the run.
- New regression tests:
  - `tests/unit/test_verifier_contract.py`: empty envelope, wrong envelope keys (including observed `results`/`label`/`supported` drifts), missing index, missing verdict, invalid JSON/truncated body, incomplete batch with smaller-batch fallback, duplicate indices, operational vs semantic failure, contract prompt contents, telemetry completeness, no fabricated tokens/cost, and a scripted-dict provider that must not bypass the canonical envelope.
  - `tests/unit/test_context_budget_atomic.py`: whole-record budgeting, boundary priority, exploration block ordering, omission reasons for longitudinal/active/recent/system-policy sections, no partial records.
  - `tests/unit/test_claim_verification.py`: updated order-only rejection and failure-class assertions.
  - `tests/integration/test_durable_extraction.py`: prompt version now asserted from `VERIFICATION_PROMPT_VERSION`.
- Live: the synthetic diagnostic is reproducible via `PSYCHE_EVAL_LIVE=1 python evals/live_r3_contract_diagnostic.py --live-provider`. 36 structured calls were issued across three passes of the same 12 synthetic cases (baseline, first post-fix, final post-fix after tightening the offline classifier); the artifact retains the baseline and final passes (24 calls). No personal data, and no full suite was rerun.

## Checklist

| Task | Status | Evidence |
|---|---|---|
| Check `.env` loading from repo root | Done (finding) | `load_config()` never reads `.env`; only `cli.services()` calls `load_dotenv()`. Diagnostic loads the repo-root `.env` explicitly and never prints values. Production loader left unchanged (security-relevant behavior change, not authorized). |
| Explicit verifier JSON schema | Done | `verification_contract_prompt`; asserted in tests and visible in live prompt flags |
| One verdict per candidate | Done | Required count in prompt; strict cardinality + index mapping |
| Reject missing envelopes / verdicts / indices | Done | Pydantic required fields + strict envelope; regression tests |
| Bounded corrective retries | Done | `CONTRACT_MAX_ATTEMPTS`, corrective message, split fallback; tests |
| Separate operational vs semantic failure | Done | `failure_kind` contract/provider/None; tests |
| Structured-call telemetry | Done (provider + verifier) | `last_structured_call`, `last_structured_attempts`; audit DB schema unchanged |
| Atomic context records, boundaries first | Done | `_fit_blocks`, `to_prompt_blocks`, `last_context_omissions`; tests |
| Full offline gate | Done | `python scripts/check.py` |
| R3.1/R4.1 full-suite rerun | Blocked (not authorized) | Requires new isolated data dirs and explicit go-ahead |
| Live reproduction on real failed cases | Blocked (not authorized) | Only 10–15 synthetic cases were authorized; those are complete |
| Human review of R3.1/R4.1 review templates | Pending | Independent reviewer required |

## Remaining findings / recommendations

- Provider routing substitutes `deepseek-flash` for requested `deepseek-chat`. Telemetry now exposes this; no routing change made.
- `SYSTEM_PROMPT` is ~3,022 chars (≈1,008 estimated tokens) against `safety_instructions_tokens: 1000`, so the policy tail is truncated at default settings. Truncation is now recorded as a `system_policy` omission; raising the default or treating policy text as non-truncatable is a separate decision.
- `load_config()` ignoring `.env` means non-CLI entry points (evals, scripts) see no provider credentials. Evals opt in explicitly; making the loader read `.env` implicitly is a separate, security-relevant change.
- Verification audits still persist only verdict/reasons, not per-call telemetry. Telemetry is available in-process for harnesses; adding audit columns is a schema change.
