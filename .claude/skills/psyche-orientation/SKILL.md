---
name: psyche-orientation
description: Fast orientation and common actions for the psyche repo (a local-first psychological-support CLI). Use this skill at the start of ANY task in this repository — architecture questions, "where does X live", how to run tests, what is off-limits, or how to make a change — so you do not rescrape the codebase. Trigger on mentions of psyche, src/psyche, AGENT_MAP, active context, session summaries, memory extraction, durable extraction, SQLCipher, orchestrator, voice pipeline, or running pytest in this repo.
---

# Psyche orientation

This skill is a cheap entry point. It does not replace the canonical docs; it tells you
which one to read and which files to avoid.

## First three moves

1. `git status --short` — modified/untracked files may be the user's active work. Never
   revert, reformat, or stage them without reading the diff and getting authorization.
2. Read `docs/AGENT_MAP.md` (short) for the full repo map, large-file anchors, and test
   routing. Read `AGENTS.md` for mandatory rules.
3. Search before reading: use your grep/glob tools (or `Select-String` in PowerShell; `rg` is not installed here), then open only the needed range.
   Do not read `src/psyche/cli.py`, `src/psyche/storage/database.py`, or
   `tests/unit/test_voice_primitives.py` end to end.

## Architecture snapshot

- Entry point: Typer app in `src/psyche/cli.py`; command groups can live in
  `src/psyche/commands/`.
- Turn flow: persist user message -> safety override -> bounded prompt -> provider ->
  persist assistant message -> optional memory candidate.
- Storage: one SQLCipher DB; Windows DPAPI key; sessions, memories, provenance,
  profiles, embeddings, active context, summaries, FTS.
- Voice stays local (capture/VAD/faster-whisper/Piper); only text reaches the provider.
- Evals are offline; live modes need explicit authorization.

## Where to look

| Need | Start here | Focused tests |
|---|---|---|
| CLI command / wiring | `src/psyche/cli.py`, `src/psyche/commands/` | `tests/unit/test_cli.py` |
| Config / env | `src/psyche/config.py`, `config/default.yaml` | `tests/unit/test_config.py` |
| Safety | `src/psyche/safety.py`, `src/psyche/conversation/prompts.py` | `tests/unit/test_safety.py` |
| Turn orchestration / context | `src/psyche/conversation/orchestrator.py` | `tests/unit/test_orchestrator.py` |
| Active context | `src/psyche/storage/active_context.py` | `tests/unit/test_active_context.py` |
| Session summaries | `src/psyche/storage/session_summaries.py` | `tests/unit/test_session_summaries.py` |
| Extraction / retrieval | `src/psyche/memory/extractor.py`, `retriever.py` | `tests/unit/test_memory_retriever.py` |
| Durable extraction (WIP) | `src/psyche/memory/durable_extraction.py`, `src/psyche/storage/extraction_jobs.py` | `tests/integration/test_durable_extraction.py` |
| Embeddings | `src/psyche/memory/embeddings.py` | `tests/unit/test_embeddings.py` |
| Providers | `src/psyche/llm/` | `tests/unit/test_provider_config.py` |
| Voice | `src/psyche/voice/` | `tests/unit/test_voice_primitives.py` |

## Common actions (repo root)

```powershell
git status --short
python scripts/check.py                          # full local gate
python scripts/check.py tests/unit/<focused>.py  # focused test + static gates
python scripts/check.py --ci                     # exactly what GitHub Actions runs
```

`scripts/check.py` uses the interpreter that launched it, sets `PYTHONPATH=src`, and
runs pytest -> compileall -> whitespace checks. GitHub Actions
(`.github/workflows/checks.yml`) runs the same gates on every push; when CI is green,
do not rerun the full suite locally. Use `.venv\Scripts\python.exe` if system `python`
lacks deps; both currently work. Do not run live-provider commands
(`psyche doctor --provider`, `PSYCHE_EVAL_LIVE=1`, `--live-provider`, opt-in local
embedding test) without explicit authorization.

## Active development — do not touch without authorization

Run `git status --short` first. Any modified or untracked file may be user work; never
edit, reformat, or stage it without reading the diff and getting authorization. Known
WIP areas include hybrid retrieval, durable extraction, semantic consolidation, and
knowledge-graph work. `essay.md` is personal data; never open or commit it.

## Change workflow

1. Find the owning module and focused test in the table or `docs/AGENT_MAP.md`.
2. Make the smallest change that fits existing abstractions.
3. Run `python scripts/check.py <focused test>` while iterating.
4. Before reporting, run `python scripts/check.py` (or rely on a green CI run after
   push; do not duplicate it locally).
5. Update only docs whose claims changed; add new Python modules to
   `docs/AGENT_MAP.md` (a test enforces this).

## Non-negotiables

- Never open, read, transmit, or inspect `essay.md`, `.env`, `%USERPROFILE%\.psyche`,
  `*.db`, `*.key`, or real transcripts without explicit authorization.
- Use synthetic fixtures under `tmp_path`.
- Keep encryption, local-only STT/TTS, data minimization, user control, and safety
  intact. Do not mark unimplemented gates complete.
- Prefer subpackages under `src/psyche/` over new root-level modules.
- Keep debug outputs and one-off analysis scripts out of the repo or under `evals/results/`; review and delete them regularly (see `AGENTS.md` Artifact hygiene).
