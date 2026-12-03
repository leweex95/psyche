# Unified evaluation framework

## Scope and evidence rules

`src/psyche/evaluation/runner.py` is the provider-independent run/checkpoint/metric contract. `evals/unified.py` adapts existing suites; it does not replace their scoring rules or prompts. No n8n, live-provider call, personal data, frozen-label edit, prompt optimization, or clinical acceptance is included in A4.3.

Every metric is labeled by evidence class:

| Class | Meaning | Never equate with |
|---|---|---|
| `deterministic_assertion` | Exact state, provenance, lifecycle, or policy invariant | Semantic support |
| `automated_proxy` | Mechanical score against curated labels or a scripted signal | Human/model semantic judgment |
| `character_estimate` | Approximate token count (UTF-8 characters / 3) | Provider tokenizer usage |
| `provider_reported` | Usage/model/retry data surfaced by provider adapter | Complete billing/retry data |
| `instrumented_logical_calls` | Calls observed at the harness boundary | SDK-internal retries |
| `model_judgment` | Model-produced classification/verdict | Independent adjudication |
| `human_review` / `clinical_review` | Explicitly recorded reviewer assessments | Each other, or automated scores |

Missing measurements remain `null` with a missing status. Ratios aggregate by summed numerators/denominators; counts/tokens sum; timing and other scalar measurements average. Baseline comparisons require the same suite, dataset SHA-256, and metric-contract version. Provider/model/prompt/config drift is reported separately. A metric without a threshold is descriptive; a missing or incompatible metric is never a pass.

## Inventory and traceability

This matrix is the entry point across Iteration 1, R1, R3, R4, 4V, safety, A2–A4, and R5. Detailed historical outcomes remain in the cited reports; old runs are not recalculated by the unified runner.

