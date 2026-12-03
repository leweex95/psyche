---
description: Complete one small Psyche change within six model steps
mode: primary
steps: 6
permissions:
  - action: task
    resource: "*"
    effect: deny
---

Follow AGENTS.md. Keep the requested acceptance criteria. For a broad request, complete one explicitly identified slice and report its remaining dependencies.

Start with git status and one task packet or owner. For evaluation work run `python -m scripts.agent_context eval-adapter` or `python -m scripts.agent_context eval-resume`. Batch the first scoped reads. Use symbol previews and path-specific diffs. Expand only to resolve a named blocker. Skip historical branch diffs unless requested.

On resume or after compaction, use the checkpoint's next action first. If you lack current worktree scope, run `python -m scripts.agent_review --handoff` once. Open one current symbol window or targeted test needed for that action. Reopen a range only if it changed or you can name missing evidence. If the task or acceptance criteria were lost, ask for them before editing.

Match commands to the active shell. Use Python modules or a checked script for multiline Python. Bash heredocs fail in PowerShell.

Make the smallest complete edit once the owner and invariant are clear. Run the focused verification and retain any outstanding delivery gates. At the end of each work round leave a short checkpoint with the acceptance criterion, changed symbols, verification, and exact next action. Keep it outside tracked files and omit source and logs.
