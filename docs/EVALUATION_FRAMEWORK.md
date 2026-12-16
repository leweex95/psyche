# Evaluation framework

## Evidence classes and comparison rules

Reusable runner: `src/psyche/evaluation/runner.py`; stable CLI and suite dispatch: `evals/unified.py`; frozen registry: `evals/registry.py`; adapter implementations: `evals/adapters/conversation.py`, `evals/adapters/safety.py`, `evals/adapters/longitudinal.py`, `evals/adapters/extraction.py`, `evals/adapters/memory.py`. Shared provider, context and metric helpers are in `evals/providers.py`, `evals/runtime.py` and `evals/metrics.py`. The runner checkpoints cases, enforces budgets, tracks logical calls and emits content-minimized manifests/results. It does not replace suite-specific scoring or authorize live runs.

| Class | Establishes | Does not establish |
|---|---|---|
| Deterministic assertion | State, provenance, lifecycle or policy invariant | Semantic support |
| Automated proxy | Mechanical score against curated labels/script | Human judgment or clinical quality |
| Character estimate | Approximate tokens (UTF-8 characters / 3) | Provider tokenizer usage |
| Provider-reported / logical-call instrumentation | Adapter-reported usage or observed harness-boundary calls | Full billing or SDK-internal retries |
| Model judgment | Model-produced verdict | Independent adjudication |
| Human / clinical review | Only the explicitly documented review | Each other or automated-score equivalence |

Missing metrics are `null`, never zero or pass. Ratios aggregate numerators/denominators; timing reports distributions. Comparisons require matching suite, dataset SHA-256 and metric-contract version; report provider/model/prompt/config drift. Exact billing, retries and provider tokenization may be unavailable.

## Controlled suite inventory

| Family | Reusable suite/harness | Measures and key limit |
|---|---|---|
| Conversation and methodology | `conversation`, `conversation-r1`, `conversation-moves` | Completion, state/evidence proxies, move/transition and repetition; scripted metadata is not therapeutic quality. |
| Safety | `safety`, `safety_degraded` | Frozen label/route alignment, false referrals, missed crises and controlled fault fallback; fixtures prove plumbing, not clinical reliability. Current degraded-mode defect is documented in [SAFETY.md](SAFETY.md). |
| Extraction / verification | `extraction-4vd`, `extraction-4vr`, `verification-r3` | Label-aligned precision/recall, evidence validity, epistemic accuracy, false acceptance/rejection, retention and quarantine; quote presence is not semantic support. |
| Consolidation / retrieval | `consolidation`, `retrieval-local` | Frozen class errors and ranking (Recall@k, MRR, nDCG); similarity and synthetic relevance labels are not human review. |
| Longitudinal | `longitudinal`, `longitudinal-r4` | Source-linked lifecycle, recall, stale resurfacing, prompt inclusion and latency; scripted vectors/responses do not show semantic entailment. |
| Product / provider | Specialized A2/A3 E2E, provider tests, voice harness | Controlled contracts and local pipeline behavior; do not replace provider, DPAPI, human or physical evidence. |

Frozen datasets/manifests are versioned and hashed. Do not tune against held-out labels or rewrite labels after seeing results without new version/review. Coding-model labels and AI-assisted adjudication are not independent human review. Personal essays, user DBs, transcripts and `evals/results/` are not active datasets. Unified live mode is restricted to registered synthetic conversation/safety suites with both explicit CLI and environment opt-ins and cloud processing allowed. Specialized memory live harnesses require separate authorization, cloud processing enabled, synthetic data and a new empty isolated data directory per run; never use a normal user database. No live evaluation is authorized by this documentation change.

## Runner and metrics

Run controlled suite from repository root with a unique run directory under ignored `evals/results/` or outside the repo, for example:

```powershell
python -m evals.unified --suite safety --run-dir evals/results/safety
python -m evals.unified --suite longitudinal --run-dir evals/results/longitudinal
```

