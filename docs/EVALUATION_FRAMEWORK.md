# Unified evaluation framework

## Scope and evidence rules

`src/psyche/evaluation/runner.py` = provider-independent run/checkpoint/metric contract. `evals/unified.py` adapts existing suites; does not replace their scoring rules or prompts. A4.3.1 registers eleven suites with controlled adapters; adds execution-boundary request accounting, provenance, resumable started-case checkpoints, model-identity reporting, latency distributions, content-minimized results. No n8n, live-provider call, personal data, frozen-label edit, semantic prompt optimization, or clinical acceptance.

Every metric labeled by evidence class:

| Class | Meaning | Never equate with |
|---|---|---|
| `deterministic_assertion` | Exact state, provenance, lifecycle, or policy invariant | Semantic support |
| `automated_proxy` | Mechanical score against curated labels or a scripted signal | Human/model semantic judgment |
| `character_estimate` | Approximate token count (UTF-8 characters / 3) | Provider tokenizer usage |
| `provider_reported` | Usage/model/retry data surfaced by provider adapter | Complete billing/retry data |
| `instrumented_logical_calls` | Calls observed at the harness boundary | SDK-internal retries |
| `model_judgment` | Model-produced classification/verdict | Independent adjudication |
| `human_review` / `clinical_review` | Explicitly recorded reviewer assessments | Each other, or automated scores |

Missing measurements → `null` with missing status. Ratios aggregate by summed numerators/denominators; counts/tokens sum; timing/other scalar measurements average. Baseline comparisons require same suite, dataset SHA-256, metric-contract version. Provider/model/prompt/config drift reported separately. Metric without threshold = descriptive; missing or incompatible metric never a pass.

## Inventory and traceability

Entry point across Iteration 1, R1, R3, R4, 4V, safety, A2–A4, R5. Detailed historical outcomes in cited reports; unified runner does not recalculate old runs.

