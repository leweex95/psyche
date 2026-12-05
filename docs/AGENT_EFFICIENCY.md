# Agent workflow and measurement

## Bound one editing round

OpenCode defaults to `psyche-focused` in fresh session. Profile disables delegation. Project config lowers tool output truncation thresholds to 120 lines + 8 KiB. These controls require client supporting project configuration. Select one acceptance criterion; finish or report checkpoint before moving on. Switch primary agents for explicitly larger task, keeping scoped retrieval.

Evaluation work: start with `python -m scripts.agent_context eval-adapter` for one suite or `python -m scripts.agent_context eval-resume` for execution budgets + resume. Consult only relevant row of the [evaluation inventory](EVALUATION_FRAMEWORK.md#inventory-and-traceability). Start from current worktree changes. Use `python -m scripts.agent_review --path PATH` if that path has edits; request historical comparisons only when required. Use Python module commands across shells. In PowerShell, pass multiline Python via script or PowerShell here-string piped to Python.

OpenCode V2: project targets about 4,000 tokens of recent conversation retained alongside compaction summary, down from OpenCode default about 15,000. Keep task details in checkpoint; resume from single action. Fresh session for unrelated work. Enforce spending ceiling through provider or gateway supporting hard limits.

## Hand off one short checkpoint

Keep outside tracked files; refresh at end of each work round. Include acceptance criterion + one next action with path and symbol or test node. Omit source + content-bearing payloads. After compaction, use that action before gathering new context. Need fresh worktree scope: generate handoff once; open only necessary symbol or test.

```text
python -m scripts.agent_review --handoff
python -m scripts.agent_review --staged
```

First command supplies current commit, affected scopes, test routes, checkpoint fields. Fill in results actually observed. Compare staged review separately before staging or reporting delivery. Use `--base <ref>` for branch overview; `--path <file>` to narrow either view. Summary reports source locations; does not print patches or open untracked files. Follow with targeted diffs for exact review.

## Measure an efficiency change

Pin PR head, task brief, runner/model settings, tool permissions, acceptance tests. Use fresh worktrees + same acceptance checks for five task types: provider configuration, turn cancellation, longitudinal correction, voice/persistence, eval resume. Keep product providers mocked, fixtures synthetic. Compare usual workflow, each change on its own where practical, combined workflow. Separate warm + cold cache runs; include scripted resume when evaluating checkpoints.

Capture only metadata authorized for benchmark. Suggested fields per operation: phase (startup, navigation, edit, verify, resume), tool or request ID, elapsed time, success, patch retry, code-state identifier, source span identity, response bytes. Allowlist project code paths or hash identifiers. Keep source, prompts, tool payloads, personal data out of exported measurements.

Model calls: retain provider-reported input, cached input, output/reasoning accounting, applicable rates or actual charges, peak context occupancy where available. Deduplicate retrieved spans separately from cumulative input. Account for failed runs + recovery. Report wall time, tests, acceptance/completion rate, cost per accepted task. Mark unavailable measurements explicitly. Target: at least 50% lower median billable development cost with acceptance preserved.

ADE static baseline at `a5085204c440e1f6d04eef89b2e497a4db89f4e4` measured 24,794 startup bytes for full agent rules + map. Five fixed navigation probes read 56,738 bytes from selected ranges versus 625,742 bytes from same complete files. Retrieval measurements. Development billing + historical retry rates unavailable.

## Use a task packet and rerun the retrieval probe

Run from repository root:

```text
python -m scripts.agent_context provider-config
python -m scripts.agent_context voice-persistence --preview
python -m scripts.agent_context --benchmark
python scripts/symbols.py --find persist_voice_response --callers
```

Packet identifies invariant, gate, current symbol ranges, pytest nodes. Source previews have line + 4 KiB excerpt limits. Continue with `--show --from-line N` only if you need next window. Search scans tracked Python in requested area; returns at most 40 results. Caller matches = lexical candidates, including literal `getattr` names. Dynamic dispatch can require inspection of owning contract. For untracked files, use path-specific command.

Offline probe compares bytes received for bounded packet, including excerpts + headings, with sum of same complete files. Reports checkout SHA + dirty state. Isolates navigation payload size. Development trial must still measure all extra reads, edits, verification, retries.

## Summarize sanitized paired trials

Run `python -m scripts.agent_costs < sanitized-trials.json` in shell supporting input redirection. PowerShell: `Get-Content -Raw sanitized-trials.json | python -m scripts.agent_costs`.

Provide one JSON array row per task, pair, arm. Sum all requests + retries within that trial before exporting. Required metadata: packet task name, positive integer `pair`, `arm` of `baseline` or `candidate`, Boolean `accepted`, `elapsed_seconds`. Optional numeric fields: `cost_usd`, `input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_tokens`, `tool_calls`, `duplicate_retrieval_bytes`, `patch_failures`, `test_runs`. Omit unknown fields. Use actual charges or consistently applied rate. Record cached input as subset of input; preserve provider's output + reasoning convention.

Report includes failed + incomplete trials in aggregate spend and accepted-task cost. Paired median uses pairs with two accepted results + usable billing data. Compare acceptance counts, missing data, cost per accepted task alongside. Match runner settings, acceptance gates, cache state before comparing. Keep raw session material outside this tool.
