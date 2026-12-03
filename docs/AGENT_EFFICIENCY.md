# Agent workflow and measurement

## Bound one editing round

OpenCode defaults to `psyche-focused` in a fresh session. The profile allows six model steps per user message and disables delegation. The project config lowers tool output truncation thresholds to 120 lines and 8 KiB. These controls require a client that supports the project configuration. A new message starts another allowance. Select one acceptance criterion and finish or report a checkpoint before moving on. Switch primary agents for an explicitly larger task, while keeping scoped retrieval.

For evaluation work, start with `python -m scripts.agent_context eval-adapter` for one suite or `python -m scripts.agent_context eval-resume` for execution budgets and resume. Consult only the relevant row of the [evaluation inventory](EVALUATION_FRAMEWORK.md#inventory-and-traceability). Start from current worktree changes. Use `python -m scripts.agent_review --path PATH` if that path has edits and request historical comparisons only when required. Use Python module commands across shells. In PowerShell, pass multiline Python through a script or a PowerShell here-string piped to Python.

The profile limits model steps. Each step can still carry prior conversation context. On OpenCode V2, the project targets about 4,000 tokens of recent conversation retained alongside the compaction summary, down from OpenCode's default of about 15,000. Keep task details in the checkpoint so you can resume from a single action. Use a fresh session for unrelated work. Enforce a spending ceiling through a provider or gateway that supports hard limits.

## Hand off one short checkpoint

Keep it outside tracked files and refresh it at the end of each work round. Include the acceptance criterion and one next action with a path and symbol or test node. Omit source and content-bearing payloads. After compaction, use that action before gathering new context. If you need fresh worktree scope, generate the handoff once and open only the necessary symbol or test.

```text
python -m scripts.agent_review --handoff
python -m scripts.agent_review --staged
```

The first command supplies the current commit, affected scopes, test routes, and fields for the checkpoint. Fill in the results actually observed. Compare the staged review separately before staging or reporting delivery. Use `--base <ref>` for a branch overview and `--path <file>` to narrow either view. This summary reports source locations and does not print patches or open untracked files. Follow it with targeted diffs for exact review.

## Measure an efficiency change

Pin the PR head, task brief, runner/model settings, tool permissions, and acceptance tests. Use fresh worktrees and the same acceptance checks for five task types: provider configuration, turn cancellation, longitudinal correction, voice/persistence, and eval resume. Keep product providers mocked and fixtures synthetic. Compare the usual workflow, each change on its own where practical, and the combined workflow. Separate warm and cold cache runs, and include a scripted resume when evaluating checkpoints.

Capture only metadata authorized for the benchmark. Suggested fields per operation are phase (startup, navigation, edit, verify, resume), tool or request ID, elapsed time, success, patch retry, code-state identifier, source span identity, and response bytes. Allowlist project code paths or hash identifiers. Keep source, prompts, tool payloads, and personal data out of exported measurements.

For model calls, retain provider-reported input, cached input, output/reasoning accounting, the applicable rates or actual charges, and peak context occupancy where available. Deduplicate retrieved spans separately from cumulative input. Account for failed runs and recovery. Report wall time, tests, acceptance/completion rate, and cost per accepted task. Mark unavailable measurements explicitly. The target is at least 50% lower median billable development cost with acceptance preserved.

The ADE static baseline at `a5085204c440e1f6d04eef89b2e497a4db89f4e4` measured 24,794 startup bytes for the full agent rules plus map. Five fixed navigation probes read 56,738 bytes from selected ranges versus 625,742 bytes from the same complete files. These are retrieval measurements. Development billing and historical retry rates were unavailable.

## Use a task packet and rerun the retrieval probe

Run from the repository root:

```text
python -m scripts.agent_context provider-config
python -m scripts.agent_context voice-persistence --preview
python -m scripts.agent_context --benchmark
python scripts/symbols.py --find persist_voice_response --callers
```

The packet identifies the invariant, gate, current symbol ranges, and pytest nodes. Source previews have line and 4 KiB excerpt limits. Continue with `--show --from-line N` only if you need that next window. The search scans tracked Python in the requested area and returns at most 40 results. Caller matches are lexical candidates, including literal `getattr` names. Dynamic dispatch can require inspection of the owning contract. For untracked files, use the path-specific command.

The offline probe compares the bytes received for a bounded packet, including its excerpts and headings, with the sum of the same complete files. It reports the checkout SHA and dirty state. This isolates navigation payload size. A development trial must still measure all extra reads, edits, verification, and retries.

## Summarize sanitized paired trials

Run `python -m scripts.agent_costs < sanitized-trials.json` in a shell that supports input redirection. In PowerShell, use `Get-Content -Raw sanitized-trials.json | python -m scripts.agent_costs`.

Provide one JSON array row per task, pair, and arm. Sum all requests and retries within that trial before exporting it. Required metadata is a packet task name, positive integer `pair`, `arm` of `baseline` or `candidate`, Boolean `accepted`, and `elapsed_seconds`. Optional numeric fields are `cost_usd`, `input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_tokens`, `tool_calls`, `duplicate_retrieval_bytes`, `patch_failures`, and `test_runs`. Omit unknown fields. Use actual charges or a consistently applied rate. Record cached input as a subset of input and preserve the provider's output and reasoning convention.

The report includes failed and incomplete trials in aggregate spend and accepted-task cost. The paired median uses pairs with two accepted results and usable billing data. Compare acceptance counts, missing data, and cost per accepted task alongside it. Match runner settings, acceptance gates, and cache state before comparing. Keep raw session material outside this tool.
