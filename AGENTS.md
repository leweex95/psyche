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

## Repository workflow

- Read `docs/AGENT_MAP.md` before exploring. It maps modules, large-file anchors, focused test commands, and safe-edit boundaries.
- Start with `git status --short`. Modified or untracked files may be user work; never revert, overwrite, or reformat them without reading the diff first.
- Search first (`rg`, grep, glob), then read only the needed line range. Do not read `src/psyche/cli.py`, `src/psyche/storage/database.py`, or `tests/unit/test_voice_primitives.py` end to end.
- Iterate with the focused tests in the map; use `python -m pytest path::test -q` while working. Run `python -m pytest -q`, `python -m compileall -q src evals`, and `git diff --check` once before reporting.
- Update only docs whose claims your change affects. Do not rewrite status tables, append duplicate progress narratives, or mark incomplete gates complete.
- Never open, read, transmit, or inspect `essay.md`, `.env`, `%USERPROFILE%\.psyche`, `*.db`, `*.key`, or real transcripts without explicit authorization. Use synthetic fixtures under `tmp_path`.
- Never run live-provider commands or modes (`psyche doctor --provider`, `PSYCHE_EVAL_LIVE=1`, `--live-provider`, the opt-in local-embedding test) without explicit authorization.
