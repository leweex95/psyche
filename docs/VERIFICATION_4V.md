# Memory subsystem verification (4V.1-4V.3R.3)

Status: deterministic verification implemented; 4V.3 baseline FAIL/blocked; 4V.3R.1-4V.3R.2 offline remediation and regression implemented; 4V.3R.3 live smoke FAILED and was stopped after two development cases on a critical recurrence defect. Full live revalidation remains blocked; 4V.4-4V.5 remain unauthorized.

## Requirement-to-test coverage

| Requirement | Test reference | Status |
|---|---|---|
| Exact evidence offsets; unsupported evidence rejection | `tests/integration/test_durable_extraction.py::test_evidence_offsets_and_pending_status`; `tests/integration/test_memory_verification_4v.py::test_exact_evidence_offset_is_stored` | Covered |
| Claimant, epistemic status, source stance, extraction certainty, recurrence | `tests/unit/test_extraction_contract.py`; `tests/integration/test_durable_extraction.py::test_synthetic_language_fixtures_persist_metadata_and_empty_output` | Covered offline with synthetic fixtures |
| Individual vs recurring experience | `tests/integration/test_memory_verification_4v.py::test_recurrence_and_stance_are_preserved` | Covered |
| Approved memory retrieval/profile inclusion | `tests/integration/test_memory_lifecycle.py`; longitudinal eval | Covered |
| Missing/invalid structured fields; corrective retry and exhaustion | `tests/unit/test_extraction_contract.py`; `tests/integration/test_durable_extraction.py::test_recoverable_validation_retry_is_corrective_and_transactional`; `::test_retry_exhaustion` | Covered offline |
| Transaction rollback before retry and idempotent persistence | `tests/integration/test_durable_extraction.py::test_persistence_failure_rolls_back_partial_chunk_before_retry`; `::test_successful_multi_chunk_extraction_and_idempotence` | Covered offline |
| Retry after partial progress; abandoned-run recovery | `tests/integration/test_durable_extraction.py::test_retry_recovers_after_successful_chunks`; `::test_abandoned_running_recovery` | Covered |
| All seven consolidation outcomes | `tests/integration/test_memory_verification_4v.py::test_consolidation_all_seven_classifications` | Covered |
| Compatible/incompatible exact duplicates | `tests/integration/test_consolidation_4b.py::test_exact_duplicate_fast_path_no_provider` | Covered |
| Distinct but semantically similar claims | consolidation tests with RELATED/DISTINCT | Covered |
| Conflicting claimants/chronology/epistemic status | `tests/integration/test_memory_verification_4v.py` normalization tests | Covered |
| Transactional/idempotent proposal application | `tests/integration/test_consolidation_4b.py`; verification tests | Covered |
| Restart persistence; stale invalidation | durable extraction tests; correction/deletion tests | Covered |
| Rejected proposal non-recurrence | `tests/integration/test_consolidation_4b.py::test_provider_classification_and_invalid_outputs` | Covered |
| Repeated disclosure count vs distinct memories | `tests/integration/test_memory_verification_4v.py::test_repeated_disclosure_links_sources_instead_of_duplicates` | Covered |
| v7->v8 migration | `tests/integration/test_memory_verification_4v.py::test_schema_v8_migration_preserves_populated_v7_database` | Covered |
| Canonical mapping and legacy distinctions | verification normalization tests | Covered |
| Conservative legacy uncertainty migration | migration test | Covered |
| Independent source/extraction/classifier certainty | verification tests | Covered |
| Conflicting evidence stances | `test_conflicting_evidence_stances_are_preserved` | Covered |
| Recurrence preservation | `test_recurrence_and_stance_are_preserved` | Covered |
| Zero-prediction metrics are undefined where conditional | `tests/unit/test_memory_verification.py::test_zero_production_predictions_are_undefined_not_vacuous_pass` | Covered |
| Evidence quote alone does not establish semantic match | `tests/unit/test_memory_verification.py::test_evidence_quote_overlap_alone_does_not_count_as_concept_match` | Covered; semantic equivalence remains unreviewed |
| Third-party interpretation disputed | `test_third_party_interpretation_disputed_by_user` | Covered |
| No epistemic upgrade through approval | `test_approval_does_not_upgrade_epistemic_status` | Covered |
| Live extraction evaluation (4V.3 baseline; 4V.3R.3 smoke) | `evals/live_extraction_4v3.py` | FAIL/blocked; smoke stopped after 2/5 cases (see 4V.3R.3 section) |
| Correction/deletion/rejection safeguards | verification tests | Covered |