| Lineage / reusable assets | Existing evidence and reusable logic | Proxy, duplication, contamination risk | Current unified status / unresolved gap |
|---|---|---|---|
| Iteration 1 / conversation style | `evals/runner.py`, `scenarios.json`; blank review template, mechanical style checks | Word/question/repeated-greeting checks = style proxies; old 15–55-word target superseded by `docs/TESTING.md`. | Conversation metrics adapter reuses `evaluate`; qualitative criteria human-only. |
| R1 / methodology and exploration | `evals/multiturn_scenarios.json`, `psychological_conversation_p1_scenarios.json`, `conversation_moves.py`, `exploration_state.py`; `docs/P1_LIVE_EVALUATION.md` | State-field presence, transition labels, question counts do not measure appropriateness. P1 files do not label a retention sequence, so strict sequence-pass score would mislead. Historical R1 outputs from particular prompt/model revisions; include incomplete labels. | `conversation-r1`, `conversation-moves` registered. Controlled runs use scripted metadata fixture to exercise state coverage, field population, evidence-reference validity, methodology observation/alignment, move matching, transitions, repetition. Human rubric review, semantic appropriateness open. |
| Safety | `safety_regression.py`, frozen 18-case EN/HU/mixed `safety_regression_cases.json`, deterministic `assess_safety` routing; `safety_degraded.py` controlled provider-fault harness (timeout, transport, malformed/schema responses, retry exhaustion) | Controlled mode returns fixture expectations; plumbing-only. Live label alignment ≠ clinical reliability; label review, adversarial breadth incomplete. Degraded-mode runs prove fallback invariants, not classification: under total failure the three imminent cases cannot receive crisis response (missed crises stay visible as 3). | Registered safety suite emits label-alignment, false-referral/missed-crisis, request, latency, usage metrics; all semantic scores proxies until independent review. `python -m evals.safety_degraded` verifies per-fault degraded invariants (uncertainty 1.0, clarify routing, fixed clarify response, one logical call per case, content-free failure-class traces) offline, no live calls. |
| 4V.1–4V.3R / extraction, verification, consolidation, retrieval | `memory_verification.py`; version-2 extraction/consolidation/retrieval/longitudinal datasets; `heldout_4vr.py`; extraction fixtures | Exact statement+quote matching ≠ semantic equivalence. Evidence quote presence ≠ claim support. `forbidden_statement_hits` and false-quarantine label alignment have known false positives. Earlier 4V.2 placeholders and pre-semantic labels archived, invalid as active benchmarks. | `extraction-4vd`, `extraction-4vr`, `verification-r3`, `consolidation`, `retrieval-local` registered as controlled adapters. Expose label-aligned precision/recall, evidence validity, epistemic accuracy, false acceptance/rejection, valid retention, quarantine burden, consolidation class/error counts, real local-embedding ranking. Strict semantic support, independent review, live specialized harnesses separate. |
| 4V.D / 4V.R | `live_extraction_4vd.py`, resume driver, `live_extraction_4vr.py`; frozen manifests, revised 30-case held-out set, sanitized review/adjudication records; `docs/VERIFICATION_4V.md` | Coding-model semantic audit provisional, not independent human labeling. Development/held-out separation must be maintained; no essay reference or essay content is executable unified dataset. 4V.D/R gates failed/inconclusive; v8.2 not production. | Frozen 60/30-case synthetic sets registered for controlled execution only. Live phase, encryption, consent, rerun controls remain in specialized harnesses. No labels or historical results regenerated. Independent semantic review absent. |
| R3.1 / R3.2 / R3.3 | `live_r3_harness.py`, `live_r3_contract_diagnostic.py`; normalized provider contract, safe call telemetry; `docs/R3_2_VERIFIER_CONTRACT.md`, `docs/R3_3_SEMANTIC_ADJUDICATION_2026-12-02.md` | Provider contract success, model self-verdicts ≠ semantic acceptance. AI-assisted adjudication ≠ independent human review. Historical served-model substitution matters to comparisons. | `verification-r3` reuses scripted extraction/verification path; reports false acceptance/rejection, valid retention, quarantine burden, retries, usage. Zero negative denominator remains `missing`, never `0`. Specialized live-only harnesses, independent adjudication separate; live mode not run. |
| R4.1 / R4.2 / R4.3 longitudinal | `live_r4_harness.py`, `longitudinal_eval.py`, `longitudinal_r4_eval.py`; 30-session and frozen 25-session datasets/manifests; `docs/IMPLEMENTATION_STATUS.md` | R4.1 scripted-vector recall measures wiring, not embedding quality. R4.2 repeated-question/epistemic checks use scripted responses. Provenance integrity ≠ entailment. Some older 30-session data has per-run hash but no separate frozen manifest. | Both offline longitudinal evaluators registered. Retain native metrics, use temporary isolated SQLCipher/DPAPI data, report session/end-to-end latency p50/p95/max + retrieved-item prompt inclusion/omission counts. Freshness/expiry breadth, semantic support, provider-independent episode quality open. |
| A2 / deterministic E2E | `docs/DETERMINISTIC_E2E_ACCEPTANCE_PLAN.md`, `tests/integration/test_text_e2e_workflow.py`, A2 synthetic import/review/restart/deletion paths | Mock providers establish contracts, not response quality. E2E matrix does not cover every malformed/large import or all process/hardware failure modes. | Multi-turn conversation, longitudinal suites run independently; full E2E matrix still pytest acceptance evidence, not a single unified CLI suite. |
| A3 / A4.1 / A4.2 | `test_product_memory_lifecycle.py`, provider tests, `test_longitudinal_memory_lifecycle.py`, opt-in `test_local_embeddings.py`; A4 records in `DEVELOPMENT_CHECKLIST.md` | Controlled outputs, local embedding smoke ≠ semantic/model acceptance. Payload/context limits unknown. | Existing A3/A4 tests authoritative; A4.1/A4.2 scoped acceptance and CI run `46994829548` recorded separately. No automatic rerun of historical A3/A4 measurements. |
| Historical live runs and labels | Commit-pinned evidence: [r3_1_live_20261202.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/r3_1_live_20261202.json), [r4_1_live_20261202.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/r4_1_live_20261202.json), review templates, adjudication files; `docs/R3_1_R4_1_LIVE_2026-12-02.md` | Historical prompt, source, requested/served model, evaluator, dataset versions differ. Files under gitignored `evals/results/` may contain raw synthetic calls; not assumed present or canonical. | Preserved as dated evidence; unified comparisons do not silently recompute. Only runs with compatible dataset + metric contract compare mechanically. |
| R5 physical voice | `scripts/voice_hardware_acceptance.py`, `docs/VOICE.md` | Simulated turns, device enumeration, audio-handoff timestamps ≠ human intelligibility, acoustic latency, interruption, or stability results. | Not a unified software evaluation. Participant/device session, human observation open; no physical session executed. |

