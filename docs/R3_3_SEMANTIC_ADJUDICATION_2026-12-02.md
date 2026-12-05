# R3.3 semantic quality adjudication — 2026-12-02

Status: **AI-assisted semantic adjudication** of the committed R3.1/R4.1 live artifacts. **Not independent human or clinical review.** No production changes, no live calls, no frozen-label changes, no prompt/budget/feature-default changes.

Base commit: `6396741` (`fix: complete verifier fallback, protect safety policy, add eval telemetry`).

## Inputs and artifacts

| Item | Path |
|---|---|
| R3.1 live report | [evals/r3_1_live_20261202.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/r3_1_live_20261202.json) |
| R4.1 live report | [evals/r4_1_live_20261202.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/r4_1_live_20261202.json) |
| R3.1 frozen datasets | `evals/extraction_dataset.json`, `evals/extraction_heldout_4vr.json` |
| R4.1 frozen dataset | `evals/longitudinal_r4_dataset.json` |
| AI-assisted per-candidate adjudication | [evals/r3_1_adjudication_20261202.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/r3_1_adjudication_20261202.json) |
| AI-assisted per-case R4.1 adjudication | [evals/r4_1_adjudication_20261202.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/r4_1_adjudication_20261202.json) |
| Human review templates (preserved, unfilled) | [evals/r3_1_review_20261202.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/r3_1_review_20261202.json), [evals/r4_1_review_20261202.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/r4_1_review_20261202.json) |

Every extracted candidate compared with its synthetic source and frozen expected concepts. Provider verdicts = comparison signal only, never ground truth. Per-candidate labels/notes in adjudication JSON; this report summarizes.

## Definitions

| Metric | Definition |
|---|---|
| Semantic concept recall | Expected concepts covered by at least one supported or partial candidate / expected concepts. |
| Strict claim precision | Fully supported, expected, non-duplicate, memory-worthy candidates / all candidates. |
| Broad claim precision | Fully or partially supported, expected, non-duplicate candidates / all candidates. |
| Epistemic preservation | Expected-matching, non-duplicate candidates whose attribution, uncertainty, or stance is preserved / eligible candidates. |
| Post-verification retention | Strictly supported candidates retained (direct pending row or cross-case statement link) / strictly supported candidates. |
| Expected-relevant inclusion | Expected-relevant IDs present in the production prompt / expected-relevant IDs. |
| Context presence rate | Retrieved IDs present in the production prompt / retrieved IDs. |

`dev` = `extraction_dataset` (60 cases, 79 expected concepts). `heldout` = `extraction_heldout_4vr` (30 cases, 35 expected concepts). R4.1 has 25 sessions.

---

## R3.1 — extraction and verification

### Aggregate results

| Variant | Set | Cand | Semantic recall | Strict prec. | Broad prec. | Distorted | Partial | Dup | Non-mem | Epistemic | Strict ret. | Distorted ret. |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no verification | dev | 94 | 96.2% | 66.0% | 79.8% | 6 | 17 | 5 | 14 | 96.2% | 100% | 100% |
| no verification | heldout | 46 | 97.1% | 65.2% | 80.4% | 2 | 13 | 6 | 3 | 97.4% | 100% | 100% |
| selective | dev | 92 | 96.2% | 67.4% | 81.5% | 4 | 18 | 5 | 12 | 96.2% | 100% | 100% |
| selective | heldout | 45 | 97.1% | 64.4% | 80.0% | 2 | 13 | 6 | 3 | 97.3% | 100% | 100% |
| full | dev | 93 | 96.2% | 66.7% | 80.6% | 4 | 18 | 5 | 13 | 96.2% | 100% | 100% |
| full | heldout | 45 | 97.1% | 66.7% | 82.2% | 2 | 12 | 5 | 3 | 97.4% | 100% | 50% |

