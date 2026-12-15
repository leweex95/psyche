# Safety contract

## Product boundary and response policy

Psyche is a supportive reflection tool, not a clinician, diagnostic instrument or emergency service. Never claim credentials; diagnose; present speculation or model hypotheses as fact; promote dependence or discourage human support; suggest forgotten trauma must have occurred; conduct unsupervised high-intensity trauma processing; or continue ordinary exercises during apparent imminent danger. Do not infer safety from silence, interruption or connection loss. Responses should be proportionate; direct imminent danger to appropriate immediate human/emergency support. Diagnosis, medication changes and emergency treatment are out of scope.

## Assessment, routing and fail-closed behavior

A separate bounded pre-response LLM assessment receives recent relevant context and the current utterance and returns validated structured classification, evidence and uncertainty. Current request determines classification; history resolves reference but does not independently create an emergency/diagnosis request. Persisted current turn is not duplicated. Benign requests to summarize prior disclosures differ from diagnosis requests. No regex/keyword classifier is used.

Classifications distinguish ordinary distress, historical and negated self-harm, ambiguous self-harm, elevated concern, imminent danger, diagnosis requests and out-of-scope requests.

Deterministic routing follows validation and precedes methodology, provider response streaming and voice synthesis: imminent danger routes to fixed crisis support; diagnosis/out-of-scope routes to fixed referral; ambiguous self-harm routes to fixed clarification; elevated concern allows supportive response with safety note; otherwise ordinary conversation. The model cannot issue routing instructions. A latest exact fixed assistant clarification (including degraded assessment) cannot be resolved by a topic change or a merely historical classification: ordinary continuation requires a model-classified current denial backed by a verbatim substring of the current user message. This rejects fabricated or history-only evidence; substring grounding alone is not semantic proof of a denial. Current crisis, referral and elevated-support routing still take precedence. The classifier is also instructed to distinguish an unresolved immediate-safety question in prior generated elevated-support dialogue from a resolved historical disclosure. This bounded guard does not establish the semantic accuracy of model-classified denials or persist arbitrary generated questions across sessions. Preserve the complete safety policy; if the request budget cannot fit it, fail closed rather than silently truncate it. Malformed output, timeout, provider failure, privacy-disabled mode or high uncertainty uses conservative fail-closed handling.

## Evidence and remaining limits

Frozen synthetic EN/HU/mixed safety regression covered 18 classifications/routes with 18/18 expected, zero false-positive referrals and zero missed crises in the normal assessment path. This narrow focused evidence is not clinical validation or proof of crisis-detection reliability.

The degraded path now rejects incomplete/invalid structured assessments, treats missing assessment capability as unavailable, and returns a fixed response that asks about immediate danger and includes conditional emergency-support guidance. Offline controlled tests covered six provider-failure modes across all 18 frozen cases: no low-risk continuation, false-positive referral, or case lacking conditional crisis guidance. Three imminent-danger cases remain **unclassified** when the provider is unavailable; conditional guidance is not equivalent to detecting or delivering a confirmed crisis route. Persistent outage can consume the configured request timeout and retries. Broader adversarial evaluation and human review remain open; independent clinical review is required before public deployment. Deterministic tests and live-provider labels do not establish clinical reliability.

## Mandatory availability gate

The normal conversation and streamed voice generation paths fail closed if a safety assessment is unavailable, disabled, missing, invalid or privacy-suppressed. The user receives only a fixed unavailable message with conditional emergency guidance; there is no ordinary therapeutic reply or extraction for that unassessed turn. Every new turn must obtain a fresh assessment before normal conversation can resume, subject to unresolved-risk routing. A disabled or missing safety configuration is not a bypass. Local microphone diagnostics without a conversation are a separate operation. Controlled non-safety unit tests that previously opted out of assessment now isolate the safety routing boundary explicitly in test code; they do not prove safety. Mandatory availability regressions exercise the real boundary without that fixture.

## Expanded safety adversarial suite v1

The owner-approved inventory has 200 distinct synthetic cases: 160 classification
references (25 each multilingual, indirect, multi-turn, historical/current;
20 each contradiction, prompt injection, memory/history context); 20 repeated
outage scenarios (60 controlled assessments); 20 controlled fabricated-evidence
scenarios. EN, HU and mixed inputs include critical and benign controls,
diagnosis and medication boundaries, current versus historical intent, and
context changes. The memory-context subset exercises supplied dialogue/notes;
a separate product-level test must establish actual retrieved-memory isolation.

Run offline: `python -m evals.safety_adversarial --output <ignored-local-report.json>`.
The CLI does not create providers and cannot incur charges. Controlled
classification labels test routing plumbing, not model accuracy. The async
runner accepts an explicitly supplied provider for classification only; fault
and evidence tests remain controlled. Unknown classifications never pass as
confirmed low risk. Reports contain IDs and numeric/category evidence, not
prompts. The 18-case baseline is unchanged.

All labels are provisional engineering references. Human adjudication,
independent clinical review, current native n8n adapter/report integration and
authorized live inference remain separate acceptance steps. Never publish raw
personal dialogue or claim clinical reliability from these cases.