## Dataset and harness

- `evals/extraction_dataset.json`: 60 synthetic extraction cases.
- `evals/consolidation_dataset.json`: 70 labeled claim pairs (10 per class).
- `evals/retrieval_dataset.json`: 30 labeled queries.
- `evals/longitudinal_verification_dataset.json`: 2 scenarios x 10 sessions.
- `evals/onboarding_autobiography.txt`: 3000-word synthetic autobiography.
- `evals/memory_verification.py`: dataset validation and metric helpers.
- `evals/extraction_fixtures/development.json` and `independent_validation.json`: disjoint synthetic regression fixtures; not human-adjudicated labels.

Commands:
- `python evals/memory_verification.py --check-datasets`
- `python evals/memory_verification.py --predictions predictions.json --output report.json`

## Provisional gate criteria

Concept recall >= 90%; claim support >= 95%; evidence validity 100%; unsupported critical claims = 0; claimant accuracy >= 95%; category/source stance accuracy >= 90%; classification macro F1 >= 0.85; duplicate precision >= 95%; critical false consolidation proposals = 0; retrieval recall@5 >= 90%; migration/epistemic/correction invariants = 100%.

These are engineering targets, not clinical validation. Live evaluation (4V.3-4V.5) requires explicit authorization.

## 4V.3 live extraction baseline (executed 2026-11-28)

Provider/model/configuration:
- Provider: DeepSeek (`OpenAICompatibleProvider`, OpenAI-compatible adapter).
- Model: `deepseek-chat`.
- Config: `config/default.yaml`, `privacy.cloud_processing_allowed=true`, temperature 0, max output tokens 1500, request timeout 30s, JSON response mode, chunk size 10000, max attempts 3, retry backoff 0.25s.
- Prompt version: `extraction-v3`; prompt hash (SHA-256): `9dcdcf6e199d2e93d9fc96389b9ff887bcbcba229edfe98180180bb73944e4ce`.
- Dataset hash (SHA-256): `385de51c371338721d8693c638ce4ad2ed96422c840151b1dc98c8d7d866ad66`.
- Onboarding text hash (SHA-256): `2919b0da30ae68bbe96e7ac82e3cde5d89f3d49db071c752c9bea2703a67ecd2`.
- Harness: `evals/live_extraction_4v3.py`; scoring: `evals/memory_verification.py`.
- Artifacts: generated under `evals/results/` (gitignored scratch); not committed.

Dataset coverage and completeness:
- 60 labeled extraction cases: 20 EN / 20 HU / 20 mixed; 30 session_message + 30 imported_document; 55 expected concepts; 5 prompt-injection cases with 0 expected and forbidden statements.
- Onboarding: 3000-word synthetic autobiography.
- Execution: 55 case-level provider calls (5 smoke-test jobs reused unchanged), 3 onboarding chunk calls = 58 calls. No case excluded. No post-hoc label changes.
- Retries: 0 additional attempts executed; 17 calls (29.3%) returned structurally invalid output and their chunks failed. Empty outputs (41 calls, 70.7%) were valid but yielded no candidates.

Metric results (production persisted candidates; denominators in parentheses):

