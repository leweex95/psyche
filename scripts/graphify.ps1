param(
    [switch]$RefreshOnly,
    [switch]$HooksOnly
)

$ErrorActionPreference = "Stop"

function Invoke-Graphify {
    param([string[]]$GraphifyArguments)

    & $script:GraphifyPython -m graphify @GraphifyArguments
    if ($LASTEXITCODE -ne 0) {
        throw "Graphify exited with code $LASTEXITCODE."
    }
}

function Install-PostMergeHook {
    $hookPathOutput = & git -C $script:RepositoryRoot rev-parse --git-path hooks/post-merge
    if ($LASTEXITCODE -ne 0) {
        throw "Could not locate the Git post-merge hook."
    }

    $hookPath = $hookPathOutput.Trim()
    if (-not [System.IO.Path]::IsPathRooted($hookPath)) {
        $hookPath = Join-Path $script:RepositoryRoot $hookPath
    }
    $hookPath = [System.IO.Path]::GetFullPath($hookPath)
    $hookDirectory = Split-Path -Parent $hookPath
    [System.IO.Directory]::CreateDirectory($hookDirectory) | Out-Null

    $startMarker = "# psyche-graphify-merge-start"
    $endMarker = "# psyche-graphify-merge-end"
    $block = @'
# psyche-graphify-merge-start
# Graphify's update command uses a repository lock and performs local code-only extraction.
if command -v powershell.exe >/dev/null 2>&1; then
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/graphify.ps1 -RefreshOnly
    _graphify_status=$?
elif command -v pwsh.exe >/dev/null 2>&1; then
    pwsh.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File scripts/graphify.ps1 -RefreshOnly
    _graphify_status=$?
elif command -v graphify >/dev/null 2>&1; then
    graphify update "$(git rev-parse --show-toplevel)" --force
    _graphify_status=$?
else
    echo "[graphify hook] Graphify/Python unavailable; run scripts/graphify.ps1 -RefreshOnly." >&2
    _graphify_status=1
fi
if [ "$_graphify_status" -ne 0 ]; then
    echo "[graphify hook] post-merge refresh failed; run scripts/graphify.ps1 -RefreshOnly." >&2
fi
# psyche-graphify-merge-end
'@
    $newline = "`n"

    if (Test-Path -LiteralPath $hookPath) {
        $content = [System.IO.File]::ReadAllText($hookPath)
        if ($content.Contains($startMarker) -xor $content.Contains($endMarker)) {
            throw "The existing post-merge hook has an incomplete Graphify block; refusing to alter it."
        }
        if ($content.Contains($startMarker)) {
            $start = $content.IndexOf($startMarker, [System.StringComparison]::Ordinal)
            $end = $content.IndexOf($endMarker, $start, [System.StringComparison]::Ordinal)
            if ($end -lt 0) {
                throw "The existing post-merge hook has a malformed Graphify block."
            }
            $end += $endMarker.Length
            $content = $content.Substring(0, $start) + $block.TrimEnd() + $content.Substring($end)
        } else {
            $content = $content.TrimEnd("`r", "`n") + $newline + $block
        }
    } else {
        $content = "#!/bin/sh`n" + $block
    }

    if ($content.Contains("`r`n")) {
        $content = $content.Replace("`r`n", "`n").Replace("`n", "`r`n")
    }
    [System.IO.File]::WriteAllText(
        $hookPath,
        $content,
        [System.Text.UTF8Encoding]::new($false)
    )
}

$rootOutput = & git rev-parse --show-toplevel
if ($LASTEXITCODE -ne 0) {
    throw "Run this command inside a Git checkout."
}
$script:RepositoryRoot = $rootOutput.Trim()

if ($env:GRAPHIFY_PYTHON) {
    $script:GraphifyPython = $env:GRAPHIFY_PYTHON
} elseif ($env:APPDATA) {
    $script:GraphifyPython = Join-Path $env:APPDATA "uv/tools/graphifyy/Scripts/python.exe"
} else {
    throw "APPDATA is unavailable. Set GRAPHIFY_PYTHON to the Python interpreter with Graphify installed."
}

if (-not (Test-Path -LiteralPath $script:GraphifyPython -PathType Leaf)) {
    throw "Graphify Python was not found at '$script:GraphifyPython'. Install Graphify separately or set GRAPHIFY_PYTHON."
}
if (-not (Test-Path Env:PYTHONHASHSEED)) {
    # Graphify's deterministic update path re-execs Python; pin it before startup
    # to avoid the Windows os.execvpe failure in this uv interpreter.
    $env:PYTHONHASHSEED = "0"
}
& $script:GraphifyPython -c "import graphify"
if ($LASTEXITCODE -ne 0) {
    throw "The selected Python interpreter cannot import Graphify."
}

if (-not $HooksOnly) {
    Invoke-Graphify -GraphifyArguments @("update", $script:RepositoryRoot, "--force")
}

if (-not $RefreshOnly) {
    # Graphify's installer appends managed sections to existing hooks rather than replacing them.
    Invoke-Graphify -GraphifyArguments @("hook", "install", $script:RepositoryRoot)
    Install-PostMergeHook
    Invoke-Graphify -GraphifyArguments @("hook", "status", $script:RepositoryRoot)
}
