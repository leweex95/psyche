# GitHub Copilot instructions

This repository's canonical agent instructions are in [`AGENTS.md`](../AGENTS.md). Read it first, then [`docs/AGENT_MAP.md`](../docs/AGENT_MAP.md) before exploring.

Key rules (full list in `AGENTS.md`):
- Run `git status --short` first; modified/untracked files may be user work. Never revert or overwrite them without reading the diff.
- Search first (grep, glob, or `Select-String`), then read only the needed line range. Do not read `src/psyche/cli.py`, `src/psyche/storage/database.py`, or `tests/unit/test_voice_primitives.py` end to end.
- Iterate with focused tests: `python scripts/check.py tests/unit/test_x.py::test_name`. Before reporting, run `python scripts/check.py`; CI runs the same gates on push, so don't duplicate a green CI run.
- Never open, read, transmit, or inspect `essay.md`, `.env`, `%USERPROFILE%\.psyche`, `*.db`, `*.key`, or real transcripts without explicit authorization. Use synthetic fixtures under `tmp_path`.
- Never run live-provider commands or modes (`psyche doctor --provider`, `PSYCHE_EVAL_LIVE=1`, `--live-provider`, the opt-in local-embedding test) without explicit authorization.
- Update only docs whose claims changed. Do not rewrite status tables or mark incomplete gates complete.
- Keep privacy, encryption, local-only STT/TTS, data minimization, user control, and safety requirements intact.
- Keep debug outputs and one-off analysis scripts out of the repo or under `evals/results/`; review and delete them regularly (see `AGENTS.md` Artifact hygiene).

For module ownership, large-file anchors, test routing, change recipes, and invariants, see `docs/AGENT_MAP.md`. Current status and evidence live in `docs/IMPLEMENTATION_STATUS.md` and `docs/TEST_REPORT.md`.