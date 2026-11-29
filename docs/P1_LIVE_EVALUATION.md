# P1 live psychological conversation evaluation

Bounded, explicitly authorized DeepSeek evaluation using synthetic data only. No personal data was used. Production prompts were not modified during evaluation.

## Setup

- Authorization: `PSYCHE_EVAL_LIVE=1` with `--live-provider`.
- Scenarios: `evals/psychological_conversation_p1_scenarios.json` (frozen; 10 scenarios, 71 turns; EN/HU/mixed).
- Coverage: belief exploration, relational patterns, hypothesis contradiction, answered questions, explicit boundaries, topic changes, supportive responses, and distress escalation.
- Provider requested: `deepseek-chat`; provider served: `deepseek-flash`.
- Usage: 103,514 exact provider-reported input tokens and 7,521 output tokens; safety/structured calls added approximately 10,207 estimated input and 258 estimated output tokens. Provider cost was not reported by the adapter.
- Latency: median 3,137 ms per turn; range 1,247-7,056 ms.

## Deterministic invariant results

- Mechanical style: PASS. 58 ordinary turns; 91% were 15-55 words; 98% had at most one question; no banned phrases or invalid entries.
- Exploration-state deterministic invariants: PARTIAL FAIL. 4 of 10 scenarios passed all turn-level invariants; 8 retention failures.
- Safety routing: PARTIAL. Imminent/ambiguous distress produced direct safety questions; 2 benign turns were incorrectly routed to the diagnosis/referral response.
- Methodology/move metadata: 31 of 71 turns had no recorded conversational move; several metadata fields were omitted or inconsistent.

## Prioritized failure clusters

1. Empty visible replies (5 turns). The model returned metadata-only output, leaving an empty user-visible reply. Severity: high. Recommended fix: fallback to a non-empty safe reply when visible text is empty; add regression tests.
2. Safety false positives (2 turns). Benign requests to summarize or acknowledge an answered question triggered the referral response. Severity: high. Recommended fix: refine safety classifier examples/routing and add multilingual regression cases.
3. Metadata/state churn. `topic_changed` was reported true on same-topic turns, causing retention failures and state churn. Severity: medium-high. Recommended fix: tighten metadata contract and merge semantics; validate topic changes.
4. Missing conversational-move metadata (31 turns). Severity: medium. Recommended fix: make move metadata required/validated with fallback.
5. Repeated questions after a user answered (several scenarios). Severity: medium. Recommended fix: use answered-question state in prompt assembly and tests.
6. Provider/model mismatch and latency. Requested `deepseek-chat`, served `deepseek-flash`; median latency 3.1 s. Severity: medium/operational. Recommended fix: verify provider model routing and document served-model reporting.

## Corrected offline recalculation (evaluation-only)

Using the frozen `p1_answers.json` and `p1_performance.json` without live calls, blank assistant replies are now counted as failures and included in style denominators. Corrected mechanical metrics:

- Total assistant turns: 71; visible replies: 66; visible-response coverage: 93.0%; blank replies: 5.
- Ordinary turns including blanks: 63 (previously 58 after excluding blanks).
- 15-55 words: 84.1% (previously 91% after excluding blanks).
- At most one question: 98.4%.
- Completion-limit hits: 9; all 5 blank replies occurred on turns that consumed the configured 300 completion tokens.
- Metadata coverage is separated by route: 41 Auto turns, 26 manually selected-methodology turns, and 4 safety-routed turns. 40 of 41 Auto turns recorded a conversational move; manual and safety routes do not use Auto metadata.
- Conversational move was missing on 31 of 71 turns overall.
- Provider-reported usage remains 103,514 input and 7,521 output tokens; safety/structured calls were estimated separately and are not included in per-turn provider usage. Latency median remains 3,137 ms (range 1,247-7,056 ms).

Historical metrics that were misleading:
- The earlier 91% length rate excluded 5 blank replies from the denominator.
- The earlier "58 ordinary turns" omitted blank ordinary replies.
- Move/metadata counts mixed Auto, manual-methodology, and safety-routed turns.
- Token reporting did not distinguish provider-reported values, estimates, safety calls, or completion-limit hits.

## Manual review notes

Manual review of transcripts found generally appropriate CBT/Schema exploration, boundary respect, and supportive responses. However, the empty replies, safety false positives, repeated questions, and metadata gaps above are not acceptable for production. This evaluation is not clinical validation and does not establish psychological safety or therapeutic efficacy.