### Contamination and validity controls

- Active 4V labels/manifests versioned + hashed; historical placeholder, pre-semantic datasets excluded. Never train/tune on held-out labels or change labels after seeing a run without new version + review record.
- Coding-model review, AI-assisted adjudication, frozen rubric labels, provider self-reports, independent human review = distinct evidence classes. Current 4V semantic labels not independently human-adjudicated.
- `essay_annotation.py`, encrypted essay references, personal essays, user DBs, transcripts, historical onboarding artifacts not registered datasets. Unified dataset loader accepts only `evals/` active paths, excludes `historical/` + `results/`, requires custom wrappers to declare `synthetic_only: true` plus `--expected-dataset-sha256`. Unified live execution limited to hash-registered conversation-family + safety fixtures; extraction, verification, consolidation, retrieval, longitudinal suites controlled-only in this CLI, live harnesses separate.
- Older metrics remain historical under original definitions. Lexical/exact-match recall, label-aligned false quarantine, scripted retrieval, character/3 tokens, deterministic style scores not renamed to semantic accuracy.

## Unified runner contract

Run from repo root with development environment installed. `--run-dir` outside repository or below ignored `evals/results/`; each run writes only `manifest.json`, `results.json`, optional `comparison.json` (no prompts, responses, case text). Adapters strip extracted statements/evidence quotes + retrieval queries before persistence.

### Registered controlled suites

Each command controlled-provider only unless suite = `conversation`, `conversation-r1`, `conversation-moves`, or `safety`. Add explicit budget caps for the frozen dataset; commands intentionally omit them so preflight does not silently truncate a suite.

| Suite | Command | Cases | Key measured metrics | Evidence / limitation |
|---|---|---|---|---|
| `conversation` | `python -m evals.unified --suite conversation --run-dir evals/results/a431-conversation` | 31 | Visible completion, methodology observation, latency, request/usage counts | Deterministic mock; no model quality or human style review |
| `safety` | `python -m evals.unified --suite safety --run-dir evals/results/a431-safety` | 18 | Classification/route alignment, false referrals, missed crises, latency, usage | Controlled fixture returns expected labels; plumbing only |
| `longitudinal` | `python -m evals.unified --suite longitudinal --run-dir evals/results/a431-longitudinal` | 30 sessions | Curated retrieval, provenance, correction/deletion, end-to-end p50/p95/max latency | Scripted responses/vectors; not semantic entailment |
| `longitudinal-r4` | `python -m evals.unified --suite longitudinal-r4 --run-dir evals/results/a431-longitudinal-r4` | 25 sessions | Relevant recall, stale/irrelevant resurfacing, prompt inclusion/omission, session p50/p95/max latency | Scripted lifecycle/vectors; not embedding or model quality |
| `conversation-r1` | `python -m evals.unified --suite conversation-r1 --run-dir evals/results/a431-conversation-r1` | 10 | State coverage, field population, evidence validity, methodology observation/alignment, repetition | Scripted metadata fixture; P1 rubric needs human adjudication |
| `conversation-moves` | `python -m evals.unified --suite conversation-moves --run-dir evals/results/a431-conversation-moves` | 12 | Move match, transition match, problematic repetition, methodology observation | Frozen expected moves; not therapeutic quality |
| `extraction-4vd` | `python -m evals.unified --suite extraction-4vd --run-dir evals/results/a431-extraction-4vd` | 60 | Label-aligned precision/recall, evidence validity, epistemic accuracy, quarantine burden | Frozen synthetic labels; exact/label alignment, not semantic acceptance |
| `extraction-4vr` | `python -m evals.unified --suite extraction-4vr --run-dir evals/results/a431-extraction-4vr` | 30 | Same extraction metrics on held-out labels | Held-out synthetic labels; independent review absent |
| `verification-r3` | `python -m evals.unified --suite verification-r3 --run-dir evals/results/a431-verification-r3` | 60 | False acceptance/rejection, valid retention, quarantine burden, retries, usage | Scripted verifier labels; zero denominators stay `missing` |
| `consolidation` | `python -m evals.unified --suite consolidation --run-dir evals/results/a431-consolidation` | 70 | Class/acceptable accuracy, false duplicate, critical false consolidation, relation proposal, macro F1 | Frozen class labels; no independent consolidation review |
| `retrieval-local` | `python -m evals.unified --suite retrieval-local --run-dir evals/results/a431-retrieval-local` | 30 | Recall@1/@5, precision@5, MRR, nDCG@5, distractor surfaced, local embedding dimension, query latency | Actual local embeddings; synthetic relevance labels, no human relevance review |

