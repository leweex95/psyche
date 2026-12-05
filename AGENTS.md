# Engineering instructions

## Execution

- Work on one authorized slice. Start with `git status --short` and relevant staged/unstaged hunks. Protect user changes.
- Use [agent workflow](docs/AGENT_WORKFLOW.md) for ownership, test routing, bounded source discovery, Graphify and measurement. Read relevant symbols/hunks; expand only for named blockers.
- Preserve encoding; use LF for tracked Python. Review `git diff --stat` and path-specific diffs with `--ignore-cr-at-eol`. After failed patches, reread the affected hunk.
- Place modules in owning subpackages; update affected navigation and test routing. Keep package initializers minimal.

## Safety and privacy

- Use synthetic data under `tmp_path`. Never inspect or transmit personal essays, real transcripts, databases, credentials, `.env` or user data directories.
- Preserve encryption, data minimization, user control and local-only STT/TTS.
- Live provider requests, physical voice tests, opt-in embedding runs and destructive commands require explicit authorization.
- Preserve complete safety policy; fail closed at budget boundaries. Never log secrets or content-bearing payloads.

## Verification

- Use `python scripts/check.py --changed --plan` or explicit pytest targets; `--iterate` for repeat feedback; applicable canonical gate for delivery.
- Reuse green CI only for identical code state and applicable platforms/gates. Check local whitespace.
- Keep offline, Windows/DPAPI, live-provider, hardware, human and clinical acceptance distinct.

## Documentation lifecycle

- Maintain the canonical documentation set in `docs/AGENT_WORKFLOW.md`. One authoritative owner per claim.
- Update owning documents only when durable requirements, contracts, acceptance criteria, current status or outstanding work change.
- Never create tracked task reports, progress logs, milestone checklists, audit narratives or handover documents.
- Task plans and results belong in PR descriptions; temporary checkpoints and debug outputs remain untracked.
- Reference existing CI runs, commits and evaluation artifacts instead of duplicating evidence. Preserve cited evidence before removing artifacts.
- Do not duplicate information discoverable through source, tests or canonical documentation.
- New permanent documentation files require explicit authorization. Do not bypass documentation allowlists or verification gates.
- Retrieve relevant sections only; exclude historical reports from routine context.

## Handoff

Before handoff or compaction, maintain one short untracked checkpoint: base SHA, staged/unstaged scope, changed symbols, completed work, invariants, verification, blockers and next action.
