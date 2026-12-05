# Local Graphify

Graphify = optional local-only aid for architecture discovery, dependency tracing, impact analysis. Read known symbols directly; trivial tasks do not need graph queries. Never load whole graph into agent context.

## Authority and freshness

Claim precedence per [architecture guide](ARCHITECTURE.md#claim-precedence). Generated graph = discovery aid, not implementation or acceptance evidence.

Graphify `update` path code-only. Does not keep Markdown, developer instructions, configuration, other non-code descriptions current; non-code nodes from earlier extractions may be stale. Use source documents for design + acceptance claims, not graph results.

Commit + branch-switch hooks trigger Graphify refreshes; commit + checkout refreshes run in background, so graph can temporarily lag. Managed post-merge hook refreshes after a merge. Uncommitted edits do not trigger hooks. Run `.\scripts\graphify.ps1 -RefreshOnly` after uncommitted code changes or whenever freshness matters. Hooks local to each checkout; bootstrap fresh clone with `.\scripts\graphify.ps1`.

## Setup and refresh (Windows)

Graphify 0.9.66 = separate developer tool installed with `uv`; repository does not install or update it. Windows executable launcher unreliable here; use module invocation through uv tool interpreter:

```powershell
.\scripts\graphify.ps1
```

Refreshes code graph, installs/updates local Git hooks. Uses `%APPDATA%\uv\tools\graphifyy\Scripts\python.exe`; set `GRAPHIFY_PYTHON` to alternate interpreter only if it already has Graphify installed. Graph refresh without touching hooks:

```powershell
.\scripts\graphify.ps1 -RefreshOnly
```

For hooks only:

```powershell
.\scripts\graphify.ps1 -HooksOnly
```

Script calls only `python -m graphify update <checkout> --force` + local hook installer. Update re-extracts code without LLM backend. Does not install Graphify, call provider, or send repository data elsewhere. Script pins `PYTHONHASHSEED=0` when unset, matching Graphify's own hooks, avoiding Windows interpreter re-exec failure in update command. Bootstrap fresh checkout with default command; use `-RefreshOnly` to repair stale graph. Generated graph output under ignored `graphify-out/`.

Installer adds managed sections to existing post-commit + post-checkout hooks (code commits, branch switches), preserving other hook content. Bootstrap also adds managed post-merge section. Graphify rebuild lock serializes overlapping updates; generated files do not invoke Git hooks, so refreshes do not recursively trigger themselves. Hook installation local to checkout; rerun after cloning.

## Agent use

When graph context useful, prefer focused query with small output budget:

```powershell
$env:PYTHONHASHSEED = "0"
& "$env:APPDATA\uv\tools\graphifyy\Scripts\python.exe" -m graphify query "focused architecture or dependency question" --budget 500
```

Use `path` for specific relationship or `explain` for one known graph concept. Avoid broad queries; never dump `graph.json` into context. `.graphifyignore` excludes personal writing, private evaluation outputs, credentials, databases, environments, generated artifacts; do not loosen exclusions to answer a question.

## Verification

```powershell
& "$env:APPDATA\uv\tools\graphifyy\Scripts\python.exe" -m graphify hook status
git check-ignore graphify-out/graph.json
```

After refresh, verify focused query against changed code symbol. Graph = disposable local output; do not commit.
