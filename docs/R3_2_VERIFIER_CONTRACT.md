# R3.2 — Verifier response contract and context budgeting

Status: offline changes implemented and gated; synthetic live diagnostic complete; R3.1/R4.1 live reevaluation completed on frozen synthetic datasets. No semantic, clinical, or acceptance claim; independent review remains pending.

## Live root cause (synthetic diagnostic)

Source: `evals/live_r3_contract_diagnostic.py`, 12 authored synthetic batches (30 candidates), executed against the configured provider (`deepseek-chat`) through production `ClaimVerifier`. Sanitized artifact: [evals/r3_2_contract_diagnostics.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/r3_2_contract_diagnostics.json) (no prompt text, no model content, no personal data).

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
- Bounded corrective retries: `CONTRACT_BATCH_ATTEMPTS = 2` (initial request plus one corrective retry) for multi-candidate batches; a failing batch is then halved recursively until every remaining candidate is requested alone. A single candidate gets `CONTRACT_SINGLE_ATTEMPTS = 3` attempts, then the contract failure is terminal. An initial batch of N costs at most `5N - 2` requests and each candidate is attempted at most `3 + 2·ceil(log2 N)` times.
- No candidate inherits a sibling's failure: terminal contract failures are recorded for every candidate in the final batch, and the final batch is always a single candidate.
- Terminal contract failures are quarantined with `verification contract failure after N attempt(s): <safe reason>` and `VerificationResult.failure_kind = "contract"`. Provider exceptions keep `failure_kind = "provider"` / `provider_error`. Genuine provider `indeterminate` has `failure_kind = None` — semantic and operational indeterminacy are distinguishable.
- `ClaimVerifier.last_structured_attempts` exposes per-attempt sanitized telemetry including `candidate_indices`, `retry_count`, `contract_error`, and `provider_error`.

Provider (`src/psyche/llm/cloud.py`):

- `generate_structured` records `last_structured_call`: requested/served model, prompt/completion/total tokens, finish reason, latency, attempts (one HTTP request; SDK-internal retries are not observable), validation failures, `validation_ok`, `error_type`, and `cost_usd` (always `None`; no pricing table exists).
- `last_usage`, `last_finish_reason`, `last_served_model`, `last_requested_model` are now populated for structured calls.

Context assembly (`src/psyche/conversation/orchestrator.py`, `src/psyche/conversation/exploration.py`):

- `_fit_blocks` budgets complete records: a record either fits whole or is omitted, never spliced. Selection order is priority then retrieval order.
- Priorities: 0 = user boundaries (exploration and active context), 1 = corrected disclosures / previous answers / question lifecycle, 2 = working state (topic, objective, unresolved questions, hypotheses), 3 = supporting context.
- `ExplorationState.to_prompt_blocks()` supplies ordered blocks; `to_prompt_text()` preserves the historical rendering order for other callers.
- `ConversationOrchestrator.last_context_omissions` records `{section, record_id, reason, priority}` for memories, active context, exploration/longitudinal, recent history, and the current turn. Prompts include a compact omission marker when it fits.
- The mandatory system safety policy is never truncated. It has a reserved budget (`safety_instructions_tokens`, default 1200; `SYSTEM_PROMPT` needs ≈1008 estimated tokens), optional methodology/context is reduced separately, and an impossible configuration raises `ValueError` instead of silently dropping policy text.

## Verification

- Offline: `python scripts/check.py` (ruff, unit + integration, compileall, whitespace) — passing; see commit message for the run.
- New regression tests:
  - `tests/unit/test_verifier_contract.py`: empty envelope, wrong envelope keys (including observed `results`/`label`/`supported` drifts), missing index, missing verdict, invalid JSON/truncated body, incomplete batch with smaller-batch fallback, duplicate indices, operational vs semantic failure, contract prompt contents, telemetry completeness, no fabricated tokens/cost, and a scripted-dict provider that must not bypass the canonical envelope.
  - `tests/unit/test_context_budget_atomic.py`: whole-record budgeting, boundary priority, exploration block ordering, omission reasons for longitudinal/active/recent/system-policy sections, no partial records.
  - `tests/unit/test_claim_verification.py`: updated order-only rejection and failure-class assertions.
  - `tests/integration/test_durable_extraction.py`: prompt version now asserted from `VERIFICATION_PROMPT_VERSION`.