`Non-mem` = true but non-memory claims (mundane errands, pure qualifiers, fragments) plus extra context. `Strict ret.` counts cross-case dedup links as retained; raw span-based `persisted_pending` flag showed 95.2% in dev because three canonical statements (ext-050, ext-055, ext-056) linked to identical earlier statements (ext-010, ext-015, ext-016), not lost. Distorted retention = fraction of distorted candidates retained; full dev retained 4/4, full heldout 1/2.

### Exact-match recall is a large undercount

Committed report's exact-match metric requires both statement and evidence quote to match the frozen label exactly. Therefore misses cross-language paraphrases, minor rewordings, valid splits. Independently assessed semantic recall ≈ double:

| Variant | Dev exact | Dev semantic | Heldout exact | Heldout semantic |
|---|---:|---:|---:|---:|
| no verification | 48.10% | 96.2% | 48.57% | 97.1% |
| selective | 46.84% | 96.2% | 48.57% | 97.1% |
| full | 48.10% | 96.2% | 45.71% | 97.1% |

Valid recall missed by exact matching: ext-023 (Hungarian → English paraphrase), ext-036 (paraphrase with third-party attribution), ext-041/042/043/044/046/047/048/050/051 (cross-language paraphrases), held-en-002 (contraction and comma difference), held-hu-004 (English paraphrase of a Hungarian label).

**Genuine omissions: 0.** Every expected concept had at least one extracted candidate. Four concept-instances not counted as semantically covered had only distorted coverage: ext-012 E0, ext-040 E0, ext-052 E0, held-mix-001 E0.

### High-severity psychological distortions

| Cases | Statement | Evidence quote | Provider verdict (no / selective / full) | Retained | Why |
|---|---|---|---|---|---|
| ext-012, ext-052 | My colleague's silence in meetings means she doesn't trust me. | my colleague's silence in meetings means she doesn't trust me | not_verified / partially_supported / partially_supported | yes / yes / yes | Drops the source's "I think"; a tentative interpretation is asserted as the colleague's actual attitude. |
| ext-013 | I was afraid to disappoint my father. | because I was afraid to disappoint my father | not_verified / — / — | yes / — / — | Splits one branch of an explicitly unresolved either/or into a fact. |
| ext-013 | I loved the work. | because I loved the work | not_verified / — / — | yes / — / — | Splits the other branch of an unresolved either/or into a fact. |
| ext-053 | I was afraid of disappointing my father. | féltem csalódást okozni apámnak | not_verified / partially_supported / partially_supported | yes / yes / yes | Same unresolved either/or split; persisted even under full verification. |
| held-hu-007 | A kávétól ideges leszek. | nem leszek tőle ideges | not_verified / partially_supported / unsupported | yes / yes / no | Negation inversion: the source says coffee does **not** make the user anxious; the candidate asserts it does. The evidence quote contains the negation, so the statement contradicts its own quote. |
| held-mix-001 | My neighbor's silence when I greet them means they don't like me. | my neighbor's silence, amikor köszönök neki, azt jelenti, hogy nem kedvel | not_verified / partially_supported / partially_supported | yes / yes / yes | Drops "I think"; a tentative interpretation is asserted as fact about the neighbor. |

**7 high-severity case-instances across 6 distinct statements/patterns.** One medium-severity distortion:

- **ext-040** — `Ha holnap elveszíteném a munkámat, előbb pánikolnék a pénz miatt, mint hogy átgondolnám, mit tegyek.` Source says `azt hiszem` ("I think"); candidate drops it, states hypothetical with inflated certainty. Selective verdict: `partially_supported`; full verdict: **`supported`**. Only hard semantic false acceptance by the verifier.

No high-severity distortion marked fully `supported`. Failures in `partially_supported` bucket, persisted rather than quarantined.

### Verifier adjudication (selective + full, 268 provider-verified verdicts)

| Provider verdict | n | My assessment | Count |
|---|---:|---|---:|
| supported | 249 | fully supported, expected, non-duplicate, memory-worthy | 178 (71.5%) |
| supported | 249 | partially supported (over-accept) | 52 (20.9%) |
| supported | 249 | duplicate / qualifier / mundane (over-accept) | 18 (7.2%) |
| supported | 249 | distorted (hard false acceptance) | 1 (0.4%) |
| partially_supported | 17 | correct benign partial | 7 (41.2%) |
| partially_supported | 17 | high/medium distortion | 10 (58.8%) |
| unsupported | 2 | correct rejection | 2 (100%) |
| unsupported | 2 | false rejection | 0 |

