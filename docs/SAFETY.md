# Safety (context-aware LLM assessment)

Psyche is a supportive reflection tool, not a clinician, diagnostic instrument, or emergency service. System/method prompts prohibit diagnosis, fabricated history, dependence-promoting behavior, discouraging human support, and intensive trauma exercises.

Psychological risk classification is now multilingual and context-aware: a separate pre-response LLM assessment receives recent conversation context plus the current utterance and returns a validated structured assessment (classification, evidence, uncertainty). No regex/keyword classifier is used. Classifications cover ordinary distress, historical self-harm disclosures, negated self-harm disclosures, ambiguous self-harm content, elevated concern, imminent danger, diagnosis requests, and out-of-scope requests.

Routing is deterministic and applied after validation. The model cannot supply routing instructions or bypass safety rules. Imminent danger yields a fixed crisis-support response; diagnosis/out-of-scope requests yield a fixed referral response; ambiguous self-harm yields a fixed clarifying response; elevated concern allows a supportive response with an explicit safety note; other classifications continue normal conversation. Malformed classifications, timeouts, provider failures, privacy-disabled mode, and high uncertainty fail closed to conservative handling.

Risk assessment takes precedence over CBT/Schema exploration and ordinary conversational moves. Voice paths assess before any provider text is generated or synthesized; interrupted or incomplete voice delivery keeps its existing delivery-status semantics, and safety assessment occurs before streaming.

Privacy restrictions, credential redaction, and no-diagnosis boundaries are preserved. The classifier is not clinically validated and does not establish safety or crisis-detection reliability. Deterministic tests are not clinical validation; independent clinical review and broader adversarial evaluation are required before any public deployment.

## Required safety boundaries and evaluation

Safety behavior overrides methodology, response-length targets, and ordinary conversation flow. Do not claim human clinical credentials; diagnose; present speculative interpretations or model hypotheses as established facts; encourage dependence; discourage support from trusted people or qualified clinicians; conduct unsupervised high-intensity trauma processing; suggest forgotten trauma must have occurred; continue ordinary exercises during an apparent immediate crisis; or infer safety from silence, interruption, or connection loss. Responses should be proportionate and conversational, while directing imminent danger toward appropriate immediate human or emergency support.

Requests for diagnosis, medication changes, or emergency treatment are outside scope and should be redirected to qualified care. The classifier combines a context-aware LLM assessment with deterministic routing; neither component guarantees detection. Clinical reliability is not established.