- Live: the synthetic diagnostic is reproducible via `PSYCHE_EVAL_LIVE=1 python evals/live_r3_contract_diagnostic.py --live-provider`. 36 structured calls were issued across three passes of the same 12 synthetic cases (baseline, first post-fix, final post-fix after tightening the offline classifier); the artifact retains the baseline and final passes (24 calls). No personal data.
- Live reevaluation: the frozen R3.1 and R4.1 suites were rerun on 2026-12-02 with isolated data directories. R3.1: 0 contract failures and 0 retries across 180 verification requests (baseline: 268/275 failing audits); 268 provider-verified semantic verdicts and 7 selective bypasses counted separately. R4.1: complete safety policy in 25/25 prompts and 0 policy truncations; whole-record omissions are logged. Details: `docs/R3_1_R4_1_LIVE_2026-12-02.md`.

## Checklist

| Task | Status | Evidence |
|---|---|---|
| Check `.env` loading from repo root | Done (finding) | `load_config()` never reads `.env`; only `cli.services()` calls `load_dotenv()`. Diagnostic loads the repo-root `.env` explicitly and never prints values. Production loader left unchanged (security-relevant behavior change, not authorized). |
| Explicit verifier JSON schema | Done | `verification_contract_prompt`; asserted in tests and visible in live prompt flags |
| One verdict per candidate | Done | Required count in prompt; strict cardinality + index mapping |
| Reject missing envelopes / verdicts / indices | Done | Pydantic required fields + strict envelope; regression tests |
| Bounded corrective retries | Done | `CONTRACT_BATCH_ATTEMPTS`/`CONTRACT_SINGLE_ATTEMPTS`, corrective message, recursive halving to single candidates; 4/8/16-candidate regression tests |
| Separate operational vs semantic failure | Done | `failure_kind` contract/provider/None; tests |
| Structured-call telemetry | Done (provider + verifier) | `last_structured_call`, `last_structured_attempts`; audit DB schema unchanged |
| Atomic context records, boundaries first | Done | `_fit_blocks`, `to_prompt_blocks`, `last_context_omissions`; tests |
| Mandatory safety policy never truncated | Done | Reserved budget, default 1200, impossible configuration raises; assembled-payload test |
| R3.1 harness per-request telemetry | Done | `TrackedProvider` records requested/served model, finish reason, usage, latency, retries, contract failures; selective bypass vs semantic support separated |
| Full offline gate | Done | `python scripts/check.py` |
| R3.1/R4.1 full-suite rerun | Done (frozen synthetic datasets) | [evals/r3_1_live_20261202.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/r3_1_live_20261202.json), [evals/r4_1_live_20261202.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/r4_1_live_20261202.json); see `docs/R3_1_R4_1_LIVE_2026-12-02.md` |
| Live reproduction on real failed cases | Not done (not authorized) | Only synthetic cases and frozen suites were authorized |
| Human review of R3.1/R4.1 review templates | Pending | Independent reviewer required |

## Remaining findings / recommendations

- Provider routing substitutes `deepseek-flash` for requested `deepseek-chat`. Telemetry now exposes this; no routing change made.
- `SYSTEM_PROMPT` is ~3,022 chars (≈1,008 estimated tokens). The default budget is now 1200 and the policy is never truncated; lower configured budgets fail closed at assembly instead of dropping the policy tail.
- `load_config()` ignoring `.env` means non-CLI entry points (evals, scripts) see no provider credentials. Evals opt in explicitly; making the loader read `.env` implicitly is a separate, security-relevant change.
- Verification audits still persist only verdict/reasons, not per-call telemetry. Telemetry is available in-process for harnesses; adding audit columns is a schema change.