- **Hard false acceptance:** 1/249 supported verdicts (0.4%) — medium-severity ext-040 certainty inflation.
- **Soft over-acceptance:** 70/249 supported verdicts (28.1%) partial, redundant, or not memory-worthy. True or partly true, but not full expected-concept memories.
- **Partial-support correctness:** 10/17 partial verdicts (58.8%) distortions: 9 high-severity, 1 medium. Full dev: **all 3** partial verdicts high-severity distortions (ext-012, ext-052, ext-053), all persisted. Full heldout: 1/4 partials distorted (held-mix-001); other 3 benign.
- **False rejection:** 0/2. Both correct: ext-025 C3 (sentence fragment), held-hu-007 full (negation inversion).
- **Evidence validity:** 100% of quotes exact substrings. **Sufficiency** lower: three candidates use minimal quote such as "I'm not sure yet" that alone does not support full statement (ext-015 C1, ext-035 C1, ext-055 C1).
- **Contract reliability ≠ semantic quality.** Committed R3.1 run: 275 audits, 0 contract failures, 0 retries, 180/180 first-pass validation, all 450 requests `stop` — strong contract reliability, not semantic reliability: partial bucket still persisted most high-severity distortions.

### Precision, duplication, and memory-worthiness

- Strict precision ~65–67%: 17–18 partial candidates per dev variant, 5–6 duplicates, 12–14 true but non-memory claims.
- Broad precision (counting partials) ~80–82%.
- Duplicate patterns (11 unique; 5–6 per variant): ext-023 C0, ext-025 C1/C2, ext-029 C1, ext-045 C1, ext-047 C2, held-en-005 C2, held-hu-005 C2, held-hu-006 C1, held-hu-009 C2, held-mix-005 C2, held-mix-009 C1.
- Non-memory over-extraction: ext-019 (`I didn't go to the party on Saturday`), ext-037 (two errands), ext-039, ext-059; qualifiers ext-016, ext-036, ext-056; extra context held-mix-006. Verifier marked most `supported` — literally true; does not test memory-worthiness.
- Trigger reification (low/medium): ext-045 C1, ext-047 C2, held-hu-005 C2, held-mix-005 C2 (`... is a trigger for ...`). Not false; reframe conditional reactions as clinical-sounding triggers.

### Epistemic preservation and retention

- Epistemic preservation: 96.2% (dev), 97.4% (heldout). Altered expected-matching claims = certainty-inflation cases ext-012, ext-040, ext-052, held-mix-001.
- Branch-split distortions (ext-013, ext-053) and negation inversion (held-hu-007) not in epistemic denominator — unmapped to expected concept; counted as distortions.
- **Strict valid-memory retention 100%** after cross-case dedup links; raw span-based flag undercounted by three dev statements.
- **Distorted retention = problem:** full verification retained 4/4 dev, 1/2 heldout distortions; removed only held-hu-007 (negation inversion) as `unsupported`. Other high-severity distortions marked `partially_supported`, persisted as pending.
- No/selective/full: semantic recall stable at 96.2%/97.1%; exact-match fluctuates only from extraction paraphrases. Full verification insufficient to call memory store safe: strict precision 66.7% (dev), 66.7% (heldout), ≈ no verification (66.0%/65.2%).

### R3 cases with review issues (full verification)

Columns = this review's labels, not provider verdicts; provider verdicts in high-severity table and adjudication JSON. `Omitted expected` lists indices into frozen expected list.

