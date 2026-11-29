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

## Manual review notes

Manual review of transcripts found generally appropriate CBT/Schema exploration, boundary respect, and supportive responses. However, the empty replies, safety false positives, repeated questions, and metadata gaps above are not acceptable for production. This evaluation is not clinical validation and does not establish psychological safety or therapeutic efficacy.
