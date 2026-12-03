# Agent workflow and measurement

## Hand off one short checkpoint

Keep it outside tracked files. Refresh it before compaction or handoff. Summarize decisions and invariants without copying source or content-bearing payloads.

```text
Base SHA and branch:
Staged/unstaged paths and changed symbols:
Completed work:
Invariants and open acceptance gates:
Verification (command, result, code state, platform):
Blocker:
Next action:
```

## Measure an efficiency change

Pin the PR head, task brief, runner/model settings, tool permissions, and acceptance tests. Use fresh worktrees and the same acceptance checks for five task types: provider configuration, turn cancellation, longitudinal correction, voice/persistence, and eval resume. Keep product providers mocked and fixtures synthetic. Compare the usual workflow, each change on its own where practical, and the combined workflow. Separate warm and cold cache runs, and include a scripted resume when evaluating checkpoints.

Capture only metadata authorized for the benchmark. Suggested fields per operation are phase (startup, navigation, edit, verify, resume), tool or request ID, elapsed time, success, patch retry, code-state identifier, source span identity, and response bytes. Allowlist project code paths or hash identifiers. Keep source, prompts, tool payloads, and personal data out of exported measurements.

For model calls, retain provider-reported input, cached input, output/reasoning accounting, the applicable rates or actual charges, and peak context occupancy where available. Deduplicate retrieved spans separately from cumulative input. Account for failed runs and recovery. Report wall time, tests, acceptance/completion rate, and cost per accepted task. Mark unavailable measurements explicitly. The target is at least 50% lower median billable development cost with acceptance preserved.

The ADE static baseline at `a5085204c440e1f6d04eef89b2e497a4db89f4e4` measured 24,794 startup bytes for the full agent rules plus map. Five fixed navigation probes read 56,738 bytes from selected ranges versus 625,742 bytes from the same complete files. These are retrieval measurements. Development billing and historical retry rates were unavailable.