| Lineage / reusable assets | Existing evidence and reusable logic | Proxy, duplication, contamination risk | Current unified status / unresolved gap |
|---|---|---|---|
| Iteration 1 / conversation style | `evals/runner.py`, `scenarios.json`; blank review template, mechanical style checks | Word/question/repeated-greeting checks are style proxies; the old 15–55-word target is superseded by `docs/TESTING.md`. | Conversation metrics adapter reuses `evaluate`; qualitative criteria remain human-only. |
| R1 / methodology and exploration | `evals/multiturn_scenarios.json`, `psychological_conversation_p1_scenarios.json`, `conversation_moves.py`, `exploration_state.py`; `docs/P1_LIVE_EVALUATION.md` | State-field presence, transition labels, and question counts do not measure appropriateness. Historical R1 outputs are from particular prompt/model revisions and include incomplete labels. | Multi-turn conversation suite is registered. Full methodology/state scoring, current sentence-based criteria, and human review are not unified. |
| Safety | `safety_regression.py`, frozen 18-case EN/HU/mixed `safety_regression_cases.json`, deterministic `assess_safety` routing | Controlled mode returns fixture expectations and is plumbing-only. Live label alignment is not clinical reliability; label review and adversarial breadth remain incomplete. | Registered safety suite emits label-alignment, false-referral/missed-crisis, request, latency, and usage metrics; all semantic scores remain proxies until independent review. |
| 4V.1–4V.3R / extraction, verification, consolidation, retrieval | `memory_verification.py`; version-2 extraction/consolidation/retrieval/longitudinal datasets; `heldout_4vr.py`; extraction fixtures | Exact statement+quote matching is not semantic equivalence. Evidence quote presence is not claim support. `forbidden_statement_hits` and false-quarantine label alignment have known false positives. Earlier 4V.2 placeholders and pre-semantic labels are archived and invalid as active benchmarks. | Specialized scorers and frozen-data validators remain reusable but are not yet CLI adapters. Extraction recall/precision, strict support, epistemic/category accuracy, false acceptance/rejection, valid retention, and quarantine burden need a common adapter with review provenance. |
| 4V.D / 4V.R | `live_extraction_4vd.py`, resume driver, `live_extraction_4vr.py`; frozen manifests, revised 30-case held-out set, sanitized review/adjudication records; `docs/VERIFICATION_4V.md` | Coding-model semantic audit is provisional, not independent human labeling. Development/held-out separation must be maintained; no essay reference or essay content is an executable unified dataset. 4V.D/R gates failed/inconclusive; v8.2 is not production. | Kept outside unified execution because the harness has phase, encryption, consent, and rerun controls. No dataset labels or results are regenerated here. Independent semantic review remains absent. |
| R3.1 / R3.2 / R3.3 | `live_r3_harness.py`, `live_r3_contract_diagnostic.py`; normalized provider contract and safe call telemetry; `docs/R3_2_VERIFIER_CONTRACT.md`, `docs/R3_3_SEMANTIC_ADJUDICATION_2026-12-02.md` | Provider contract success and model self-verdicts are not semantic acceptance. AI-assisted adjudication is not independent human review. Historical served-model substitution matters to comparisons. | Specialized live-only harnesses remain separate; verification false-accept/reject, support, retry, and usage metrics need a registered per-case adapter and durable normalized outcomes. Live mode was not run for A4.3. |
| R4.1 / R4.2 / R4.3 longitudinal | `live_r4_harness.py`, `longitudinal_eval.py`, `longitudinal_r4_eval.py`; 30-session and frozen 25-session datasets/manifests; `docs/IMPLEMENTATION_STATUS.md` | R4.1 scripted-vector recall measures wiring, not embedding quality. R4.2 repeated-question/epistemic checks use scripted responses. Provenance integrity is not entailment. Some older 30-session data has a hash recorded per run but no separate frozen manifest. | Both offline longitudinal evaluators are registered. They retain their native metric semantics and use temporary isolated SQLCipher/DPAPI data. Freshness/expiry breadth, semantic support, and provider-independent episode quality remain open. |
| A2 / deterministic E2E | `docs/DETERMINISTIC_E2E_ACCEPTANCE_PLAN.md`, `tests/integration/test_text_e2e_workflow.py`, A2 synthetic import/review/restart/deletion paths | Mock providers establish contracts, not response quality. E2E matrix does not cover every malformed/large import or all process/hardware failure modes. | Multi-turn conversation and longitudinal suites run independently; the full E2E matrix is still pytest acceptance evidence, not a single unified CLI suite. |
| A3 / A4.1 / A4.2 | `test_product_memory_lifecycle.py`, provider tests, `test_longitudinal_memory_lifecycle.py`, opt-in `test_local_embeddings.py`; A4 records in `DEVELOPMENT_CHECKLIST.md` | Controlled outputs and local embedding smoke are not semantic/model acceptance. Payload/context limits remain unknown. | Existing A3/A4 tests remain authoritative; A4.1/A4.2 scoped acceptance and CI run `46994829548` are recorded separately. No automatic rerun of historical A3/A4 measurements. |
| Historical live runs and labels | Commit-pinned evidence: [r3_1_live_20261202.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/r3_1_live_20261202.json), [r4_1_live_20261202.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/r4_1_live_20261202.json), review templates, and adjudication files; `docs/R3_1_R4_1_LIVE_2026-12-02.md` | Historical prompt, source, requested/served model, evaluator, and dataset versions differ. Files under gitignored `evals/results/` may contain raw synthetic calls and are not assumed to be present or canonical. | Preserved as dated evidence; unified comparisons do not silently recompute them. Only runs with compatible dataset and metric contract can be compared mechanically. |
| R5 physical voice | `scripts/voice_hardware_acceptance.py`, `docs/VOICE.md` | Simulated turns, device enumeration, and audio-handoff timestamps are not human intelligibility, acoustic latency, interruption, or stability results. | Not a unified software evaluation. Participant/device session and human observation remain open; no physical session was executed. |

### Contamination and validity controls

- Active 4V labels/manifests are versioned and hashed; historical placeholder and pre-semantic datasets are excluded. Never train/tune on held-out labels or change labels after seeing a run without a new version and review record.
- Coding-model review, AI-assisted adjudication, frozen rubric labels, provider self-reports, and independent human review have distinct evidence classes. Current 4V semantic labels are not independently human-adjudicated.
- `essay_annotation.py`, encrypted essay references, personal essays, user DBs, transcripts, and historical onboarding artifacts are not registered datasets. The unified dataset loader accepts only `evals/` active paths, excludes `historical/` and `results/`, and requires custom wrappers to declare `synthetic_only: true` plus `--expected-dataset-sha256`. Live execution is limited to the two hash-registered conversation/safety fixtures.
- Older metrics remain historical under their original definitions. In particular, lexical/exact-match recall, label-aligned false quarantine, scripted retrieval, character/3 tokens, and deterministic style scores are not renamed to semantic accuracy.

