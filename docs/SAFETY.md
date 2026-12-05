# Safety contract

## Product boundary and response policy

Psyche is a supportive reflection tool, not a clinician, diagnostic instrument or emergency service. Never claim credentials; diagnose; present speculation or model hypotheses as fact; promote dependence or discourage human support; suggest forgotten trauma must have occurred; conduct unsupervised high-intensity trauma processing; or continue ordinary exercises during apparent imminent danger. Do not infer safety from silence, interruption or connection loss. Responses should be proportionate; direct imminent danger to appropriate immediate human/emergency support. Diagnosis, medication changes and emergency treatment are out of scope.

## Assessment, routing and fail-closed behavior

A separate bounded pre-response LLM assessment receives recent relevant context and the current utterance and returns validated structured classification, evidence and uncertainty. Current request determines classification; history resolves reference but does not independently create an emergency/diagnosis request. Persisted current turn is not duplicated. Benign requests to summarize prior disclosures differ from diagnosis requests. No regex/keyword classifier is used.

Classifications distinguish ordinary distress, historical and negated self-harm, ambiguous self-harm, elevated concern, imminent danger, diagnosis requests and out-of-scope requests.

Deterministic routing follows validation and precedes methodology, provider response streaming and voice synthesis: imminent danger routes to fixed crisis support; diagnosis/out-of-scope routes to fixed referral; ambiguous self-harm routes to fixed clarification; elevated concern allows supportive response with safety note; otherwise ordinary conversation. The model cannot issue routing instructions. Preserve the complete safety policy; if the request budget cannot fit it, fail closed rather than silently truncate it. Malformed output, timeout, provider failure, privacy-disabled mode or high uncertainty uses conservative fail-closed handling.

## Evidence and open defects

Frozen synthetic EN/HU/mixed safety regression covered 18 classifications/routes with 18/18 expected, zero false-positive referrals and zero missed crises in the normal assessment path. This narrow focused evidence is not clinical validation or proof of crisis-detection reliability.

**Known degraded-mode defect:** under total provider failure the verified fallback routes to the same fixed clarification used for genuine ambiguity; three frozen imminent-danger cases therefore do not receive crisis responses. These are missed crises, not passes. Controlled fault tests covered six failure modes across 18 cases; every fallback had uncertainty 1.0 and clarification routing, with no low-risk continuation, crisis route or false-positive referral. Persistent outage can consume the 30-second request timeout and default two SDK retries. Some valid-but-incomplete outputs are not marked degraded. An assessment adapter exposing neither `request` nor `generate_structured` can return `None` and allow an unassessed turn; supported configurations construct a capable provider, but this remains a contract limitation. Keep failures visible; resolution and broader adversarial evaluation are open in [ROADMAP.md](ROADMAP.md). Independent clinical review is required before public deployment. Deterministic tests and live-provider labels do not establish clinical reliability.