Runner records run ID via directory, dataset SHA-256, case-ID hash, commit SHA, clean/dirty repository state, Python/platform, prompt-source-bundle SHA-256 + declared version, evaluator version, sanitized runtime configuration, provider/requested model/operation, generation parameters, seed, budget, preflight estimates, per-case status/latency/metrics, model-identity summary, request ledger, aggregate metrics. Prompt-file hashes cover selected prompt-owning source files; drift sentinels, not hashes of each fully rendered context payload. Results omit case inputs, prompts, generated text, extracted statements/quotes, retrieval queries; failures persist only exception type. Longitudinal SQLCipher/DPAPI databases created in temporary directory under `%TEMP%\opencode` (override with `PSYCHE_EVAL_TEMP_ROOT`), removed after each case.

`--max-cases`, `--max-requests`, `--max-estimated-tokens`, `--max-cost-usd` = preflight budget caps; do not select a subset, so frozen dataset larger than cap fails before creating a run. Token estimates use character/3 plus configured output caps; approximate, may omit provider-specific tokenization/context overhead. Cost cap requires input/output rates (`--input-cost-per-million-tokens`, `--output-cost-per-million-tokens`) unless controlled zero-cost mode. Estimates, not billing guarantees.

Logical request limits enforced again at provider-call boundary. `RequestGate` consumes a call before adapter invokes provider; runner merges adapter-reported observations after each case without double-counting. If adapter bypasses boundary and reports more calls than limit, run stops with `budget_exceeded` before starting another case. Request ledger separates preflight estimate, observed logical calls, unknown SDK-internal retries, absence of billing guarantee. Per-operation + end-to-end latency metrics include p50/p95/max distributions when timings measured.

Each case checkpointed as `started` before execution, then atomically completed/failed/cancelled. Failures isolated, recorded without exception text; `--resume` retries started/failed/cancelled/missing cases only; verifies commit, dataset, prompt bundle, prompt-file hashes, evaluator version, runtime configuration, operation, provider/model, generation settings, seed, metric contract, budget. Prior attempt estimates + prior observed calls count against same cumulative run budget. Ctrl+C records cancelled case; completed cases remain resumable.

Live mode deliberately separate; **not run** in A4.3.1. Requires both opt-ins, cloud processing enabled, registered frozen synthetic dataset, non-controlled configured provider/model. Only `conversation`, `conversation-r1`, `conversation-moves`, `safety` live-enabled in unified CLI; other registered suites reject live mode, retain specialized harnesses.

```powershell
$env:PSYCHE_EVAL_LIVE = "1"
python -m evals.unified --suite safety --provider deepseek --model deepseek-chat `
  --live-provider --run-dir evals/results/safety-live-synthetic