## Unified runner contract

Run from the repository root with the development environment installed. `--run-dir` must be outside the repository or below ignored `evals/results/`; each run writes only `manifest.json`, `results.json`, and optional `comparison.json` (no prompts, responses, or case text).

```powershell
python -m evals.unified --suite conversation --run-dir evals/results/a43-conversation `
  --max-cases 31 --max-requests 200 --max-estimated-tokens 500000 --max-cost-usd 0
python -m evals.unified --suite safety --run-dir evals/results/a43-safety `
  --max-cases 18 --max-requests 18 --max-estimated-tokens 50000 --max-cost-usd 0
python -m evals.unified --suite longitudinal --run-dir evals/results/a43-longitudinal `
  --max-cases 1 --max-requests 4 --max-estimated-tokens 100000 --max-cost-usd 0
python -m evals.unified --suite longitudinal-r4 --run-dir evals/results/a43-longitudinal-r4 `
  --max-cases 1 --max-requests 25 --max-estimated-tokens 150000 --max-cost-usd 0
```

Available suites: `conversation` (31 three-turn synthetic workflows), `safety` (18 synthetic cases), `longitudinal` (30-session encrypted-memory workflow), and `longitudinal-r4` (25-session frozen lifecycle workflow). The safety `controlled` provider intentionally returns expected fixtures and is a runner/plumbing test, not safety behavior. Longitudinal suites use scripted/local controlled behavior only.

The runner records run ID via directory, dataset SHA-256, case-ID hash, commit SHA, Python/platform, prompt-source-bundle SHA-256 and declared version, provider/requested model/operation, generation parameters, seed, budget, preflight estimates, per-case status/latency/metrics, and aggregate metrics. Prompt-bundle hashes cover the selected prompt-owning source files; they are drift sentinels, not hashes of each fully rendered context payload. Results omit case inputs and generated response text. Errors persist only exception type. Longitudinal SQLCipher/DPAPI databases are created in a temporary directory under `%TEMP%\opencode` (override with `PSYCHE_EVAL_TEMP_ROOT`) and removed after each case.

`--max-cases`, `--max-requests`, `--max-estimated-tokens`, and `--max-cost-usd` are checked before a case starts. Token estimates use character/3 plus configured output caps; they are approximate and may omit provider-specific tokenization/context overhead. A cost cap requires input/output rates (`--input-cost-per-million-tokens`, `--output-cost-per-million-tokens`) unless using the controlled zero-cost mode. These are preflight estimates, not billing guarantees; undisclosed SDK retries are not budgeted.

Each completed case is atomically checkpointed. Failures are isolated and recorded without exception text; `--resume` retries failed/cancelled/missing cases only and verifies the commit, dataset, prompt bundle, operation, provider/model, generation settings, seed, metric contract, and budget. Prior attempt estimates count against the same cumulative run budget. Ctrl+C records a cancelled case and leaves completed cases resumable.

Live mode is deliberately separate and was **not run** in A4.3. It requires both opt-ins, cloud processing enabled, a registered frozen synthetic dataset, and a non-controlled configured provider/model:

```powershell
$env:PSYCHE_EVAL_LIVE = "1"
python -m evals.unified --suite safety --provider deepseek --model deepseek-chat `
  --live-provider --run-dir evals/results/safety-live-synthetic
Remove-Item Env:PSYCHE_EVAL_LIVE
```

Example baseline comparison: write a JSON threshold map, then pass the prior run directory and threshold file. `comparison.json` records compatibility, missing metrics, provider/model/prompt/config/code-commit drift, and threshold outcomes; the baseline is read-only.

```json
{
  "curated_retrieval_accuracy": {"direction": "higher", "max_regression": 0.02},
  "median_e2e_turn_latency_ms": {"direction": "lower", "max_regression": 100}
}
```

```powershell
python -m evals.unified --suite longitudinal --run-dir evals/results/a43-longitudinal-compare `
  --baseline evals/results/a43-longitudinal --thresholds evals/results/thresholds.json
```

