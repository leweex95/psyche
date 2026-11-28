# Engineering instructions

- Inspect existing implementations, interfaces, tests, and working-tree changes before adding or changing functionality.
- Reuse existing abstractions and contracts; do not replace a working interface with an obsolete illustrative design.
- Implement one explicitly authorized iteration at a time. Do not expand scope or infer authorization for adjacent work.
- Prefer focused, deterministic offline tests with synthetic data. Avoid unnecessary cloud LLM/API calls; live-provider checks must be explicitly authorized and opt-in.
- Never access personal psychological data during development without explicit authorization. Do not open, import, transmit, or inspect user essays or databases unless specifically authorized.
- Never fabricate test results, measurements, reviews, or acceptance status. Distinguish implemented, planned, mocked, live-provider, hardware-verified, and clinically reviewed capabilities.
- Keep documentation synchronized with actual implementation and verification; do not mark incomplete gates complete.
- Preserve privacy, encryption, local-only STT/TTS, data minimization, user control, and safety requirements.
- Avoid speculative abstractions, unnecessary infrastructure, unrelated refactoring, and changes outside the authorized scope.
- Place new modules in an existing or new subpackage under `src/psyche/` (e.g. `storage/`, `commands/`, `memory/`, `conversation/`) rather than dumping them at `src/psyche/` root or the repo root, unless a top-level location is explicitly requested or is clearly best practice (e.g. a composition root or shared utility). Keep `__init__.py` files minimal and add new modules to `docs/AGENT_MAP.md`.
- Keep debug outputs and one-off analysis scripts out of the repo or under `evals/results/`; review and delete them regularly (see Artifact hygiene).

## Repository workflow

- Read `docs/AGENT_MAP.md` before exploring. It maps modules, large-file anchors, focused test commands, and safe-edit boundaries.
- Start with `git status --short`. Modified or untracked files may be user work; never revert, overwrite, or reformat them without reading the diff first.
- Search first (grep, glob, or `Select-String`), then read only the needed line range. Do not read `src/psyche/cli.py`, `src/psyche/storage/database.py`, or `tests/unit/test_voice_primitives.py` end to end.
- Iterate with focused tests from the map: `python scripts/check.py tests/unit/test_x.py::test_name`. Before reporting, run `python scripts/check.py` (unit + integration + compileall + whitespace checks). CI runs the same gates on push (`.github/workflows/checks.yml`); when CI is green, do not rerun the full suite locally.
- A project skill at `.claude/skills/psyche-orientation/SKILL.md` gives a compact orientation and the current active-development list; OpenCode, Claude Code, and GitHub Copilot auto-discover it.
- Update only docs whose claims your change affects. Do not rewrite status tables, append duplicate progress narratives, or mark incomplete gates complete.
- Never open, read, transmit, or inspect `essay.md`, `.env`, `%USERPROFILE%\.psyche`, `*.db`, `*.key`, or real transcripts without explicit authorization. Use synthetic fixtures under `tmp_path`.
- Never run live-provider commands or modes (`psyche doctor --provider`, `PSYCHE_EVAL_LIVE=1`, `--live-provider`, the opt-in local-embedding test) without explicit authorization.

## Artifact hygiene (debug outputs and one-off scripts)

- Debug output files (logs, JSON dumps, raw provider calls, score reports, case results) and scripts written for a single analysis or debugging session are disposable, not product code. Do not commit them.
- Keep generated outputs outside the repo or under `evals/results/` (gitignored scratch) and delete them when the analysis is done. If a stable eval input or fixture is needed, give it a stable name under `evals/` and document it in `docs/AGENT_MAP.md`.
- Before keeping or adding such a file, confirm it is referenced by committed code, tests, or docs. Unreferenced artifacts are deletion candidates.
- Regularly review `git status --short` and untracked files; delete debug or one-off artifacts that are no longer needed after confirming they are unreferenced and not active user work. Read diffs first; never delete modified or untracked files that may be WIP without authorization.
- If a doc cites verification evidence (raw calls, score reports), retain that evidence or remove the citation in the same change.
- Never delete personal data, databases, keys, transcripts, or anything under `essay.md`, `.env`, or `%USERPROFILE%\.psyche`.

## Documentation policy

- Optimize documentation for agent consumption and semantic density.
- Prefer concise bullets, tables, schemas, and explicit contracts over narrative prose.
- Eliminate filler, repetition, decorative language, and redundant summaries.
- Preserve all requirements, constraints, invariants, decision rationale, dependencies, and edge cases.
- Use consistent terminology and explicit file references.
- Avoid ambiguous abbreviations and excessive shorthand.
- Maintain a single authoritative source for each piece of information.
- Keep documentation modular and selectively retrievable.
- Update existing documentation rather than duplicating information.
- Target a 40–60% token reduction relative to conventional narrative documentation where achievable without semantic loss.
- Prioritize correctness and unambiguous interpretation over token reduction.