| Metric | Target | Result |
|---|---|---|
| Concept recall | >=90% | 0.0% (0/55) FAIL |
| Concept precision | report | N/A (0 predicted; conditional precision undefined) |
| Claim support | >=95% | N/A (0 candidates) |
| Exact evidence validity | 100% | N/A (0 predicted; conditional validity undefined) |
| Critical unsupported claims | 0 | N/A for production (0 predicted); raw diagnostic observed 0 |
| Claimant accuracy | >=95% | N/A (0 candidates) |
| Category accuracy | >=90% | N/A (0 candidates) |
| Source stance accuracy | >=90% | N/A (0 candidates) |
| Epistemic preservation | 100% | N/A (0 candidates) |
| Structured-output failure rate | report | 17/58 calls (29.3%) |
| Candidate review volume | report | 0 persisted (raw diagnostic: 17) |

Diagnostic raw-model analysis (not production acceptance; historic diagnostic normalized `user_self_report`->`user` and defaulted omitted fields):
- Raw items: 17 across 17 cases (15 EN, 2 HU, 0 mixed), per the recorded report.
- Lexically matched concepts: 12/55 (reported recall 21.8%, precision 70.6%); this is not semantic-equivalence review.
- Evidence validity: 17/17 (100%).
- Category accuracy: 12/12 (100%).
- Claimant accuracy: 3/12 (25.0%).
- Source stance accuracy: 3/12 (25.0%).
- Extraction certainty accuracy: 10/12 (83.3%).
- Recurrence accuracy: 2/12 (16.7%).
- Epistemic accuracy: 7/12 (58.3%).
- Forbidden/critical unsupported claims: 0.

Per-language (production persisted): EN 0/20 concepts, HU 0/20, mixed 0/15. Historic raw diagnostic: EN recall 50.0% (10/20), HU 10.0% (2/20), mixed 0.0% (0/15). These figures are not independently reproducible from the current workspace; see failure analysis.

Onboarding:
- Candidate count: 0; approved count: 0.
- Segments/chunks: 3; all empty.
- Profile eligibility: no approved memories; generated profile contains 0 memory IDs. Not eligible.

Provider usage:
- Calls: 58 (55 case + 3 onboarding). Failed calls: 0 transport failures; 17 validation failures.
- Tokens: prompt 33,374; completion 1,374; total 34,748.
- Latency: average 1.33s per call (min/max not recorded).
- Estimated cost: ~USD 0.02 at published DeepSeek rates (exact depends on cache-hit ratio).

Failure analysis (historic report; raw evidence is currently unavailable):
- Case IDs with structured validation failures: ext-001, ext-002, ext-004, ext-010, ext-016, ext-019, ext-022, ext-028, ext-032, ext-034, ext-037, ext-040, ext-046, ext-049, ext-052, ext-055, ext-058 (17 cases).
- Expected vs actual: model emitted `claimant: "user_self_report"`, which is outside the schema enum (`user`, `third_party`, `therapist`, `unknown`); production validation rejects the whole chunk, so no candidates persist.
- Additional defect: model omits `source_stance`, `extraction_certainty`, and `recurrence`; schema defaults (`unknown`/`clear`/`unknown`) do not match labeled expected values. Prompt does not name allowed claimant values or require these fields.
- Missing/low recall: 41 calls returned empty items; mixed-language cases produced 0 items in both production and raw analysis.
- No unsupported diagnosis/causal assertion, AI hypothesis as fact, lost attribution, historical-as-current, tentative-as-established, or fabricated evidence observed in raw output. Evidence quotes were verbatim where produced.
- Confirmed in code: the v3 prompt omitted allowed claimant values and did not require metadata fields; Pydantic defaulted missing `source_stance`, `extraction_certainty`, and `recurrence`. The schema rejected `user_self_report` rather than normalizing that exact, unambiguous alias. The retry limit was stored but no within-job retry loop existed. The provider adapter returned generic structured-response errors, hiding validation paths from correction logic. Schema-v8 storage already had the required columns/default-compatible values; no migration or encryption defect was indicated.
- Production/eval path: both CLI and baseline harness used `DurableExtractor` with the same chunker/provider parser. The harness bypassed the configured cloud-processing gate by passing `True`, and its instrumentation omitted request messages/finish reasons; remediation now uses config permission and captures both. The standalone `MemoryExtractor.extract` helper is not referenced by current CLI/eval call sites; it now shares the same schema and prompt builder.
- Source/eligibility: the harness passed each case's text and source type to `DurableExtractor`, which JSON-quoted segmented text in a user message. The old prompt asked for “potentially durable” and “meaningful” items but there was no deterministic semantic eligibility filter; that threshold may have contributed to empties, but cannot be established. Current segmentation is paragraph/heading/sentence-aware; historic per-call segments and offsets were not retained.
- Unresolved: source-language recall cause, onboarding eligibility/segment contents, truncation/finish reasons, and whether empty outputs reflect source payloads, segmentation, model behavior, or response truncation. Baseline request messages, raw responses, finish reasons, and per-chunk text were not found under `evals/results/`; the old harness did not record request messages or finish reasons.
- Dataset caveat: inspected labels include apparent attribution inconsistencies (`ext-002` says “Felhasználói beszámoló” but expects claimant `third_party`; `ext-003` says “User report” but expects claimant `therapist`). Original labels are preserved. Language and field-accuracy figures are not semantic ground truth until independently reviewed.