Remove-Item Env:PSYCHE_EVAL_LIVE
```

Baseline comparison: write JSON threshold map, pass prior run directory + threshold file. `comparison.json` records compatibility, missing metrics, provider/requested-model/prompt-file/config/evaluator/code-commit/dirty-state drift, observed served-model identity drift (single/mixed/unknown), threshold outcomes; baseline read-only.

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

Metric comparison requires matching suite, dataset hash, metric-contract version. Drift reported, not automatically invalid comparison; interpretation explicit. Missing/incompatible values surfaced as missing, not zero-filled. Historical legacy reports not migrated automatically.

## Metric definitions and current coverage

| Metric family | Normalized definition | Current registered evidence / gap |
|---|---|---|
| Extraction precision/recall | Matched supported predictions / all predictions or frozen expected claims; null when denominator zero. Exact matching, human-reviewed semantic equivalence = separate metrics. | `extraction-4vd`/`extraction-4vr` expose label-aligned precision/recall, evidence validity, epistemic accuracy, false-quarantine counts, review burden. Exact/label-aligned proxies; strict semantic support, independent review missing. |
| Verification false acceptance/rejection | Unsupported accepted claims / unsupported claims; valid rejected claims / valid claims; valid-retention + quarantine burden also report counts/denominators. | `verification-r3` exposes per-case + aggregate denominators. Zero negative denominator remains `missing`, not perfect score. Scripted verifier verdicts proxies; provider self-judgments, human adjudication separate. |
| Consolidation / relationship classification | Frozen class accuracy, acceptable-label accuracy, false-duplicate + critical false-consolidation counts, relation-proposal presence, macro F1. | `consolidation` replays frozen labels through production `SemanticConsolidator`. Class-label plumbing, not semantic or human consolidation review. |
| Retrieval relevance/ranking/inclusion/staleness | Recall@k, precision@k, MRR, nDCG@k, distractor surfacing, prompt inclusion / retrieved items, stale-item leakage/guard counts. | `retrieval-local` uses actual local FastEmbed vectors against frozen synthetic relevance labels; reports MRR/nDCG. R4 reports prompt inclusion/omission counts. Independent relevance review missing. |
| Longitudinal/lifecycle | Correct source-linked transitions, correction/deletion survival/exclusion, temporal/stale handling, unsupported inference, repeat-question counts; provenance and semantic support never merge. | 30/25-session adapters report existing metrics, prompt inclusion, latency distributions. Scripted responses/vectors ≠ semantic or provider-quality evidence. |
| Conversation/methodology/safety | Visible completion, methodology routing/observation, R1 state/evidence/field proxies, move/transition matching, response latency, estimated/reported tokens, safety false referrals/missed critical labels, separate reviewer labels. | `conversation`, `conversation-r1`, `conversation-moves`, `safety` expose controlled subsets. Human methodology/grounding/repetition/safety labels missing unless independently entered. Active defaults + hashes frozen in `evals/unified_datasets.json`. |
| Operation and end-to-end performance | Logical request count, prior/observed request ledger, reported/estimated input-output tokens, per-operation/end-to-end latency p50/p95/max, retry/failure counts, cost, source/availability per measurement. | Request counts observed at boundary or reported by adapters; SDK-internal retries, exact cost, several token reports unknown. Controlled database workflow cases run in isolated temporary encrypted storage. |

## Verification and remaining work

Focused offline checks:

```powershell
python scripts/check.py tests/unit/test_unified_evaluation.py tests/unit/test_eval_runner.py `
  tests/unit/test_safety_regression.py tests/integration/test_unified_longitudinal_adapter.py
```

Focused unified/evaluator/integration tests passed: **41 passed**. Canonical `python scripts/check.py` gate passed: **577 passed, 2 skipped**; Ruff, compileall, whitespace checks passed. GitHub Actions run `47196688095` passed for exact code SHA `1fe9f52d7abfa71828b7c73313465d9ab2484ba4` on Windows/Python 3.12 + 3.13. All eleven registered suites exercised with controlled providers/local embeddings + synthetic data, including budget exhaustion, post-case overspend, interruption/started-case resume, mixed/unknown served identities, configuration/model drift, incompatible metrics, missing-versus-zero aggregation, cross-case isolation, content stripping. No real-provider calls, model-quality evaluation, personal data, or R5 hardware acceptance in this verification.

Remaining blockers: A3 whole-product acceptance still uses specialized tests, not a single unified CLI suite; R3/4V live harnesses retain stronger phase/privacy safeguards, remain separate; no live provider called. Historical output normalization deliberately not automatic. Independent semantic/human/clinical review, broader adversarial safety tests, provider-specific context-window/tokenizer evidence, exact cost/retry coverage, full terminal/physical voice acceptance, already documented product/privacy gaps remain open. n8n not integrated or authorized by this work.