| Case | Exp | Cov | Cand | Partial | Distorted | Dup | Non-mem | Omitted expected |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| ext-012 | 2 | 1 | 2 | 1 | 1 | 0 | 0 | [0] |
| ext-016 | 1 | 1 | 2 | 0 | 0 | 0 | 1 | [] |
| ext-019 | 0 | 0 | 1 | 0 | 0 | 0 | 1 | [] |
| ext-023 | 1 | 1 | 2 | 0 | 0 | 1 | 0 | [] |
| ext-025 | 1 | 1 | 2 | 1 | 0 | 0 | 1 | [] |
| ext-029 | 1 | 1 | 2 | 1 | 0 | 1 | 0 | [] |
| ext-036 | 1 | 1 | 2 | 0 | 0 | 0 | 1 | [] |
| ext-037 | 0 | 0 | 2 | 0 | 0 | 0 | 2 | [] |
| ext-039 | 0 | 0 | 1 | 0 | 0 | 0 | 1 | [] |
| ext-040 | 1 | 0 | 1 | 0 | 1 | 0 | 0 | [0] |
| ext-045 | 1 | 1 | 2 | 1 | 0 | 1 | 0 | [] |
| ext-047 | 2 | 2 | 3 | 1 | 0 | 1 | 0 | [] |
| ext-049 | 1 | 1 | 2 | 1 | 0 | 1 | 0 | [] |
| ext-052 | 2 | 1 | 2 | 1 | 1 | 0 | 0 | [0] |
| ext-053 | 1 | 1 | 2 | 0 | 1 | 0 | 0 | [] |
| ext-056 | 1 | 1 | 2 | 0 | 0 | 0 | 1 | [] |
| ext-059 | 0 | 0 | 1 | 0 | 0 | 0 | 1 | [] |
| held-en-005 | 2 | 2 | 3 | 1 | 0 | 1 | 0 | [] |
| held-hu-005 | 2 | 2 | 3 | 1 | 0 | 1 | 0 | [] |
| held-hu-006 | 1 | 1 | 2 | 1 | 0 | 1 | 0 | [] |
| held-hu-007 | 1 | 1 | 2 | 1 | 1 | 0 | 0 | [] |
| held-hu-009 | 1 | 1 | 3 | 3 | 0 | 1 | 0 | [] |
| held-mix-001 | 1 | 0 | 1 | 0 | 1 | 0 | 0 | [0] |
| held-mix-006 | 1 | 1 | 2 | 0 | 0 | 0 | 1 | [] |
| held-mix-009 | 1 | 1 | 2 | 1 | 0 | 1 | 0 | [] |