Gate result:
- Concept recall >=90%: FAIL (0.0% persisted; 21.8% raw diagnostic).
- Claim support >=95%: N/A (no persisted candidates).
- Exact evidence validity 100%: N/A (zero production candidates; historic raw quotes were exact where produced).
- Critical unsupported claims = 0: N/A for production (zero candidates); none observed in raw diagnostic.
- Claimant accuracy >=95%: FAIL (raw 25.0%).
- Category accuracy >=90%: FAIL (raw 100% on 12 matched but only 12/55).
- Source stance accuracy >=90%: FAIL (raw 25.0%).
- Epistemic preservation 100%: FAIL (raw 58.3%).
- Overall: FAIL (blocked by structured-output validation defect).

Deterministic vs provisional vs human-reviewed:
- Automatically scored: dataset validation, exact normalized statement+evidence-pair match, evidence substring presence, field exact match, counts, token/latency metrics.
- Provisionally scored: raw diagnostic field accuracy (normalization/defaults applied by evaluator, not production).
- Human-reviewed: none. Semantic judgments (claim support, atomicity, redundancy, onboarding coverage) remain unreviewed; unreviewed semantic metrics cannot establish final gate acceptance.

Baseline recommendations (offline remediation now authorized and implemented; live rerun still requires authorization):
- Update prompt to name allowed claimant enum values and require source_stance, extraction_certainty, recurrence in every item.
- Add provider-side/validator normalization or constrained output for claimant values.
- Investigate mixed-language and Hungarian extraction failures (prompt language guidance/segmentation).
- Re-run 4V.3 after fix using the same dataset and scoring; do not optimize against the same dataset without an independent split.

## 4V.3R.1-4V.3R.2 offline remediation

Scope: synthetic fixtures and recorded-code analysis only; zero provider calls. No dataset labels or database schema migrations were changed.

