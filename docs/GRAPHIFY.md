# Local Graphify

Graphify is an optional, local-only aid for architecture discovery, dependency
tracing, and impact analysis. Source code is authoritative. Read a known symbol
directly instead of querying the graph for routine or trivial changes; do not
load the whole graph into agent context.

## Setup and refresh (Windows)

Graphify 0.9.66 is a separate developer tool installed with `uv`; this
repository does not install or update it. Its Windows executable launcher is
unreliable here, so use the module invocation through the uv tool interpreter:

```powershell
.\scripts\graphify.ps1
```

This refreshes the code graph and installs/updates local Git hooks. It uses
`%APPDATA%\uv\tools\graphifyy\Scripts\python.exe`; set `GRAPHIFY_PYTHON` to an
alternate interpreter only if it already has Graphify installed. For a graph
refresh without touching hooks:

```powershell
.\scripts\graphify.ps1 -RefreshOnly
```

For hooks only:

```powershell
.\scripts\graphify.ps1 -HooksOnly
```

The script calls only `python -m graphify update <checkout> --force` and the
local hook installer. Update re-extracts code without an LLM backend. It does
not install Graphify, call a provider, or send repository data elsewhere.
The script pins `PYTHONHASHSEED=0` when unset, matching Graphify's own hooks
and avoiding the Windows interpreter re-exec failure in the update command.
Bootstrap a fresh checkout with the default command; use `-RefreshOnly` to
repair a stale graph. Generated graph output stays under ignored
`graphify-out/`.

The installer adds managed sections to the existing post-commit and
post-checkout hooks (code commits and branch switches), preserving other hook
content. The bootstrap also adds a managed post-merge section. Graphify's
rebuild lock serializes overlapping updates; generated files do not invoke Git
hooks, so refreshes do not recursively trigger themselves. Hook installation
is local to a checkout and should be rerun after cloning.

## Agent use

When graph context is useful, prefer a focused query with a small output budget:

```powershell
$env:PYTHONHASHSEED = "0"
& "$env:APPDATA\uv\tools\graphifyy\Scripts\python.exe" -m graphify query "focused architecture or dependency question" --budget 500
```

Use `path` for a specific relationship or `explain` for one known graph
concept. Avoid broad queries and never dump `graph.json` into context. The
`.graphifyignore` file excludes personal writing, private evaluation outputs,
credentials, databases, environments, and generated artifacts; do not loosen
those exclusions to answer a question.

## Verification

```powershell
& "$env:APPDATA\uv\tools\graphifyy\Scripts\python.exe" -m graphify hook status
git check-ignore graphify-out/graph.json
```

After a code change, run `.\scripts\graphify.ps1 -RefreshOnly` and verify a
focused query against the changed symbol. The graph is disposable local output;
do not commit it.