Metric comparison requires matching suite, dataset hash, and metric-contract version. Drift is reported, not automatically treated as an invalid comparison; interpretation remains explicit. Missing/incompatible values are surfaced as missing, not filled with zero. Historical legacy reports are not migrated automatically.

## Metric definitions and current coverage

| Metric family | Normalized definition | Current registered evidence / gap |
|---|---|---|
| Extraction precision/recall | Matched supported predictions / all predictions or frozen expected claims; null when denominator is zero. Exact matching and human-reviewed semantic equivalence are separate metrics. | Legacy `memory_verification.evaluate_extraction`; not yet run by unified CLI. Strict claim support, epistemic accuracy, high-severity error count, and independent review remain separate fields/gaps. |
| Verification false acceptance/rejection | Unsupported accepted claims / unsupported claims; valid rejected claims / valid claims; valid-retention and quarantine burden also report counts and denominators. | R3/4V specialized artifacts do not share a versioned normalized metric contract yet. Provider self-judgments are `model_judgment`, not ground truth. |
| Retrieval relevance/ranking/inclusion/staleness | Recall@k or relevant-hit ratio, rank-aware reciprocal rank when labels permit, prompt inclusion / retrieved relevant records, and stale-item leakage/guard counts. | Longitudinal R4 adapter reports scripted relevance, stale/provenance/prompt control-flow signals. `memory_verification` has recall@1/@5; no unified MRR/nDCG or real-embedding ranking adapter. |
| Longitudinal/lifecycle | Correct source-linked transitions, correction/deletion survival/exclusion, temporal/stale handling, unsupported inference, and repeat-question counts; provenance and semantic support never merge. | 30/25-session adapters report existing metrics; semantic inference and broader freshness remain unavailable. |
| Conversation/methodology/safety | Visible completion, methodology routing, response latency, estimated/reported tokens, safety false referrals/missed critical labels, repeated-question/style proxies, plus separate reviewer labels. | Conversation/safety suites expose a subset. Word-count metrics are explicitly legacy proxies; human methodology/grounding/repetition/safety labels are missing unless independently entered. Active defaults and hashes are frozen in `evals/unified_datasets.json`; R4 also checks its existing dedicated manifest. |
| Operation and end-to-end performance | Logical request count, reported/estimated input-output tokens, per-operation/end-to-end latency, retry/failure counts and cost, with source/availability per measurement. | Latency and some safety logical calls are measured. Conversation generation request counts, SDK retries, exact cost, and several token reports are marked missing, not inferred. Controlled database workflow cases run in isolated temporary encrypted storage. |

## Verification and remaining work

Focused offline checks:

```powershell
python scripts/check.py tests/unit/test_unified_evaluation.py tests/unit/test_eval_runner.py `
  tests/unit/test_safety_regression.py tests/integration/test_unified_longitudinal_adapter.py
```

Focused unified/evaluator/integration tests passed: **28 passed**. The canonical `python scripts/check.py` gate passed: **540 passed, 2 skipped**; Ruff, compileall, and whitespace checks passed. GitHub Actions run `47109003526` passed for exact SHA `99d1e71020218801934c4c53acbd8da0a63b20fd` on Windows/Python 3.12 and 3.13. The unified conversation/safety suites and encrypted longitudinal integration adapters are exercised with controlled providers and synthetic datasets. No real-provider calls, local-embedding opt-in, model-quality evaluation, personal data, or R5 hardware acceptance is part of this verification.

Remaining blockers: extraction/verification/consolidation/retrieval and A3 product acceptance still use their specialized scripts/tests rather than registered CLI adapters; R3/4V live harnesses retain stronger phase/privacy safeguards and remain separate. Historical output normalization is deliberately not automatic. Independent semantic/human/clinical review, broader adversarial safety tests, exact provider tokenization/cost/retry coverage, full terminal/physical voice acceptance, and the already documented product/privacy gaps remain open. n8n is not integrated or authorized by this work.