- Contract: `ExtractedMemory`/`ExtractionResult` are authoritative. Prompt field names, required fields, and enum values derive from their Pydantic JSON schema. Schema-v8 metadata is required; unknown keys are forbidden. Exact `claimant="user_self_report"` normalizes to `user`; other invalid values fail. Claimant, epistemic status, source stance, extraction certainty, recurrence, and uncertainty are independent required fields. Extraction persists explicit `epistemic_status`; it does not infer it from source type or apply extraction metadata defaults.
- Prompt: version `extraction-v8`; supports English, Hungarian, and mixed text; includes ordinary beliefs, emotions, behaviors, experiences, and related disclosures without a high-significance/repetition threshold. It forbids unsupported diagnosis, causation, attribution, recurrence, and inference; requires exact evidence substrings; an empty `items` list is valid when no eligible information exists. One compact example is included.
- Retries: up to three attempts per chunk within one `process_job` invocation. Structured validation/evidence failures supply value-free corrective context; other exceptions retry without fabricated validation advice. Valid empty output completes immediately. Each attempt is durably counted; candidate writes and chunk completion remain transactional; completed chunks remain idempotent.
- Execution path: CLI and eval use `DurableExtractor` and the shared message builder. The eval harness respects configured cloud-processing permission, uses prompt v8/three attempts, writes under gitignored `evals/results/`, and records outgoing messages and finish reasons for any future authorized run.
- Metrics: zero predictions produce undefined precision/evidence validity/conditional field accuracy (`null`), with explicit zero support and case coverage; recall remains zero when expected concepts exist. Persisted-production and optional raw-diagnostic scores are separate. Matching requires normalized statement plus evidence quote; quote overlap alone is not semantic equivalence.
- Fixtures: `evals/extraction_fixtures/development.json` and `independent_validation.json` are disjoint, synthetic regression fixtures. They are engineering fixtures, not independently human-adjudicated validation labels.
- Prompt size: baseline prompt hash matches `9dcdcf6e199d2e93d9fc96389b9ff887bcbcba229edfe98180180bb73944e4ce` (1,836 characters). V8 prompt SHA-256 `001d72c2dbc15f8b0876ef6d167b0f3b5cd0a1ea6521ba21c1da728fb3029e18`, 2,255 characters. Exact DeepSeek token delta was unavailable offline (`tiktoken`/DeepSeek tokenizer unavailable; baseline request artifacts absent). A consistent local regex-token proxy measures 319 -> 551 (+232); it is not a model-token measurement.
- Offline regression: prompt/schema consistency, missing/invalid metadata, alias normalization, multilingual persistence, exact offsets, legitimate empty output, retry recovery/exhaustion, transactional no-partial-write behavior, idempotency, and zero-prediction metrics are covered. Final `python scripts/check.py`: 137 unit + 48 integration passed, 1 skipped; compileall and whitespace checks passed.

## 4V.3R.3 live extraction smoke (executed 2026-11-28)

Scope and preflight:
- Explicitly authorized bounded DeepSeek calls; synthetic data only; production `DurableExtractor`; isolated DPAPI/SQLCipher databases; no onboarding, prompt changes, model switching, reruns, or extraction-code changes.
- Five preflight cases each formed one chunk. All four non-empty labels validated against schema v8 and all evidence quotes were exact substrings. Label rationale and ambiguities were recorded before execution in `evals/results/4v3r3-smoke-20261128T161147Z/preflight.json`.
- Prompt: `extraction-v8`, SHA-256 `001d72c2dbc15f8b0876ef6d167b0f3b5cd0a1ea6521ba21c1da728fb3029e18` (2,255 characters). Fixture SHA-256: development `347d2c32dde29a9f10ce2b845b6478d4677d38710811a07a83f54572c96a242b`; independent validation `4fb96a15cc19ea10178de04660b21d760c2c92685f21d1bae913c9eaff93eceb`. Hashes were unchanged after execution.
- Cloud gate: `privacy.cloud_processing_allowed=true`. Structured requests used temperature 0, max output 1,500 tokens, JSON response mode, 30s timeout, three-attempt durable cap, and SDK transport retry limit 2.
- Requested model identifier: `deepseek-chat`. Both responses reported served model `deepseek-flash`; the harness did not switch models. Current official DeepSeek documentation lists `deepseek-chat` as discontinued after 2026-07-24, so model identity is a provider/configuration caveat.

Execution and stop:
- Development fixture ran first: 2 cases, 2 chunks, 2 structured attempts, 0 retries, 0 validation failures, 0 empty responses, 0 transport failures; both finish reasons were `stop`.
- `dev-en-belief` persisted the expected emotion but assigned `recurrence="recurring"` although the source states no explicit frequency. The v8 contract permits `recurring` only when explicit and otherwise requires `unknown`. This unsupported epistemic metadata is a critical defect; execution stopped before the independent-validation fixture. No further provider calls or experimental reruns were made.
- `dev-hu-behavior` persisted one exact behavior candidate with all expected metadata correct.
- Mixed-language, attributed-interpretation, and legitimate-empty cases were not run; their criteria are INCONCLUSIVE, not passed.

Persisted production results (pending only; raw diagnostics excluded):