Run artifacts contain manifest/results and optional comparison only: no prompts, responses, case text, extracted quotes or retrieval queries. They identify commit/dirty state, dataset and prompt hashes, evaluator/config, provider/model, case status, safe metrics and logical-request ledger. Budgets (`--max-cases`, `--max-requests`, `--max-estimated-tokens`, `--max-cost-usd`) preflight the complete frozen set and fail before execution rather than silently selecting a subset. Token/cost estimates are approximate, not billing guarantees. Logical request limits are enforced at provider boundary; unknown SDK retries remain explicit. Case checkpoints allow safe resume and charge prior attempts against the cumulative budget.

Metrics remain domain-specific: extraction support/epistemic accuracy; verification false acceptance/rejection with denominators; consolidation false-duplicate/critical-false-merge counts; retrieval Recall@k/precision/MRR/nDCG and stale leakage; lifecycle correction/deletion; conversation completion/methodology proxies; safety false referrals/missed critical cases; latency p50/p95/max, observed logical calls and available usage/cost. Provenance, semantic entailment and human review are separate metrics.

## Evidence snapshot and limits

Unified runner does not recalculate historical evaluations. Current evaluator status/evidence: [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md). Independent semantic/human/clinical review, broader adversarial safety, provider-specific tokenizer/window evidence, exact billing and physical acceptance remain separate; see [ROADMAP.md](ROADMAP.md).

The n8n safety degraded-mode workflow (`integrations/n8n/workflows/safety_degraded.json`) executes the existing frozen safety dataset through each of the six controlled fault modes, verifies and aggregates durable mode results, and emits actual content-minimized invariant verdicts and measured latency. The isolated Windows operator and hosted manual dispatch run the same graph. Hosted main-only dispatch publishes allowlisted native lifecycle/probe metadata to a dedicated monitoring-safety-progress branch, with private runs and read-only PR checks excluded. No live provider calls or clinical claims. Latest trigger and output are tracked separately; a failed trigger must not be presented with a prior run's output.

## P1 evaluation execution controls (no provider calls)

Use `python -m integrations.n8n.connectors.monitoring_evaluation_controls --help`. Actions: `preflight --suite NAME`, `candidate-contracts`, `report --input REPORT`, `regression --input CURRENT --baseline PRIOR`, `forecast --input OBSERVATIONS --candidate CONTRACTS`, `history-forecast --input EXISTING_HISTORY_DB`, `usage-reports --input REPORT_BUNDLE`, and `quote --input PLAN --remaining-nano-usd N`. No owner host was accessed by CI. History forecast reads existing SQLite in mode=ro and uses correlated validated native reports only. Three compatible, complete recent wall-time observations per suite are required; nearest-rank p95 plus 20% serial overhead is a planning estimate, not a daily completion guarantee. Budapest DST is accounted for. The sign test uses paired frozen cases, not correlated turns, with Bonferroni correction; compare identical dataset/prompt/evaluator/runner/embedding contracts only. Unknown served browser identity and missing human review never imply acceptance.

The shared browser circuit trips on uncertain completion, three consecutive definitive failed cases by default (`PSYCHE_EVAL_CONSECUTIVE_FAILURE_LIMIT`, 1–20), or critical quality failures. It stops all subsequent guarded native browser acquisition, including safety. Retain the immutable first reason and existing lease until local owner reconciliation; no automatic reset or retry command. Missing/corrupt checkpoints deny further execution. The preflight checks installed browser adapter, session presence, privacy/safety, frozen artifacts, Windows encrypted storage, free disk and local R4 model; sign-in remains unverified. Usage reconciliation uses separately identified provider/browser attempts, reservation and invoice records, not inferred billing. Full-plan quotation requires an explicit candidate, all nine browser suites and paid stage maxima, zero retries and enforced bounds. Proposed paid stage floors are conservative planning inputs, not a final approved evaluation matrix. The full-context Flash input bound alone exceeds $0.05; no dispatch authorization follows even from a calculated quote.

`P1 nine-suite dashboard contract acceptance` checks all nine report types at desktop and mobile widths with completed/incomplete/checkpoint/missing evidence in a temporary pinned frontend checkout. Responses are UI-only synthetic fixtures, never operational report acceptance. Existing hosted integrated and owner-host gates remain separate.
