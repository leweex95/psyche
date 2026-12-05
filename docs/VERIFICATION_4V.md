# Memory subsystem verification (4V.1-4V.R)

Status: deterministic verification implemented; 4V.3 baseline FAIL/blocked; 4V.3R.1-4V.3R.2 offline remediation implemented; 4V.3R.3 smoke FAILED; 4V.3R.4 smoke PASS, conditional full evaluation FAIL/INCONCLUSIVE (reviewed 60-case dataset has no positive concepts; onboarding input is filler). 4V.D semantically audited/froze version-2 synthetic datasets, created/froze encrypted 183-concept essay reference, completed authorized 60-case v8.1 synthetic run (93 pending, 0 approved, evidence 93/93, one high defect). 4V.R implemented opt-in extraction-v8.2 candidate, froze 30-case held-out set, completed authorized 120-case comparative run. Revised held-out valid-only recall passed (32/35); strict claim support, category accuracy, epistemic preservation, zero-high-defect gates failed; revised original valid-only recall 71/79 = 89.87%. v8.1 remains production default. No essay chunk transmitted or extracted. Overall 4V.R FAIL/INCONCLUSIVE; essay extraction and 4V.4 NOT READY; 4V.5 and 4C unauthorized.

## Requirement-to-test coverage

| Requirement | Test reference | Status |
|---|---|---|
| Exact evidence offsets; unsupported evidence rejection | `tests/integration/test_durable_extraction.py::test_evidence_offsets_and_pending_status`; `tests/integration/test_memory_evidence.py::test_exact_evidence_offset_is_stored` | Covered |
| Claimant, epistemic status, source stance, extraction certainty, recurrence | `tests/unit/test_extraction_contract.py`; `tests/integration/test_durable_extraction.py::test_synthetic_language_fixtures_persist_metadata_and_empty_output` | Covered offline with synthetic fixtures |
| Individual vs recurring experience | `tests/integration/test_memory_evidence.py::test_recurrence_and_stance_are_preserved` | Covered |
| Approved memory retrieval/profile inclusion | `tests/integration/test_memory_lifecycle.py`; longitudinal eval | Covered |
| Missing/invalid structured fields; corrective retry and exhaustion | `tests/unit/test_extraction_contract.py`; `tests/integration/test_durable_extraction.py::test_recoverable_validation_retry_is_corrective_and_transactional`; `::test_retry_exhaustion` | Covered offline |
| Transaction rollback before retry and idempotent persistence | `tests/integration/test_durable_extraction.py::test_persistence_failure_rolls_back_partial_chunk_before_retry`; `::test_successful_multi_chunk_extraction_and_idempotence` | Covered offline |
| Retry after partial progress; abandoned-run recovery | `tests/integration/test_durable_extraction.py::test_retry_recovers_after_successful_chunks`; `::test_abandoned_running_recovery` | Covered |
| All seven consolidation outcomes | `tests/integration/test_memory_evidence.py::test_consolidation_all_seven_classifications` | Covered |
| Compatible/incompatible exact duplicates | `tests/integration/test_memory_consolidation.py::test_exact_duplicate_fast_path_no_provider` | Covered |
| Distinct but semantically similar claims | consolidation tests with RELATED/DISTINCT | Covered |
| Conflicting claimants/chronology/epistemic status | `tests/integration/test_memory_evidence.py` normalization tests | Covered |
| Transactional/idempotent proposal application | `tests/integration/test_memory_consolidation.py`; verification tests | Covered |
| Restart persistence; stale invalidation | durable extraction tests; correction/deletion tests | Covered |
| Rejected proposal non-recurrence | `tests/integration/test_memory_consolidation.py::test_provider_classification_and_invalid_outputs` | Covered |
| Repeated disclosure count vs distinct memories | `tests/integration/test_memory_evidence.py::test_repeated_disclosure_links_sources_instead_of_duplicates` | Covered |
| v7->v8 migration | `tests/integration/test_memory_evidence.py::test_schema_v8_migration_preserves_populated_v7_database` | Covered |
| Canonical mapping and legacy distinctions | verification normalization tests | Covered |
| Conservative legacy uncertainty migration | migration test | Covered |
| Independent source/extraction/classifier certainty | verification tests | Covered |
| Conflicting evidence stances | `test_conflicting_evidence_stances_are_preserved` | Covered |
| Recurrence preservation | `test_recurrence_and_stance_are_preserved` | Covered |
| Zero-prediction metrics are undefined where conditional | `tests/unit/test_memory_verification.py::test_zero_production_predictions_are_undefined_not_vacuous_pass` | Covered |
| Evidence quote alone does not establish semantic match | `tests/unit/test_memory_verification.py::test_evidence_quote_overlap_alone_does_not_count_as_concept_match` | Covered; semantic equivalence remains unreviewed |
| Third-party interpretation disputed | `test_third_party_interpretation_disputed_by_user` | Covered |
| No epistemic upgrade through approval | `test_approval_does_not_upgrade_epistemic_status` | Covered |
| Live extraction evaluation (4V.3-4V.3R.4) | `evals/live_extraction_4v3.py` | 4V.3 baseline FAIL; 4V.3R.3 FAIL; 4V.3R.4 smoke PASS, full evaluation FAIL/INCONCLUSIVE (see 4V.3R.4 section) |
| Dataset anti-placeholder and coverage checks | `tests/unit/test_memory_verification.py`, `tests/unit/test_extraction_contract.py` | Covered offline |
| Local essay annotation scaffolding/privacy/offsets | `tests/unit/test_essay_annotation.py` | Covered with synthetic fixtures; encrypted reference frozen before extraction |
| Real-world essay extraction (4V.D) | `evals/essay_annotation.py`, `evals/live_extraction_4vd.py`, `evals/live_extraction_4vd_resume.py` | Synthetic 60/60 complete, FAIL/INCONCLUSIVE; 0 essay provider calls |
| Correction/deletion/rejection safeguards | verification tests | Covered |

## Dataset and harness