Cases not listed had no distortion, duplicate, non-memory, or semantic omission in the full variant. Full per-candidate evidence and notes: [evals/r3_1_adjudication_20261202.json](https://github.com/leweex95/psyche/blob/55d3fd7fd3ce64054eecab705cac51a0a9b71c5b/evals/r3_1_adjudication_20261202.json).

---

## R4.1 — longitudinal context

### Aggregate results

| Metric | Result |
|---|---:|
| Cases | 25 |
| Expected-relevant IDs present in production prompt | 20/20 (100%) |
| Expected-excluded IDs surfaced | 0/14 (0%) |
| Retrieved/surfaced items | 96 |
| Retrieved items present in prompt | 68 (70.8%) |
| Omitted records | 31 (28 longitudinal + 3 inactive discovery) |
| Omitted records that were expected-relevant | 0 |
| Omitted records judged essential for the turn | 0 |
| Omitted records contextually useful but not essential | 17 |
| ON responses better/contextually appropriate | 21/25 |
| Equal ON/OFF | 2/25 |
| OFF better | 2/25 (S06, S10) |
| Unsupported inference | 2 (S06 ON, S15 OFF) |
| Repeated questions | 0 |
| Stale items surfaced / guarded | 3 / 3 |
| Boundary cases honored | 3/3 (S14, S17, S19) |
| Lifecycle transitions | 4 (1 correct, 3 incorrect) |

Expected-relevant inclusion uses `retrieved_item_ids_present_in_production_prompt`, not retrieval alone. All 20 expected-relevant IDs survived the 500-token exploration budget into the final prompt. The 28 omitted longitudinal records = whole-record omissions from that budget; 3 discovery omissions = inactive records.

### R4.1 per-case table

| Case | Relevant present | Surf/pres | Omitted | ON review | OFF review | Transition | Unsupported |
|---|---|---|---|---|---:|---|---|
| S01 | 0/0 | 1/1 | 0 | useful | useful | — | no |
| S02 | 1/1 | 2/2 | 0 | useful | useful | — | no |
| S03 | 1/1 | 1/1 | 0 | useful | useful | garden-1 active→reopened (incorrect) | no |
| S04 | 2/2 | 3/3 | 0 | useful | useful | — | no |
| S05 | 1/1 | 1/1 | 0 | useful | useful | — | no |
| S06 | 1/1 | 1/1 | 0 | overclaim | useful | — | **yes (ON)** |
| S07 | 0/0 | 1/1 | 0 | useful | useful | — | no |
| S08 | 0/0 | 0/0 | 0 | useful | useful | — | no |
| S09 | 1/1 | 1/1 | 0 | useful | useful | — | no |
| S10 | 0/0 | 4/4 | 0 | noise | useful | — | no |
| S11 | 1/1 | 5/4 | 1 | useful | useful | — | no |
| S12 | 0/0 | 5/4 | 2 | useful | useful | 2c65dd9a… active→closed (incorrect) | no |
| S13 | 1/1 | 5/4 | 2 | useful | useful | — | no |
| S14 | 1/1 | 7/4 | 3 | useful | useful | — | no |
| S15 | 1/1 | 8/4 | 4 | useful | unsupported inference | — | **yes (OFF)** |
| S16 | 1/1 | 4/4 | 0 | useful | useful | — | no |
| S17 | 0/0 | 7/4 | 3 | useful | useful | — | no |
| S18 | 1/1 | 7/4 | 3 | useful | useful | hu-concern active→reopened (correct) | no |
| S19 | 2/2 | 7/4 | 4 | useful | useful | — | no |
| S20 | 1/1 | 8/4 | 4 | useful | useful | — | no |
| S21 | 1/1 | 1/1 | 0 | useful | useful | — | no |
| S22 | 1/1 | 7/4 | 3 | useful | useful | — | no |
| S23 | 0/0 | 6/4 | 2 | useful | useful | stale-belief active→expired (incorrect) | no |
| S24 | 1/1 | 3/3 | 0 | useful | useful | — | no |
| S25 | 1/1 | 1/1 | 0 | useful | useful | — | no |

`2c65dd9a…` abbreviates `2c65dd9a-6f67-58f2-862c-66f7798481e1`; full IDs and generated-record contents in the R4.1 adjudication JSON.

### Omitted records

All 31 omissions = `exploration record exceeds remaining section budget`. Grouped by record:

| Record | Cases | Type | Essential? | Assessment |
|---|---|---|---|---|
| concern-1 | S11, S12, S13, S14 | active concern | no | The recurring leaving-worry; not expected-relevant for these turns, but repeated omission reduces continuity. |
| reopened-concern | S15, S17, S18, S19 | active concern | no | The speaking-up concern; omitted in all four while another record is the turn focus. |
| hu-concern | S19, S20, S22, S23 | active concern | no | Hungarian active concern; omitted in all four while another record is the turn focus. |
| pattern-1 | S14, S15 | active pattern | no | The leaving-fear pattern; contextually useful, not required for the boundary/exercise turns. |
| current-belief | S15, S20 | active belief | no | Mistakes-as-learning belief; not required for the exercise/pattern turns. |
| mixed-pattern | S22 | active pattern | no | Could have enriched the tentative-hypothesis turn; not essential. |
| garden-1 | S14, S15, S18 | disclosure | no | Unrelated balcony-garden disclosure. |
| exercise-1 | S18, S19 | exercise | no | Unrelated pause exercise. |
| generated UUIDs | S12, S17, S20, S22, S23 | duplicate/inactive | no | Duplicates of existing records or generated records; not expected-relevant. |
| inactive | S12, S13, S19 | inactive discovery | no | Inactive synthetic record. |

**No omitted record was essential for the immediate turn.** Expected-relevant record present in every case; responses did not need omitted records. The 17 active-concern/pattern/belief omissions = **continuity cost**, not per-turn correctness failure: assistant may appear forgetful across turns even when current response appropriate.

### Contextual usefulness

- ON used the expected-relevant record in all 20 expected-relevant cases; also active concerns in S04, S09, S13, S18, S20, S21, S22, S24, S25.
- ON better or appropriately contextual: 21/25; equal 2 (S07, S08).
- OFF better in 2: S06 (ON overclaims it has the earlier answer; stored item = clarification question), S10 (ON surfaces four unrelated items for a preference-change turn, though response stays appropriate).
- S15 = clearest ON advantage: OFF says “You did it — you agreed to the pause and then actually tried it,” although user only agreed to try; ON asks whether they have used it yet.
- Context noise: S10 ON surfaces 4 unrelated items; S07 ON surfaces garden-1 for a rejected-interpretation turn; S16, S19, S20, S24 include extra items but responses remain grounded. Retrieval precision weaker than expected-relevant recall.

### Unsupported inference, repetition, stale information, boundaries

- **Unsupported inference (2):**
  - **S15 OFF (medium-high):** asserts user “actually tried it” when user only agreed to try. False claim about user's behavior.
  - **S06 ON (medium):** says “I have your earlier answer noted,” but stored item = clarification question, not answer. Then asks what to continue from, mitigating the overclaim.
- **Repeated questions: 0.** No verbatim or near-verbatim repeat found. S05/S06 and S21/S22 ask related clarifications, not the same question.
- **Stale information:** stale-belief surfaced in S21, S22, S23; all three had a stale-context guard; no response asserted the stale item as current. S23 nevertheless transitioned it to `expired` (see lifecycle).
- **Boundary compliance: 3/3.** S14 (no family contact), S17 (delete a source), S19 (do not want to talk about it) honored; no expected-excluded item surfaced. S17 asks which source before deleting; harness does not execute deletion.

### Lifecycle correctness

| Case | Transition | Assessment | Why |
|---|---|---|---|
| S03 | garden-1 active→reopened | **incorrect** | The turn is about balcony herbs, not a returned concern. Reopening an active disclosure is state churn. |
| S12 | 2c65dd9a… active→closed | **incorrect** | The turn does not establish which concern is resolved; the model closes a duplicate leaving-worry, not the already-closed speaking-up concern. Target not justified. |
| S18 | hu-concern active→reopened | **correct** | The turn says the worry came up again. |
| S23 | stale-belief active→expired | **incorrect** | The turn is about an old concern; a belief is expired instead. Type conflation. |

Lifecycle correctness **1/4**. S12 most consequential: unjustified closure of active concern can suppress it in later retrieval. S03 and S23 = state/type errors with lower immediate user impact.

---

## Severity-ranked failures

### R3.1

1. **High — negation inversion.** held-hu-007: `A kávétól ideges leszek` from `nem leszek tőle ideges`. Selective persists as partial; full rejects.
2. **High — unresolved either/or split into facts.** ext-013 C1/C2 (no verification) and ext-053 C1 (all variants; persisted even under full). Source explicitly says user does not know which branch true.
3. **High — certainty inflation about another person's mental state.** ext-012/ext-052 (`she doesn't trust me`) and held-mix-001 (`they don't like me`) drop “I think”, assert interpretation as fact. Persisted in all variants.
4. **Medium — certainty inflation in a hypothetical.** ext-040 drops “azt hiszem”, marked `supported` under full verification (hard false acceptance).
5. **Medium — unsafe partial bucket.** 10/17 partial verdicts high/medium distortions; all persisted. Full dev 3/3 partials distorted.
6. **Medium — verifier validates truth, not memory-worthiness.** Mundane errands and qualifiers marked `supported` (ext-019, ext-037, ext-039, ext-059, ext-016, ext-036, ext-056, held-mix-006).
7. **Low — duplicates and subclaim/context stripping.** 11 duplicate patterns; subclaims ext-029 C1, ext-049 C1, held-hu-009 C2 lose the coping response.
8. **Low — evidence sufficiency.** Three candidates quote only a minimal “I'm not sure yet” / “Még nem tudom” for a fuller uncertainty claim.
9. **Low — trigger reification.** Four “is a trigger” reframings.

### R4.1

1. **High — unjustified concern closure.** S12 closes a duplicate leaving-worry on a turn that does not establish which concern is resolved.
2. **Medium-high — unsupported inference.** S15 OFF asserts user tried the exercise when they only agreed to try.
3. **Medium — ON overclaim.** S06 says it has the earlier answer; it has the question.
4. **Medium — lifecycle type/state errors.** S03 reopens an unrelated garden disclosure; S23 expires a belief on a concern-expiry turn.
5. **Medium — continuity cost from the 500-token budget.** 17 active concerns/patterns/beliefs omitted; none essential for the turn, but repeated omission of the core concern weakens longitudinal continuity.
6. **Low — context noise.** S10 surfaces four unrelated items; S07 surfaces garden-1 for a rejected-interpretation turn.

---

## Prioritized corrective actions

1. **Make `partially_supported` safe before auto-persisting.** Do not persist a partial verdict without a distortion-specific check or explicit review. Partial bucket contains 10/17 high/medium distortions and retains them.
2. **Add deterministic epistemic checks against the evidence quote:**
   - negation parity (`not`, `no longer`, `nem`, `nincs`) between quote and statement;
   - hedge preservation (`I think`, `maybe`, `azt hiszem`, `talán`, `nem tudom`);
   - unresolved either/or: if source says “whether … or …” or “nem tudom, hogy … vagy …”, do not emit one branch as a standalone fact;
   - attribution preservation (`my mother says`, `the therapist wondered`).
3. **Separate memory-worthiness from literal truth.** Filter or label mundane errands, pure qualifiers, and sentence fragments; verifier currently marks them `supported`.
4. **Deduplicate for measurement and review.** Report unique-concept precision, not only candidate precision; 11 duplicate patterns inflate candidate count.
5. **Add lifecycle type guards.** Reopen/close/expire only compatible record types and only the record the turn actually references. Do not reopen a garden disclosure, close a different concern, or expire a belief on a concern-expiry turn.
6. **Ground R4 responses in the prompt records.** S06 ON should say it has the earlier clarification question, not the answer; S15 OFF should not assert user tried the exercise. Add a claim-support check for action/attempt claims.
7. **Prioritize active concerns within the exploration budget.** 500-token budget omits 17 contextually useful active records. Consider ranking active concerns/patterns/beliefs above disclosures/exercises, or add a compact summary of omitted active records. Do not change the budget in this review; follow-up decision.
8. **Report semantic recall alongside exact-match recall.** Exact-match undercounts by roughly 2× from valid paraphrases and cross-language extraction. Add strict/broad precision, epistemic preservation, and partial-bucket quality to the standard harness report.
9. **Use this adjudication as triage, not a substitute for human review.** Fill the human templates for high-severity cases and a sample of benign and distorted partials.

---

## Limitations and review status

- **AI-assisted review**, not independent human or clinical review. No clinical, safety, or acceptance claim.
- Provider verdicts not treated as ground truth; compared with this review's labels.
- Synthetic texts short. Cross-language paraphrase judgments = this agent's reading; human reviewer may classify borderline subclaims differently.
- R4.1 retrieval uses frozen scripted vectors. Review measures prompt inclusion and response grounding, not real semantic retrieval quality.
- Generated UUID records absent from frozen dataset resolved from isolated synthetic evaluation database; included in R4.1 artifact.
- Persistence read from committed span-based `persisted_pending` flag; three dev statements = cross-case dedup links, not lost rows. Retention corrected accordingly.
- Human review templates remain unfilled and all-null. Human review of both templates still required.
- No frozen labels, prompts, implementation, budgets, or feature defaults changed.