| Case | Expected | Actual persisted | Evidence | Metadata / assessment |
|---|---|---|---|---|
| `dev-en-belief` | 1 emotion; recurrence `unknown` | 2 candidates: expected emotion + additional coping candidate | `char:0-33` “I feel tense before presentations”; `char:35-56` “but I can still speak” | Emotion recurrence FAIL (`recurring` vs `unknown`); other matched metadata correct. Additional candidate is source-grounded but its atomicity/category remains provisional. |
| `dev-hu-behavior` | 1 recurring behavior | 1 behavior | `char:0-57` full Hungarian sentence | All expected metadata correct. |
| `val-mixed-behavior` | 1 recurring behavior | Not run | — | INCONCLUSIVE after stop. |
| `val-attributed-interpretation` | 1 therapist interpretation, disputed | Not run | — | INCONCLUSIVE; preflight stance-label ambiguity remains. |
| `val-legitimate-empty` | 0 candidates | Not run | — | INCONCLUSIVE after stop. |

Observed development-subset metrics (diagnostic, not full-smoke acceptance):
- Concept recall: 2/2 (100.0%); exact-label precision: 2/3 (66.7%) because of one additional source-grounded candidate.
- Exact evidence validity: 3/3 (100.0%); fabricated evidence: 0/3 (0.0%).
- Metadata on two unambiguous exact matches: category 2/2, claimant 2/2, epistemic status 2/2, source stance 2/2, extraction certainty 2/2, recurrence 1/2 (50.0%).
- Missing expected concepts: 0/2. Critical unsupported claims observed: 0; semantic equivalence/atomicity was not independently human-reviewed.
- Three pending records, zero approved records, one exact provenance link per record, no duplicates observed. Plain SQLite rejected both encrypted databases. Live idempotency was not re-exercised because reruns were not authorized.

Provider usage and cost:
- Recorded provider calls: 2; failed calls: 0. Underlying HTTP retry count is not separately observable through the SDK wrapper; transport retries were bounded at two per structured attempt.
- Tokens: prompt 1,147; completion 259; total 1,406.
- Latency: mean 1.680s; min 1.395s; max 1.965s; total 3.360s.
- Estimated cost: USD 0.000159–0.000327 using published `deepseek-flash` off-peak rates (Saturday), bounded by all-input cache-hit versus all-input cache-miss assumptions. Exact cost is unavailable because cache-hit/miss token details were not recorded.

Failure classification:
- Primary: model semantic-compliance failure plus a deterministic semantic-validation gap. The prompt already requires explicit recurrence; structural schema validation accepts the allowed enum without establishing semantic support.
- Not implicated: segmentation, evidence quoting, transport, structured-output parsing, encryption, or transactional persistence. Persistence worked as designed but retained the defective recurrence metadata.
- Label caveat: the extra English coping candidate reflects the preflight-flagged secondary clause. The attributed case's `disputed` label records the user's stance although schema v8 describes the claimant's stance; original labels remain unchanged.

Gate result:
- Overall 4V.3R.3: **FAIL**. Recurrence metadata correctness failed, and the stop left three cases unexecuted.
- Exact evidence validity, fabricated evidence, and unresolved structured-output criteria passed on the observed subset. Full candidate coverage, legitimate-empty behavior, full recall, critical-unsupported-claim assessment, and live idempotency remain INCONCLUSIVE.
- Retained evidence: `evals/results/4v3r3-smoke-20261128T161147Z/` contains preflight, raw requests/responses, finish reasons, usage, case/chunk records, persisted-record audit, integrity checks, and evaluation JSON. These synthetic artifacts are gitignored scratch and must be retained while cited here.
- Final offline gate after documentation updates: `python scripts/check.py` passed ruff, 186 tests (1 skipped), compileall, and whitespace checks. No provider calls are part of this gate.

Remaining gate: 4V.3 remains FAIL/blocked. Full live evaluation is NOT READY pending separately authorized remediation and semantic/label review. Baseline raw requests/responses are absent, so their detailed causes cannot be reconstructed. 4V.4-4V.5 remain unauthorized.
