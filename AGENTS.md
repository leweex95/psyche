# Engineering instructions

- Work on one authorized slice. Start with `git status --short`, then inspect the relevant staged and unstaged hunks. Protect user work from staging, reformatting, or deletion without authorization.
- Start with one owner and test from [the agent map](docs/AGENT_MAP.md). Read symbol ranges and path-specific hunks. Expand to answer a named blocker. Review history when the task requires it.
- Preserve encoding and use LF for tracked Python. Use `git diff --stat`, then `git diff --ignore-cr-at-eol -- <path>` for review. After a failed patch, inspect the current hunk and rebuild the patch against it.
- Use synthetic data under `tmp_path`. Never inspect or transmit personal essays, real transcripts, databases, keys, credentials, `.env`, or user data directories. Preserve encryption, data minimization, user control, and local-only STT/TTS.
- Live provider requests, physical voice tests, opt-in embedding runs, and destructive commands require explicit authorization. Keep safety policy complete and fail closed at its budget boundary. Never log secrets or content-bearing payloads.
- Route focused tests with `python scripts/check.py --changed --plan` or explicit pytest targets. Use pytest-only `--iterate` for repeat feedback and the applicable canonical gate for delivery. Reuse green CI only for the same code state and applicable platforms/gates, and run local whitespace checks on local changes. Keep offline, Windows/DPAPI, live provider, hardware, and human or clinical acceptance evidence distinct.
- Maintain one source for each claim. Update the owning docs only when the claim changes. Keep debug outputs outside the repo or under ignored `evals/results/`. Review references before removing artifacts and retain evidence required by current citations.
- Place new product modules in the owning subpackage and add them to the agent map and test routing. Keep package initializers minimal.
- For architecture discovery, dependency tracing, or impact analysis, use bounded Graphify queries when the local graph exists. For known symbols, read source directly; source code remains authoritative. Never load the whole graph. Graphify is local code-only and must not use an LLM or transmit repository content. See [Graphify workflow](docs/GRAPHIFY.md).

Before handoff or compaction, keep one short checkpoint outside tracked files. Record base SHA and staged/unstaged scope, changed symbols, completed work, invariants, verification state, blockers, and next action. Use [the checkpoint and measurement guide](docs/AGENT_EFFICIENCY.md) when needed.