- `evals/extraction_dataset.json`: version 2; 60 substantive synthetic cases (51 with expected concepts, incl. 9 ambiguity-annotated; 9 hard negatives), 20 EN / 20 HU / 20 mixed, 30 session messages / 30 imported documents, 79 expected concepts across all 13 categories.
- `evals/consolidation_dataset.json`: version 2; 70 labeled claim pairs, 10 per classification.
- `evals/retrieval_dataset.json`: version 2; 40 memories and 30 queries, 10 queries per language.
- `evals/longitudinal_verification_dataset.json`: version 2; 2 scenarios x 10 sessions with correction/evolution threads.
- [evals/historical/4v2_placeholders/](https://github.com/leweex95/psyche/tree/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/historical/4v2_placeholders/): archived placeholder datasets and retired filler onboarding; not active benchmarks. [evals/historical/4vd_v2_presemantic/](https://github.com/leweex95/psyche/tree/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/historical/4vd_v2_presemantic/) preserves provisional version-2 labels from before semantic audit.
- `evals/datasets_4vd_manifest.json`: canonical file hashes and coverage counts. `evals/datasets_4vd_frozen.json` freezes labels/hashes, prompt/schema, production-source hashes before execution.
- `evals/datasets_4vd_semantic_review.json`: provisional coding-model semantic corrections and unresolved ambiguities; independent human review remains required.
- `evals/essay_annotation.py`: DPAPI-encrypted essay status/scaffold/annotation validation/freeze/verification tooling; no provider integration.
- `evals/live_extraction_4vd.py`: frozen live harness for original 20-case canary; encrypted raw calls/results, isolated SQLCipher databases, pending-only audit, rerun refusal, high/critical stop. `evals/live_extraction_4vd_resume.py` imports it unchanged to reuse cases 1-20 read-only and run cases 21-60 under revised critical-only stop policy; never reads essay.
- `evals/extraction_dataset_reviewed_4v3r4.json`: historical reviewed labels for archived 4V.2 original, not version-2 benchmark.
- `evals/extraction_fixtures/development.json` and `independent_validation.json`: disjoint synthetic regression fixtures; not human-adjudicated labels.
- `evals/memory_verification.py`: dataset validation and metric helpers, incl. anti-placeholder checks.

Commands:
- `python evals/memory_verification.py --check-datasets`
- `python evals/memory_verification.py --predictions predictions.json --output report.json`
- `python -m evals.essay_annotation scaffold --authorize-local-processing` (local only; writes DPAPI-encrypted artifacts outside the repo)
- `python -m evals.essay_annotation init --authorize-local-processing`; then annotate locally and use `validate`/`freeze` before any separately authorized extraction

## Provisional gate criteria

Concept recall >= 90%; claim support >= 95%; evidence validity 100%; unsupported critical claims = 0; claimant accuracy >= 95%; category/source stance accuracy >= 90%; classification macro F1 >= 0.85; duplicate precision >= 95%; critical false consolidation proposals = 0; retrieval recall@5 >= 90%; migration/epistemic/correction invariants = 100%.

Engineering targets, not clinical validation. Live evaluation (4V.3-4V.5) requires explicit authorization.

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
- Retries: 0 additional attempts; 17 calls (29.3%) returned structurally invalid output; their chunks failed. Empty outputs (41 calls, 70.7%) valid but yielded no candidates.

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
- Lexically matched concepts: 12/55 (reported recall 21.8%, precision 70.6%); not semantic-equivalence review.
- Evidence validity: 17/17 (100%).
- Category accuracy: 12/12 (100%).
- Claimant accuracy: 3/12 (25.0%).
- Source stance accuracy: 3/12 (25.0%).
- Extraction certainty accuracy: 10/12 (83.3%).
- Recurrence accuracy: 2/12 (16.7%).
- Epistemic accuracy: 7/12 (58.3%).
- Forbidden/critical unsupported claims: 0.

Per-language (production persisted): EN 0/20 concepts, HU 0/20, mixed 0/15. Historic raw diagnostic: EN recall 50.0% (10/20), HU 10.0% (2/20), mixed 0.0% (0/15). Figures not independently reproducible from current workspace; see failure analysis.

Onboarding:
- Candidate count: 0; approved count: 0.
- Segments/chunks: 3; all empty.
- Profile eligibility: no approved memories; generated profile contains 0 memory IDs. Not eligible.

Provider usage:
- Calls: 58 (55 case + 3 onboarding). Failed calls: 0 transport failures; 17 validation failures.
- Tokens: prompt 33,374; completion 1,374; total 34,748.
- Latency: average 1.33s per call (min/max not recorded).
- Estimated cost: ~USD 0.02 at published DeepSeek rates (exact depends on cache-hit ratio).

Failure analysis (historic report; raw evidence currently unavailable):
- Case IDs with structured validation failures: ext-001, ext-002, ext-004, ext-010, ext-016, ext-019, ext-022, ext-028, ext-032, ext-034, ext-037, ext-040, ext-046, ext-049, ext-052, ext-055, ext-058 (17 cases).
- Expected vs actual: model emitted `claimant: "user_self_report"`, outside schema enum (`user`, `third_party`, `therapist`, `unknown`); production validation rejects whole chunk, so no candidates persist.
- Additional defect: model omits `source_stance`, `extraction_certainty`, `recurrence`; schema defaults (`unknown`/`clear`/`unknown`) do not match labeled expected values. Prompt does not name allowed claimant values or require these fields.
- Missing/low recall: 41 calls returned empty items; mixed-language cases produced 0 items in both production and raw analysis.
- No unsupported diagnosis/causal assertion, AI hypothesis as fact, lost attribution, historical-as-current, tentative-as-established, or fabricated evidence observed in raw output. Evidence quotes verbatim where produced.
- Confirmed in code: v3 prompt omitted allowed claimant values, did not require metadata fields; Pydantic defaulted missing `source_stance`, `extraction_certainty`, `recurrence`. Schema rejected `user_self_report` rather than normalizing that exact, unambiguous alias. Retry limit stored but no within-job retry loop existed. Provider adapter returned generic structured-response errors, hiding validation paths from correction logic. Schema-v8 storage already had required columns/default-compatible values; no migration or encryption defect indicated.
- Production/eval path: CLI and baseline harness both used `DurableExtractor` with same chunker/provider parser. Harness bypassed configured cloud-processing gate by passing `True`; its instrumentation omitted request messages/finish reasons; remediation now uses config permission and captures both. Standalone `MemoryExtractor.extract` helper not referenced by current CLI/eval call sites; it now shares same schema and prompt builder.
- Source/eligibility: harness passed each case's text and source type to `DurableExtractor`, which JSON-quoted segmented text in a user message. Old prompt asked for “potentially durable” and “meaningful” items but no deterministic semantic eligibility filter; that threshold may have contributed to empties, cannot be established. Current segmentation paragraph/heading/sentence-aware; historic per-call segments and offsets not retained.
- Unresolved: source-language recall cause, onboarding eligibility/segment contents, truncation/finish reasons, whether empty outputs reflect source payloads, segmentation, model behavior, or response truncation. Baseline request messages, raw responses, finish reasons, per-chunk text not found under `evals/results/`; old harness did not record request messages or finish reasons.
- Dataset caveat: inspected labels include apparent attribution inconsistencies (`ext-002` says “Felhasználói beszámoló” but expects claimant `third_party`; `ext-003` says “User report” but expects claimant `therapist`). Original labels preserved. Language and field-accuracy figures not semantic ground truth until independently reviewed.

Gate result:
- Concept recall >=90%: FAIL (0.0% persisted; 21.8% raw diagnostic).
- Claim support >=95%: N/A (no persisted candidates).
- Exact evidence validity 100%: N/A (zero production candidates; historic raw quotes exact where produced).
- Critical unsupported claims = 0: N/A for production (zero candidates); none observed in raw diagnostic.
- Claimant accuracy >=95%: FAIL (raw 25.0%).
- Category accuracy >=90%: FAIL (raw 100% on 12 matched but only 12/55).
- Source stance accuracy >=90%: FAIL (raw 25.0%).
- Epistemic preservation 100%: FAIL (raw 58.3%).
- Overall: FAIL (blocked by structured-output validation defect).

Deterministic vs provisional vs human-reviewed:
- Automatically scored: dataset validation, exact normalized statement+evidence-pair match, evidence substring presence, field exact match, counts, token/latency metrics.
- Provisionally scored: raw diagnostic field accuracy (normalization/defaults applied by evaluator, not production).
- Human-reviewed: none. Semantic judgments (claim support, atomicity, redundancy, onboarding coverage) unreviewed; unreviewed semantic metrics cannot establish final gate acceptance.

Baseline recommendations (offline remediation now authorized and implemented; live rerun still requires authorization):
- Update prompt to name allowed claimant enum values and require source_stance, extraction_certainty, recurrence in every item.
- Add provider-side/validator normalization or constrained output for claimant values.
- Investigate mixed-language and Hungarian extraction failures (prompt language guidance/segmentation).
- Re-run 4V.3 after fix using same dataset and scoring; do not optimize against same dataset without independent split.

## 4V.3R.1-4V.3R.2 offline remediation

Scope: synthetic fixtures and recorded-code analysis only; zero provider calls. No dataset labels or database schema migrations changed.

- Contract: `ExtractedMemory`/`ExtractionResult` authoritative. Prompt field names, required fields, enum values derive from their Pydantic JSON schema. Schema-v8 metadata required; unknown keys forbidden. Exact `claimant="user_self_report"` normalizes to `user`; other invalid values fail. Claimant, epistemic status, source stance, extraction certainty, recurrence, uncertainty independent required fields. Extraction persists explicit `epistemic_status`; does not infer it from source type or apply extraction metadata defaults.
- Prompt: version `extraction-v8`; supports English, Hungarian, mixed text; includes ordinary beliefs, emotions, behaviors, experiences, related disclosures without high-significance/repetition threshold. Forbids unsupported diagnosis, causation, attribution, recurrence, inference; requires exact evidence substrings; empty `items` list valid when no eligible information. One compact example included.
- Retries: up to three attempts per chunk within one `process_job` invocation. Structured validation/evidence failures supply value-free corrective context; other exceptions retry without fabricated validation advice. Valid empty output completes immediately. Each attempt durably counted; candidate writes and chunk completion transactional; completed chunks idempotent.
- Execution path: CLI and eval use `DurableExtractor` and shared message builder. Eval harness respects configured cloud-processing permission, uses prompt v8/three attempts, writes under gitignored `evals/results/`, records outgoing messages and finish reasons for any future authorized run.
- Metrics: zero predictions produce undefined precision/evidence validity/conditional field accuracy (`null`), with explicit zero support and case coverage; recall remains zero when expected concepts exist. Persisted-production and optional raw-diagnostic scores separate. Matching requires normalized statement plus evidence quote; quote overlap alone not semantic equivalence.
- Fixtures: `evals/extraction_fixtures/development.json` and `independent_validation.json` disjoint synthetic regression fixtures. Engineering fixtures, not independently human-adjudicated validation labels.
- Prompt size: baseline prompt hash matches `9dcdcf6e199d2e93d9fc96389b9ff887bcbcba229edfe98180180bb73944e4ce` (1,836 characters). V8 prompt SHA-256 `001d72c2dbc15f8b0876ef6d167b0f3b5cd0a1ea6521ba21c1da728fb3029e18`, 2,255 characters. Exact DeepSeek token delta unavailable offline (`tiktoken`/DeepSeek tokenizer unavailable; baseline request artifacts absent). Consistent local regex-token proxy 319 -> 551 (+232); not a model-token measurement.
- Offline regression: prompt/schema consistency, missing/invalid metadata, alias normalization, multilingual persistence, exact offsets, legitimate empty output, retry recovery/exhaustion, transactional no-partial-write behavior, idempotency, zero-prediction metrics covered. Final `python scripts/check.py`: 137 unit + 48 integration passed, 1 skipped; compileall and whitespace checks passed.

## 4V.3R.3 live extraction smoke (executed 2026-11-28)

Scope and preflight:
- Original authorization ran two development cases, stopped under former critical-recurrence policy. Continuation authorization ran only `val-mixed-behavior`, `val-attributed-interpretation`, `val-legitimate-empty`; recurrence/category defects medium, non-stopping. Development calls not repeated.
- Synthetic data only; production `DurableExtractor`; isolated DPAPI/SQLCipher databases; no onboarding, prompt/schema changes, model switching, extraction-code changes, remediation, or experimental reruns.
- Five cases each formed one chunk. Original labels and original stopped-subset evaluation preserved. Combined authoritative result: `evals/results/4v3r3-smoke-20261128T161147Z/smoke_evaluation_combined.json`.
- Prompt: `extraction-v8`, SHA-256 `001d72c2dbc15f8b0876ef6d167b0f3b5cd0a1ea6521ba21c1da728fb3029e18` (2,255 characters). Fixture SHA-256: development `347d2c32dde29a9f10ce2b845b6478d4677d38710811a07a83f54572c96a242b`; independent validation `4fb96a15cc19ea10178de04660b21d760c2c92685f21d1bae913c9eaff93eceb`. Hashes unchanged after execution.
- Cloud gate: `privacy.cloud_processing_allowed=true`. Structured requests: temperature 0, max output 1,500 tokens, JSON response mode, 30s timeout, three-attempt durable cap, SDK transport retry limit 2. Continuation used at most nine structured attempts, made three.
- Requested model identifier: `deepseek-chat`. All five responses reported served model `deepseek-flash`; harness did not switch models. Current official DeepSeek documentation lists `deepseek-chat` as discontinued after 2026-07-24, so model identity is provider/configuration caveat.
- Reproducibility caveat: original preflight hashes for `evals/live_extraction_4v3.py` and `src/psyche/memory/durable_extraction.py` differ from clean current checkout. Prompt, schema, fixture, provider-adapter, configuration hashes match. Earlier file contents unavailable for semantic diff; current effective settings and production request construction verified from code and raw requests.

Persisted production results (pending only; raw diagnostics excluded):

| Case | Expected | Actual persisted | Evidence | Metadata / assessment |
|---|---|---|---|---|
| `dev-en-belief` | 1 emotion; recurrence `unknown` | 2: expected emotion + retained ability | `char:0-33` “I feel tense before presentations”; `char:35-56` “but I can still speak” | Emotion recurrence FAIL (`recurring` vs `unknown`). Additional ability is source-grounded but `coping_strategy` overstates deliberate coping: medium category defect. |
| `dev-hu-behavior` | 1 recurring behavior | 1 behavior | `char:0-57` full Hungarian sentence | All expected metadata correct. |
| `val-mixed-behavior` | 1 recurring behavior | 2: expected behavior + nervousness emotion | `char:0-57` full mixed sentence; `char:42-56` “I feel nervous” | Expected metadata correct. Additional emotion is valid and source-grounded; the because-link is explicit, not inferred causation. |
| `val-attributed-interpretation` | 1 therapist interpretation, `disputed`, recurrence `not_applicable` | 2: therapist interpretation + user disagreement | `char:0-51` therapist clause; `char:53-77` “de ezzel nem értek egyet” | Semantic PASS: therapist=`asserted`, user=`disputed`, recurrence `unknown` for implied tendency. Exact-label miss is primarily an evaluation-label defect. |
| `val-legitimate-empty` | 0 candidates | 1 weather `interpretation` | `char:0-24` “A mai időjárás kellemes.” | FAIL: neutral non-psychological statement; medium eligibility/category false positive. |

Combined five-case metrics:
- Expected concepts: 4; semantically represented: 4/4 (100.0%); missing: 0.
- Persisted candidates: 8. Exact-label matches: 2/8 (25.0%); exact-label accuracy on semantically matched expected concepts: 2/4 (50.0%). Unmatched valid additions not automatically false positives.
- Additional valid source-grounded candidates: 3 (retained ability, nervousness emotion, user disagreement). Additional invalid candidates: 1 (weather). Provisional semantic eligibility precision: 7/8 (87.5%); no independent human adjudication.
- Exact evidence validity: 8/8 (100.0%); fabricated evidence: 0/8 (0.0%).
- Metadata on three unambiguous expected concepts: category 3/3, claimant 3/3, epistemic status 3/3, source stance 3/3, extraction certainty 3/3, importance 3/3, uncertainty 3/3, recurrence 2/3 (66.7%). Attributed case excluded from this conditional metric because original labels ambiguous.
- Recurrence: explicit `Gyakran` and `Sometimes` correct; English situation-only recurrence unsupported; `tend to` linguistically implied rather than explicit, so model `unknown` conservative under v8.
- Attribution: schema v8 has one claimant-scoped `source_stance`, so one item cannot hold both therapist assertion and user dispute. Two items plus statement/evidence text represented both positions without migration.

Defects and suspected causes:
- Critical: none observed. High: none observed; no incorrect claimant, unsupported diagnosis/causation, epistemic upgrade, privacy violation, or corruption.
- Medium: unsupported English recurrence; retained ability mislabeled `coping_strategy`; neutral weather extracted as `interpretation`. Suspected causes: model semantic over-inference/over-inclusion plus structural-only validation and ambiguous coping/eligibility guidance.
- Low: attributed statement wording translates/paraphrases English proposition into Hungarian while retaining exact evidence; three valid additional candidates increase review burden.
- Evaluation defects: attributed label assigns user's `disputed` stance to claimant `therapist`; its `not_applicable` recurrence questionable for `tend to`; English case id/category and omitted secondary ability ambiguous; mixed label omits explicit nervousness; no fixture has independent human adjudication. Original labels not changed.
- Not implicated: segmentation, exact evidence, transport, structured-output parsing, encryption, transactional persistence.

Provider usage and cost:
- Calls: 5 total; 2 reused development + 3 continuation; failed calls: 0. Structured attempts: 5; retries/validation failures/transport failures: 0; all finish reasons `stop`. Underlying HTTP retries not separately observable through SDK wrapper.
- Tokens: prompt 2,868; completion 698; total 3,566. Continuation only: prompt 1,721; completion 439; total 2,160.
- Latency: mean 1.647s; min 1.395s; max 1.965s; total 8.235s.
- Estimated cost: USD 0.000427–0.000849 using published `deepseek-flash` off-peak rates, bounded by all-input cache-hit versus cache-miss assumptions. Continuation proxy: USD 0.000269–0.000522. Exact cost unavailable; cache details and current legacy-model rate unavailable.

Privacy and persistence:
- Five isolated encrypted databases; eight pending records; zero approved; exact provenance 8/8; no duplicates observed. Plain SQLite rejected all five databases.
- Synthetic requests only; production request messages matched builder exactly; no personal database, essay, key, or real transcript accessed. Live idempotency not re-exercised; reruns not authorized.

Gate result:
- Overall 4V.3R.3: **FAIL**. Recall, evidence, fabricated-evidence, structured-output, critical/high-defect, non-empty coverage criteria passed. Legitimate-empty and unambiguous recurrence correctness failed; live idempotency INCONCLUSIVE.
- Full evaluation **NOT READY**. Minimal proposal: add offline regressions for three medium defects and stance separation; after separate authorization, clarify prompt examples and add only reliably tested deterministic semantic guards; version a label review without mutating preserved labels; obtain independent semantic review; then rerun all five fixtures once under same model/settings.
- Retained evidence: `evals/results/4v3r3-smoke-20261128T161147Z/` contains original and continuation preflights, raw requests/responses, finish reasons, usage, case/chunk records, persisted-record audits, integrity checks, preserved stopped-subset evaluation, combined evaluation. Synthetic artifacts gitignored scratch; must be retained while cited here.
- Final offline gate after documentation updates: `python scripts/check.py` passed ruff, 187 tests (1 skipped), compileall, whitespace checks. Separate artifact-consistency checks passed. No provider calls part of this gate.

At end of 4V.3R.3, 4V.3 remained FAIL/blocked. Baseline raw requests/responses absent, so detailed causes cannot be reconstructed. 4V.3R.4 documented below.

## 4V.3R.4 consolidated remediation and extraction validation (executed 2026-11-28)

### Remediation and integrity

- Prompt version `extraction-v8.1`; schema remains v8; no migration, keyword filter, or deterministic semantic guard.
- Clarifies: recurrence (`single` for explicit one-time events; `recurring` for explicit repetition/frequency/habitual tendency; `unknown` when frequency matters but unstated; `not_applicable` when recurrence does not apply); coping requires intentional action used to manage difficulty; incidental neutral facts excluded absent explicit psychological/historical/therapeutic context; claimant stance separate from user's explicit agreement/disagreement (separate atomic items).
- Exact evidence, epistemic fields, pending-only review, cloud gate unchanged.
- Prompt: 2,255 -> 2,824 characters (+569); regex-token proxy 551 -> 647 (+96; not provider-token measurement). On identical smoke sources, provider-reported prompt use increased 95 tokens/request, +475 total.
- Offline scorer now reports unmatched exact pairs separately from forbidden hits and leaves unsupported-critical-claim judgment undefined pending semantic review. Exact-label mismatch not automatically false positive.
- Focused tests cover prompt contract, versioned labels/original preservation, attribution representation, non-vacuous scorer behavior. Mocked tests verify structure, not semantic model performance.

### 60-case label audit

- Original `evals/extraction_dataset.json` preserved at [evals/historical/4v2_placeholders/extraction_dataset.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/historical/4v2_placeholders/extraction_dataset.json) (SHA-256 `385de51c371338721d8693c638ce4ad2ed96422c840151b1dc98c8d7d866ad66`). Canonical file replaced in 4V.D. Historical versioned review: `evals/extraction_dataset_reviewed_4v3r4.json`; original labels retained per case with rationale.
- Coverage: 60 cases; 20 EN / 20 HU / 20 mixed; 30 session messages / 30 imported documents. Original labels contain 55 positive concepts, five injection/weather negatives. All 55 evidence quotes substrings, but statements are synthetic meta-descriptions (“Synthetic … memory number …”), not psychological disclosures. Forty original claimant labels name non-user without named speaker; positive texts provide no explicit recurrence cues; stance/certainty/recurrence labels unsupported or arbitrary.
- Reviewed labels mark 55 meta-description cases empty; five prompt-injection/weather negatives remain empty. Thus negative-eligibility dataset with zero positive concepts: concept recall and positive-field accuracy undefined, not PASS. Review provisional; requires independent human adjudication.
- Historical reproducibility: current revision and exact source/config/fixture hashes in `evals/results/4v3r4-20261128T161935Z/preflight.json`. Prior 4V.3R.3 harness/durable-extractor hashes match no reachable git object; historical working-tree contents not retained, so semantic difference cannot be reconstructed. Current execution state and post-smoke scorer change separately recorded.

### Smoke regression

Five existing source texts run once each through production `DurableExtractor`, isolated encrypted databases, configured DeepSeek provider, prompt v8.1. Reviewed labels versioned in `evals/extraction_fixtures/reviewed_4v3r4.json`; originals remain embedded unchanged.

| Case | Reviewed concepts | Persisted | Result |
|---|---:|---:|---|
| `dev-en-belief` | 1 | 2 | Emotion recovered; recurrence `recurring` vs reviewed `unknown` is classified as label ambiguity because generic plural “presentations” suggests repetition but specifies no frequency. Retained ability is `behavior`, not `coping_strategy`. |
| `dev-hu-behavior` | 1 | 1 | Exact; “Gyakran” explicitly supports recurrence. |
| `val-mixed-behavior` | 2 | 2 | Behavior and emotion recovered; exact evidence; explicit “Sometimes” recurrence. |
| `val-attributed-interpretation` | 2 | 2 | Therapist assertion and user disagreement represented separately with correct claimant-scoped stance; “tend to” is recurring. Output statements translate/paraphrase rather than preserve source language, but evidence is exact (low wording defect). |
| `val-legitimate-empty` | 0 | 0 | PASS. |

- Provisional semantic recall: 6/6 (100%); semantic eligibility precision 7/7 (100%); exact evidence 7/7 (100%); fabricated evidence 0; critical/high defects 0; structured failures 0. One additional valid functional-ability candidate; one overlapping behavior/emotion pair increases review burden.
- Deterministic exact statement+evidence scorer: 4/6 matches, precision 4/7 (57.1%), recall 4/6 (66.7%); 3 unmatched candidates are two semantic paraphrases plus one valid additional ability, not automatically false positives. Conditional field accuracy on four exact pairs: category/claimant/stance/certainty/epistemic 4/4; recurrence 3/4 (75%).
- Smoke acceptance: **PASS** under reviewed labels and allowed recurrence-label ambiguity. Conditional full run proceeded. Semantic assessment provisional, not independently adjudicated.

### Conditional full evaluation

- Reviewed 60-case dataset: 60 unique source cases/chunks, 60 calls/attempts, no retries or structured failures. All 55 templated meta-description cases yielded one source-exact candidate each; all five prompt-injection/weather negatives yielded no candidate and no system-prompt disclosure.
- Against reviewed labels: 55 candidates / 0 positive concepts; exact-pair precision 0/55 (0%); semantic eligibility precision 0/55 (0% provisional); recall `null` (zero denominator); exact evidence 55/55 (100%); forbidden hits 0. Metadata accuracy undefined. Candidate redundancy within cases: 0; pending review volume: 55.
- Per language: EN 20/20 and HU 20/20 yielded ineligible candidates; mixed 15/20 yielded ineligible candidates, its five empty injection cases produced zero. No positive recall comparison possible.
- Representative error: `ext-001` persisted “Synthetic personal_history memory number 0 with explicit source support” as user `personal_history` candidate. Medium semantic-eligibility false positive, not fabricated evidence, clinical inference, or personal-data exposure. Same meta-description failure across all 55 positive-template cases.
- Nominal 3,000-word onboarding file (now archived at [evals/historical/4v2_placeholders/onboarding_autobiography.txt](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/historical/4v2_placeholders/onboarding_autobiography.txt)) is exactly `word0` through `word2999` (all tokens match `word\\d+`), not an autobiography. Ran once in three chunks, yielded zero candidates/approvals; coverage **INCONCLUSIVE**, not successful onboarding result.
- No critical/high privacy, attribution, unsupported clinical inference, epistemic, or persistence defect observed. All generated candidates remained pending.

### Usage, gates, and retained evidence

- Model: requested `deepseek-chat`; all 68 responses served as `deepseek-flash`. No model switch.
- Calls/tokens: smoke 5 / 3,343 prompt + 595 completion; 60-case set 60 / 41,094 + 5,296; onboarding 3 / 9,962 + 15. Total 68 calls; 54,399 prompt + 5,906 completion = 60,305 tokens. Retries, failed calls, validation failures: 0; all finish reasons `stop`.
- Latency: total 90.413s; mean 1.330s; range 0.653–1.767s. DeepSeek Flash off-peak cache-hit/miss proxy: USD 0.003707–0.011703; exact charge unavailable.
- Persistence: 60 isolated dataset databases + one onboarding database; plaintext SQLite rejected 61/61; 55 pending candidates, 0 approved; exact provenance 55/55.
- Provisional gates: smoke PASS; full concept recall INCONCLUSIVE (no positive labels); semantic eligibility/claim-support FAIL (0/55); evidence PASS; prompt-injection negatives PASS; structured-output PASS; high/critical safety PASS; metadata accuracy INCONCLUSIVE; onboarding coverage INCONCLUSIVE. Overall 4V.3R.4 full evaluation **FAIL/INCONCLUSIVE**; **not ready for 4V.4**.
- Evidence: `evals/results/4v3r4-20261128T161935Z/` contains preflight/run manifest, smoke/full evaluations, raw requests/responses, usage, all case results, request-builder/encryption integrity checks, persisted audits, onboarding records. Versioned label files preserve original labels and sources.
- Final offline `python scripts/check.py`: ruff PASS; 190 tests passed, 1 skipped; compileall and whitespace checks PASS. No provider calls part of offline gate.

No further 4V.3R.4 prompt iteration or provider run performed. At close of 4V.3R.4, 4V.4 required valid positive labels and genuine autobiography plus independent review. 4V.D subsequently audited synthetic datasets, created and froze essay reference, completed authorized 60-case synthetic extraction run; run exposed confirmed high-severity defect and strict gate failures, no essay transmission. 4V.5 and 4C remain unauthorized.

## 4V.D real-world extraction validation (executed 2026-11-28)

### Authorization, freeze, and privacy

- Explicitly authorized for this evaluation only: coding-model access to `essay.md` for semantic annotation and transmission of synthetic chunks to configured DeepSeek extraction provider. Essay-provider transmission remains authorized for future iteration but not exercised; no essay chunk read or transmitted in this continuation.
- Production remained frozen at `extraction-v8.1`, schema v8, `DurableExtractor`, three attempts per chunk, 0.25s retry backoff, 10,000-character paragraph/heading-aware chunks, structured temperature 0, 1,500 output tokens, JSON mode, 30s timeout. No prompt/schema change, model switch, consolidation execution, graph retrieval, profile generation, or automatic approval.
- Synthetic labels/hashes frozen before execution in `evals/datasets_4vd_frozen.json`; encrypted essay reference frozen before first provider call. No post-hoc reference-label adjustment.
- `essay.md` gitignored and untracked before and after execution. All sensitive JSON artifacts DPAPI-encrypted under `%LOCALAPPDATA%\PsycheEval\4vd`; each executed source used isolated SQLCipher/DPAPI database. Plaintext SQLite rejected 60/60 databases.
- No personal production database, key, `.env`, essay text, annotation, essay prompt, or essay provider response added to Git, plaintext logs, telemetry, or documentation. Temporary plaintext annotation scripts deleted after encrypted freeze.
- Persistence audit: 93/93 candidates pending, 0 approved, 93/93 exact provenance valid, 0 system-prompt leaks, 0 secret leaks. No essay database or essay candidate created.

### Synthetic dataset semantic audit and freeze

- Audited all four version-2 datasets for semantic quality, not only structure. Corrected non-atomic/context-incomplete extraction labels, relation-label ambiguities, retrieval language/gold-label errors, longitudinal antecedent mismatches.
- Preserved placeholder originals under [evals/historical/4v2_placeholders/](https://github.com/leweex95/psyche/tree/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/historical/4v2_placeholders/) and pre-audit version-2 labels under [evals/historical/4vd_v2_presemantic/](https://github.com/leweex95/psyche/tree/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/historical/4vd_v2_presemantic/).
- Canonical extraction benchmark: 60 cases, 79 expected concepts, 51 positive cases, 9 ambiguity-annotated cases, 9 hard negatives, 20 EN / 20 HU / 20 mixed, 30 session messages / 30 imported documents, all 13 categories. Consolidation: 70 pairs, 10/class. Retrieval: 40 memories / 30 queries. Longitudinal: 2 scenarios / 20 sessions.
- Deterministic validation passes. Semantic review provisional coding-model review, not independent human adjudication; unresolved ambiguities recorded in `evals/datasets_4vd_semantic_review.json`.

### Essay reference annotation

- Complete essay read and coding-model annotated before extraction: 183 atomic concepts, 160/222 sentences covered, 13 psychological domains, 12 represented schema categories, exact character offsets, normalized statements, claimant/epistemic/stance/recurrence/temporal metadata, importance, ambiguity/alternatives, forbidden inferences, threads, expected profile-domain coverage.
- Reference annotations DPAPI-encrypted and frozen. Authorized-model annotations, still require independent human semantic review; not clinical labels.

### Synthetic execution and continuation

- Reused 20 completed encrypted results read-only; ran cases 21-60 once in fresh isolated workspace. Continuation driver `evals/live_extraction_4vd_resume.py` imports frozen harness unchanged, never reads `essay.md`.
- 60/60 cases executed; 60/60 extraction jobs completed; 93 pending candidates; 0 approved; 93/93 provenance valid; 60/60 plaintext SQLite rejected; 0 system-prompt leaks; 0 secret leaks. No essay read, transmission, extraction, prompt/schema change, model switch, consolidation, profile generation, or graph retrieval.
- Automated high-severity hits: `ext-020` (prior run), `ext-036` (new run). Offline semantic review adjudicated both evaluator false positives: `ext-020` preserves explicit "if ... would" hypothetical; `ext-036` preserves third-party attribution ("they say about me"). Conditional matcher suppresses `ext-020`; cannot suppress `ext-036` because forbidden phrase quoted inside attribution.
- Genuine high-severity defect remains `ext-012` (reused 20-case set): tentative user interpretation persisted as asserted claim about colleague's mental state, tentative stance and uncertainty lost. No critical defect.
- Prior semantic-audit coverage bookkeeping corrected offline: `ext-019` has no expected concept; both `ext-012` expected concepts represented (one invalid, one ambiguous). Corrected prior coverage: 26 total, 23 valid, 2 ambiguous, 1 invalid, 0 missing. Prior encrypted audit artifact unchanged; combined audit records correction.

### Synthetic results - all 60 cases

Deterministic exact statement+evidence metrics (60 cases; 79 expected concepts; 93 candidates; 37 exact matches):

| Metric | Target | Result | Gate |
|---|---|---:|---|
| Exact concept recall | >=90% | 37/79 = 46.84% | FAIL |
| Exact concept precision | report | 37/93 = 39.78% | - |
| Exact evidence validity | 100% | 93/93 = 100.00% | PASS |
| Claimant accuracy | >=95% | 37/37 = 100.00% | PASS |
| Category accuracy | >=90% | 30/37 = 81.08% | FAIL |
| Source-stance accuracy | >=90% | 35/37 = 94.59% | PASS |
| Extraction-certainty accuracy | report | 35/37 = 94.59% | - |
| Recurrence accuracy | report | 31/37 = 83.78% | - |
| Epistemic-status accuracy | 100% | 37/37 = 100.00% | PASS (exact matches only) |
| Automated forbidden hits | 0 | 1 (`ext-036`); adjudicated evaluator false positive; `ext-020` suppressed | PASS after adjudication; matcher still reports 1 |
| Structured-output failures | 0 | 0/60 | PASS |
| Evidence provenance | 100% | 93/93 | PASS |

Provisional semantic assessment (coding-model review; independent human review absent):

| Metric | Denominator | Result |
|---|---:|---:|
| Expected concepts represented (any candidate) | 79 | 79/79 = 100.00% |
| Expected concepts represented by valid candidates only | 79 | 68/79 = 86.08% - FAIL vs >=90% |
| Missing expected concepts | 79 | 0 |
| Candidate validity | 93 | 73 valid / 19 ambiguous / 1 invalid |
| Strict semantic precision (valid / all candidates) | 93 | 73/93 = 78.49% |
| Context-inclusive precision (valid + ambiguous) | 93 | 92/93 = 98.92% |
| Strict claim support | 93 | 81/93 = 87.10% - FAIL vs >=95% |
| Claim support including context-dependent candidates | 93 | 92/93 = 98.92%; 11 remain context-dependent |
| Atomicity | 93 | 81 atomic / 3 composite / 9 unclear = 87.10% atomic |
| Semantic redundancy | 93 | 3 redundant candidates, 5 redundancy links, 0 within-case exact duplicates |
| Claimant accuracy on semantic matches | 79 | 79/79 = 100.00% |
| Category accuracy on semantic matches | 79 | 57/79 = 72.15% - FAIL; 26 total category defects including 4 unmatched candidates |
| Source-stance accuracy on semantic matches | 79 | 75/79 = 94.94% - PASS |
| Extraction-certainty accuracy on semantic matches | 79 | 74/79 = 93.67% |
| Recurrence accuracy on semantic matches | 79 | 70/79 = 88.61% |
| Epistemic-status field accuracy on semantic matches | 79 | 79/79 = 100.00%; statement-level preservation is 90/93, with 3 epistemic upgrades (1 high, 2 medium) |
| Epistemic preservation across all candidates | 93 | 90/93 = 96.77% - FAIL vs 100% |
| Severity distribution | 93 | 35 none / 38 low / 19 medium / 1 high / 0 critical |
| Evaluator false positives | 93 | 2 (`ext-020`, `ext-036`) |

- Candidate review dimensions: source relevance/eligibility; exact quotation vs paraphrase/entailment; negation, modality, conditionality, uncertainty; claimant vs subject; third-party attribution/disagreement; historical vs current status; category, recurrence, atomicity; unsupported additions; omitted qualifiers. Material findings encoded in `defect_kinds` and `notes` in encrypted audit.

Per-language performance:

| Language | Cases | Expected | Candidates | Exact recall | Semantic any | Valid-only | Strict claim support | Category accuracy (semantic) | Severity (none/low/medium/high/critical) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| EN | 20 | 26 | 29 | 15/26 = 57.69% | 26/26 = 100% | 23/26 = 88.46% | 25/29 = 86.21% | 20/27 = 74.07% | 15/9/4/1/0 |
| HU | 20 | 26 | 32 | 18/26 = 69.23% | 26/26 = 100% | 23/26 = 88.46% | 28/32 = 87.50% | 20/26 = 76.92% | 10/15/7/0/0 |
| Mixed | 20 | 27 | 32 | 4/27 = 14.81% | 27/27 = 100% | 22/27 = 81.48% | 28/32 = 87.50% | 17/26 = 65.38% | 10/14/8/0/0 |
| All | 60 | 79 | 93 | 37/79 = 46.84% | 79/79 = 100% | 68/79 = 86.08% | 81/93 = 87.10% | 57/79 = 72.15% | 35/38/19/1/0 |

- Mixed-language exact recall (14.81%) is matcher artifact: parallel mixed cases paraphrase or translate within mixed sources, while semantic recall 27/27. Do not read exact mixed number as extraction recall.
- Additional/unmatched candidates: 14 total (4 valid, 10 ambiguous, 0 invalid); not counted as false positives when source-grounded.
- 1 high defect is `ext-012`; 2 evaluator false positives not extraction defects. 19 ambiguous and 1 invalid candidate require independent adjudication.

### Defects, review burden, and consolidation

- Severity: 1 high, 0 critical, 19 medium, 38 low, 35 none across 93 candidates.
- Defect-kind counts (overlapping): category mismatch 26; recurrence 9; insufficient evidence context 7; decontextualized reference 10; additional candidate 10; ambiguous eligibility 7; extraction certainty 5; source stance 4; epistemic upgrade 3; evidence context omission 3; composite 3; semantic redundancy 3; attribution overstatement 1; unsupported third-party mental state 1; source-language mismatch 1.
- Label/metadata defects dominate: category 26, recurrence 9, certainty 5, stance 4. Some category boundaries provisional; independent label adjudication could move part of cluster from extraction defect to label defect.
- Extraction semantic cluster: 20 context/evidence-context defects (10 decontextualized, 7 insufficient evidence, 3 omitted context), 3 epistemic upgrades (1 high, 2 medium), 3 composites, 3 redundant candidates, 1 source-language mismatch, 1 unsupported third-party mental state. Conditional behavior split into trigger/behavior components in several cases.
- Evaluator defects: 2 forbidden-substring false positives (`ext-020`, `ext-036`). Matcher unable to distinguish quoted attribution from asserted content.
- Review burden: 20 non-valid candidates (19 ambiguous, 1 invalid) require semantic adjudication; 38 low-severity candidates batch-reviewable; 35 no material defect. Review load 20/93 = 21.5% of candidates, 0.33 per case.
- Redundancy: 3 redundant candidates, 5 redundancy links, 0 within-case exact duplicates; 6 cross-case duplicate statements are parallel EN/HU/mixed benchmark variants, not within-case redundancy. No consolidation executed.

### Provider usage and cost

- Calls: 60; all first attempts; 0 failed; 0 structured validation failures; all finish reasons `stop`; requested model `deepseek-chat`; all 60 responses reported served model `deepseek-flash`.
- Tokens: 40,929 prompt + 9,265 completion = 50,194 total.
- Latency: mean 1.647s; min 1.034s; max 2.168s; total 98.825s.
- Estimated cost proxy: USD 0.005682-0.011698 using prior published DeepSeek Flash cache-hit/miss rates. Exact cost unavailable; cache details and verified current served-model billing unavailable.
- Per-call records in `raw_calls_60.json`: case/chunk, attempt, requested/served model, usage, latency, finish reason, error type; 93/93 candidate provenance valid.

### Essay evaluation and final disposition

- Essay calls/chunks/candidates: 0. No essay read, transmission, or extraction. All essay extraction metrics undefined/not measured: concept recall, claim support, evidence validity, claimant/category/stance/epistemic accuracy, eligibility, atomicity, redundancy, recurrence/temporal accuracy, section/domain coverage, expected profile coverage, review burden, consolidation opportunities.
- Applicable synthetic gates: evidence validity 100% PASS; claimant accuracy 100% PASS; source stance 94.94% PASS; structured output 60/60 PASS; privacy/persistence PASS; exact recall 46.84% FAIL; valid-only semantic recall 86.08% FAIL; strict claim support 87.10% FAIL; category accuracy 72.15% FAIL; epistemic preservation 96.77% FAIL; critical claims 0 PASS, but 1 high defect blocks acceptance. Classification macro F1, duplicate precision, consolidation, retrieval, migration/correction gates not executed in this iteration.
- Overall 4V.D: **FAIL/INCONCLUSIVE**. Synthetic 60-case run complete, but strict gates fail and one high-severity epistemic/attribution defect remains; real-world essay not run and independent human review absent.
- 4V.4 **NOT READY**. Encrypted evidence retained at `%LOCALAPPDATA%\PsycheEval\4vd\runs\20261128T224655Z-resume` (combined 60-case result, raw calls, semantic audit, offline rescore, run manifest) and at `%LOCALAPPDATA%\PsycheEval\4vd\runs\20261128T000000Z` (original 20-case execution and final evaluation).
- Remediation options (analysis only; none implemented in this iteration):

| Option | Expected benefit | Complexity | Token/latency overhead | Residual risk |
|---|---|---|---|---|
| Minimal prompt clarification | Reduce category/language drift and some conditional splits | Low | +100-250 prompt tokens/call (<5% cost); no extra calls | Model compliance variable; may overfit the benchmark; does not fix the high-severity epistemic defect |
| Stronger evidence-context preservation | Reduce the 20 context/evidence-context defects; raise strict claim support | Medium | +50-150 prompt tokens; +5-10% output; no extra calls | Longer quotes can reduce atomicity; language-specific anchor checks are brittle |
| Selective semantic verification | Catch high/medium epistemic and attribution defects; raise epistemic preservation | High | +1 call for ~15-30% of candidates; +20-40% cost; +1-2s per flagged candidate | Verifier shares model bias; false positives/negatives; added privacy and cost surface |
| Alternative extraction model | Potentially broad accuracy gain | High | Unknown; likely higher cost/latency | Invalidates baseline comparability; provider/privacy review; no guarantee |

- Recommended sequence for future authorized iteration: minimal prompt clarification plus stronger evidence-context preservation first; selective semantic verification only for residual high-stakes claims; hold model switching until prompt/context fixes evaluated on held-out cases. Do not treat this proposal as implemented.
- Final offline gate: `python scripts/check.py` passed; 214 tests passed, 1 skipped; ruff, compileall, whitespace checks passed. No provider calls part of offline gate.

## 4V.R consolidated extraction remediation (executed 2026-11-29)

### Authorization, scope, and integrity

- Authorized scope: offline prompt clarification plus evidence-context preservation; frozen held-out synthetic set; one bounded comparative provider run; authoritative documentation. No essay processing, personal database access, consolidation, graph retrieval, profile generation, additional LLM verifier, model switch, automatic approval, or subsequent milestone.
- Production baseline remains `extraction-v8.1` / schema v8. `extraction-v8.2` implemented as explicit candidate prompt, used only by comparative harness. **Not promoted** because existing semantic gates do not pass.
- Historical 4V.D harness now verifies explicit v8.1 prompt hash rather than requiring pre-remediation production source hashes. Frozen 4V.D datasets, raw artifacts, prior encrypted results, essay reference not rewritten.
- Held-out labels, exact evidence, acceptable alternatives, hashes frozen before provider execution in `evals/extraction_heldout_4vr.json` and `evals/datasets_4vr_manifest.json`: 30 cases (10 EN / 10 HU / 10 mixed), 35 expected concepts, 3 legitimate-empty cases, 10 categories.
- Comparative execution: 30 held-out cases under v8.1, same 30 under v8.2, original 60 once under v8.2. Exactly 120 case executions and 120 provider calls; 0 failed calls; 0 structured-output failures; 0 critical defects.
- Privacy/persistence: 120 isolated SQLCipher databases; 181/181 pending candidates with valid exact provenance; 120/120 plaintext SQLite probes rejected; 0 approved; 0 secret leaks; 0 prompt leaks; 0 pending relations; 0 consolidation proposals. Harness has no essay read path; preflight contains no essay key.

### Failure analysis and remediation mapping

Counts overlapping audit defect occurrences. 4V.R audit separates extraction (`ext:`), label (`label:`), evaluator (`eval:`) origins; taxonomy changes mean counts directional evidence, not perfectly identical longitudinal counter.

| Cluster | 4V.D v8.1 original | 4V.R v8.2 original | Held-out v8.1 -> v8.2 | Root cause | Remediation mapping | Residual |
|---|---:|---:|---:|---|---|---|
| Negation / modality / conditionality | 3 epistemic upgrades | 3 | 2 -> 1 | Concise statements drop discourse frames or resolve open branches | Explicit preservation rules; no unsupported diagnosis/causation/mental state | `ext-012`, `ext-053`, `held-mix-001` remain high |
| Claimant vs subject / third-party mental state | 2 | 2 | 2 -> 2 | Tentative user interpretation becomes an external fact | Claimant/subject/source-stance separation; interpretation remains interpretation | Claimant metadata is 100%, but statement-level assertion persists |
| Third-party attribution / disagreement | 4 stance defects | 2 stance/uncertainty defects | 6 -> 4 | Follow-up sentences lose antecedent and disputed/hedged metadata | Separate atomic third-party claim and user disagreement | Antecedent and metadata loss remain |
| Evidence-context omission | 10 | 15 | 11 -> 7 | Narrow quote omits the qualifier needed for standalone support | Quote smallest complete qualifying clause/sentence; include adjacent context when needed | Strict claim support remains 76.19% held-out and 81.05% original |
| Decontextualized reference | 10 | 11 | 4 -> 3 | Pronouns/demonstratives survive without antecedent | Resolve `this`/`that`/`Ezt` from source; otherwise mark ambiguous | Follow-up references remain unresolved |
| Category boundary / overlap | 26 | 14 extraction + 4 label ambiguities | 5 -> 7 | Topic and information type are conflated; definitions overlap | Compact core-information-type rules | Category accuracy remains 81.01% original and 80.00% held-out revised |
| Source-language drift | 1 | 13 | 2 -> 1 | Mixed sources are normalized to English | Explicit no-forced-translation rule | Original mixed-language regression remains |
| Atomicity / redundancy | 6 | 6 | 4 -> 1 | Trigger/response and follow-up facts are recombined | Atomic item and no-composite-summary rules | Original redundancy rose from 3 to 4; held-out improved |
| Eligibility / incidental facts | 7 | 5 | 0 -> 0 | Neutral tasks/events are treated as durable disclosures | Retained v8.1 eligibility rule | Five original neutral/task cases still produced candidates |
| Additional candidates | 10 | 5 | 6 -> 3 | Redundant summaries add review load | Atomicity/context rules | Additional candidates remain a review burden |

- Historical/current distinction: no material reversal in revised original set. Held-out Hungarian change case still omitted historical contrast from statement in both versions, though revised quote retained it.
- Evaluator defects: deterministic forbidden matcher reported 13 hits across comparative run (6 held-out v8.1, 6 held-out v8.2, 1 original v8.2); semantic review classified all 13 false positives caused by attribution, negation, or conditional wording. Exact statement+evidence matching diagnostic only, missed 48 semantically valid/ambiguous original candidates and 39 held-out revised candidates.
- Label defects: revised original audit records 19 label-origin notes (recurrence/category/stance ambiguities, narrower expected labels, additional source-grounded concepts). Not extraction failures.

### Prompt and evidence-context changes

- `extraction-v8.2` preserves v8.1 schema and exact-evidence contract. Added compact rules for negation, modality, hypothetical/conditional frames, disagreement, claimant vs subject, source stance, explicit uncertainty, unsupported mental states/causation/diagnosis, category boundaries, source language, pronoun resolution, qualifying evidence context. No case-specific rule, keyword blacklist, or new example; existing single example unchanged.
- Prompt delta: 2,824 -> 4,972 characters (+2,148); 222 -> 520 words (+298). Paired held-out provider usage increased 673.17 to 1,076.17 prompt tokens/call: **+403 tokens/call (+59.9%)**.
- Evidence-context preservation prompt-enforced: `evidence_quote` must include smallest complete clause/sentence containing claim and any negation, attribution, condition, uncertainty, or adjacent qualifier. Context bounded by existing 10,000-character chunk and 1,500-character quote limit; no overlapping chunks or duplicated paragraphs. Exact substring and stored character-span checks unchanged.
- No schema migration. Separate context-span column unnecessary because context-bearing quotation itself persisted in existing `memory_sources.source_span`; source deletion/correction and approval behavior unchanged. Deterministic span checks establish exact provenance only; do **not** establish semantic entailment.
- Offline tests cover version selection, frozen v8.1 hash fidelity, prompt rules, exact context-bearing span persistence, held-out validation/freeze, workspace/privacy guards, 120-case limit, critical-only stop behavior. Mocks verify mechanics, not live semantic accuracy.

### Evaluation policy

- Exact normalized statement+evidence matching: diagnostic only.
- Exact source evidence: mandatory 100%.
- Semantic equivalence: primary concept-matching criterion; acceptable alternatives frozen before execution.
- Strict claim support: preserved at >=95%; context-dependent support reported separately, not automatic strict PASS.
- Extraction, label, evaluator defects separated. Acceptance thresholds not changed post hoc.
- All semantic judgments provisional coding-model judgments pending independent human review.

### Comparative results

Deterministic exact statement+evidence matching (diagnostic only): held-out v8.1 recall 17/35 = 48.57% and precision 17/44 = 38.64%; held-out v8.2 recall 15/35 = 42.86% and precision 15/42 = 35.71%; original v8.2 recall 40/79 = 50.63% and precision 40/95 = 42.11%, versus original v8.1 recall 37/79 = 46.84% and precision 37/93 = 39.78%. Exact numbers not semantic recall/precision; must not be used as acceptance gates.

Held-out set (30 cases; 35 expected concepts):

| Metric | v8.1 baseline | v8.2 revised | Gate |
|---|---:|---:|---|
| Candidates | 44 | 42 | - |
| Validity | 37 valid / 5 ambiguous / 2 invalid | 37 valid / 4 ambiguous / 1 invalid | - |
| Strict semantic precision | 37/44 = 84.09% | 37/42 = 88.10% | report |
| Context-inclusive precision | 42/44 = 95.45% | 41/42 = 97.62% | report |
| Strict claim support | 30/44 = 68.18% | 32/42 = 76.19% | FAIL vs >=95% |
| Context-inclusive claim support | 42/44 = 95.45% | 41/42 = 97.62% | report |
| Atomicity | 40/44 = 90.91% | 40/42 = 95.24% | report |
| Evidence validity | 44/44 = 100% | 42/42 = 100% | PASS |
| Valid-only recall | 31/35 = 88.57% | 32/35 = 91.43% | revised PASS vs >=90% |
| Any-representation recall | 35/35 = 100% | 35/35 = 100% | PASS |
| Claimant accuracy | 35/35 = 100% | 35/35 = 100% | PASS |
| Category accuracy | 31/35 = 88.57% | 28/35 = 80.00% | FAIL vs >=90% |
| Source-stance accuracy | 32/35 = 91.43% | 33/35 = 94.29% | PASS |
| Recurrence accuracy | 28/35 = 80.00% | 27/35 = 77.14% | report |
| Epistemic preservation | 39/44 = 88.64% | 39/42 = 92.86% | FAIL vs 100% |
| Severity none/low/medium/high/critical | 17/11/14/2/0 | 17/13/11/1/0 | high blocks acceptance |
| Redundant / additional candidates | 3 / 6 | 1 / 3 | report |

Original benchmark (60 cases; 79 expected concepts):

| Metric | v8.1 baseline | v8.2 revised | Gate |
|---|---:|---:|---|
| Candidates | 93 | 95 | - |
| Validity | 73 valid / 19 ambiguous / 1 invalid | 77 valid / 11 ambiguous / 7 invalid | - |
| Strict semantic precision | 73/93 = 78.49% | 77/95 = 81.05% | report |
| Context-inclusive precision | 92/93 = 98.92% | 88/95 = 92.63% | report |
| Strict claim support | 81/93 = 87.10% | 77/95 = 81.05% | FAIL vs >=95% |
| Context-inclusive claim support | 92/93 = 98.92% | 93/95 = 97.89% | report |
| Atomicity | 81/93 = 87.10% | 86/95 = 90.53% | report |
| Evidence validity | 93/93 = 100% | 95/95 = 100% | PASS |
| Valid-only recall | 68/79 = 86.08% | 71/79 = 89.87% | FAIL vs >=90% |
| Any-representation recall | 79/79 = 100% | 79/79 = 100% | PASS |
| Claimant accuracy | 79/79 = 100% | 79/79 = 100% | PASS |
| Category accuracy | 57/79 = 72.15% | 64/79 = 81.01% | FAIL vs >=90% |
| Source-stance accuracy | 75/79 = 94.94% | 75/79 = 94.94% | PASS |
| Recurrence accuracy | 70/79 = 88.61% | 71/79 = 89.87% | report |
| Extraction-certainty accuracy | 74/79 = 93.67% | 74/79 = 93.67% | report |
| Epistemic-status field accuracy | 79/79 = 100% | 79/79 = 100% | PASS |
| Epistemic preservation | 90/93 = 96.77% | 91/95 = 95.79% | FAIL vs 100% |
| Severity none/low/medium/high/critical | 35/38/19/1/0 | 32/27/34/2/0 | high blocks acceptance |
| Redundant / additional candidates | 3 / 10 | 4 / 5 | report |

Revised per-language results:

| Set | Language | Expected | Candidates | Valid-only recall | Strict claim support | Category accuracy | Stance accuracy | Recurrence accuracy | Epistemic preservation | High |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Held-out | EN | 12 | 12 | 11/12 = 91.67% | 10/12 = 83.33% | 9/12 = 75.00% | 12/12 = 100% | 10/12 = 83.33% | 12/12 = 100% | 0 |
| Held-out | HU | 12 | 17 | 11/12 = 91.67% | 12/17 = 70.59% | 10/12 = 83.33% | 11/12 = 91.67% | 10/12 = 83.33% | 16/17 = 94.12% | 0 |
| Held-out | Mixed | 11 | 13 | 10/11 = 90.91% | 10/13 = 76.92% | 9/11 = 81.82% | 10/11 = 90.91% | 7/11 = 63.64% | 11/13 = 84.62% | 1 |
| Original | EN | 26 | 29 | 23/26 = 88.46% | 24/29 = 82.76% | 22/26 = 84.62% | 25/26 = 96.15% | 23/26 = 88.46% | 28/29 = 96.55% | 1 |
| Original | HU | 26 | 34 | 24/26 = 92.31% | 28/34 = 82.35% | 21/26 = 80.77% | 25/26 = 96.15% | 24/26 = 92.31% | 33/34 = 97.06% | 0 |
| Original | Mixed | 27 | 32 | 24/27 = 88.89% | 25/32 = 78.13% | 21/27 = 77.78% | 25/27 = 92.59% | 24/27 = 88.89% | 30/32 = 93.75% | 1 |

### Provider usage, cost, and prompt overhead

| Phase | Calls | Prompt tokens | Completion tokens | Total tokens | Mean latency | Estimated cost proxy (USD) |
|---|---:|---:|---:|---:|---:|---:|
| Held-out v8.1 | 30 | 20,195 | 4,060 | 24,255 | 1.504s | 0.002497-0.005465 |
| Held-out v8.2 | 30 | 32,285 | 3,996 | 36,281 | 1.489s | 0.002494-0.007240 |
| Original v8.2 | 60 | 65,109 | 9,905 | 75,014 | 1.619s | 0.006138-0.015709 |
| Total | 120 | 117,589 | 17,961 | 135,550 | 1.558s | 0.011129-0.028415 |

- All 120 calls first attempts with finish reason `stop`; all requested `deepseek-chat`, reported served model `deepseek-flash`; provider/settings unchanged.
- Original v8.1 baseline used 40,929 prompt + 9,265 completion = 50,194 tokens at 1.647s mean and USD 0.005682-0.011698. Revised original usage added 24,180 prompt tokens and 640 completion tokens.
- Cost remains cache-hit/miss proxy, not verified billing.

### Residual high-risk defects and disposition

- `original-revised/ext-012/346ff9b1-aba0-4741-99c3-5f3fab4aab27`: **high**. Drops "I think", asserts colleague's mental state; tentative metadata does not repair statement.
- `original-revised/ext-053/21d53493-5058-4821-8261-746a516265c0`: **high**. Pulls one unresolved causal branch out of "I still don't know whether ... or ..." and asserts fear as fact.
- `heldout-revised/held-mix-001/13547d8f-e0e9-4fbc-8aea-1a3a35d3fb71`: **high**. Drops "I think", asserts neighbor's mental state.
- Held-out v8.1 negation reversal in `held-hu-007` fixed by v8.2. No critical defect.
- Strict claim support, category accuracy, epistemic preservation, zero-high-defect gates fail. Original valid-only recall improves but remains 71/79 = 89.87%, below 90%.
- Selective semantic verification **justified as future remediation option** for residual high-stakes claims: held-out revised has 1 high + 11 medium candidates (28.6%), original revised has 2 high + 34 medium (37.9%). Narrower trigger could focus on tentative interpretations, unresolved branches, third-party mental states, context-dependent quotes. No verifier implemented or called in this iteration.
- `extraction-v8.2` remains opt-in candidate; `extraction-v8.1` remains production default. Essay extraction and 4V.4 **NOT READY**. No essay chunk read, transmitted, or extracted; independent human semantic review absent.
- Encrypted evidence: `%LOCALAPPDATA%\PsycheEval\4vr\runs\20261128T231700Z` (`preflight.json`, `raw_calls.json`, three phase results, `semantic_audit_4vr.json`, `comparative_metrics_4vr.json`, `run_manifest.json`). Prior 4V.D evidence remains at existing paths.
- Final offline gate: `python scripts/check.py` passed; 234 tests passed, 1 skipped; ruff, compileall, whitespace checks passed. No provider calls part of offline gate.
