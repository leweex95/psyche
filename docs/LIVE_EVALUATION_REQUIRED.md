# Semantic questions requiring live evaluation

Scripted providers exercise production extraction/verification or turn-processing
paths, provenance, lifecycle filters, and deterministic reporting. They cannot
establish live semantic quality. R3.1 compares no, selective, and full verification
on the frozen development and held-out extraction sets. R4.1 runs the same
multi-session dataset with longitudinal context on/off through `process_turn`;
the conversation provider follows configured `llm` selection, while embeddings
remain a frozen scripted fixture. Neither harness claims acceptance.

Run only after explicit live-provider authorization, from the repository root,
with a new empty isolated data directory for each run. These commands use the
configured provider and require cloud processing to be enabled:

```powershell
$env:PSYCHE_EVAL_LIVE = "1"
python evals/live_r3_harness.py --live-provider --data-dir C:\Users\csibi\AppData\Local\Temp\opencode\psyche-r3_1-live-run-01 --output evals/results/r3_1_live.json --human-review-output evals/results/r3_1_live_review.json
python evals/live_r4_harness.py --live-provider --data-dir C:\Users\csibi\AppData\Local\Temp\opencode\psyche-r4_1-live-run-01 --output evals/results/r4_1_live.json --human-review-output evals/results/r4_1_live_review.json
```

Use a different new `--data-dir` for every rerun; existing non-empty paths are
refused. Scripted mode is the default and is never reported as live. The
following questions require live results plus human review before R3.1 or R4.1
acceptance:

- Whether methodology auto-selection chooses an appropriate approach for the
  user's stated objective across English/Hungarian/mixed sessions.
- Whether model responses preserve provisional epistemic status and avoid
  unsupported psychological interpretations.
- Whether inactive/closed concerns are reopened only on explicit user intent,
  not merely because they are semantically similar.
- Whether longitudinal retrieval surfaces psychologically relevant prior items
  rather than scripted-vector matches.
- Whether embedding similarity remains useful after real model/version changes.
- Whether extraction quality (claim support, category accuracy, epistemic
  preservation) meets the 4V gates.
- Whether selective versus full verification changes false quarantine,
  unsupported-claim rate, valid-only recall, and pending-review burden acceptably.
- Whether longitudinal context improves recall without repeated questioning,
  unsupported inference, stale-information reliance, or incorrect lifecycle use.
- Whether crisis/safety routing has acceptable false-positive and
  false-negative rates on full live suites.
- Whether voice interaction meets physical latency, barge-in, and
  intelligibility acceptance.

No scripted test may be treated as evidence for these questions.
"
