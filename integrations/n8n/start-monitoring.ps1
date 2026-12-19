[CmdletBinding()]
param(
    [switch]$AllowLive,
    [string]$MonitoringRepo,
    [ValidateRange(1,65535)][int]$N8nPort = 5678
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).ProviderPath
if (-not $MonitoringRepo) { $MonitoringRepo = Join-Path (Split-Path -Parent $repo) 'psyche-monitoring' }
$frontend = (Resolve-Path -LiteralPath $MonitoringRepo).ProviderPath
$python = Join-Path $repo '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Create the Psyche virtual environment first.' }
$npm = Get-Command npm.cmd -ErrorAction Stop
$npmRoot = & $npm.Source root -g
if ($LASTEXITCODE -ne 0) { throw 'Unable to resolve the global npm directory.' }
$n8n = Join-Path $npmRoot 'n8n\bin\n8n'
if (-not (Test-Path -LiteralPath $n8n -PathType Leaf)) { throw 'Install n8n globally first.' }
Push-Location -LiteralPath $frontend
try {
    if (Test-Path -LiteralPath (Join-Path $frontend 'package-lock.json') -PathType Leaf) {
        & $npm.Source ci --no-audit --no-fund
    } else {
        & $npm.Source install --no-audit --no-fund
    }
    if ($LASTEXITCODE -ne 0) { throw 'Monitoring dependency installation failed.' }
    & $npm.Source run build
    if ($LASTEXITCODE -ne 0) { throw 'Monitoring frontend build failed.' }
} finally { Pop-Location }
Push-Location -LiteralPath $repo
try {
    $arguments = @('-m', 'integrations.n8n.connectors.monitoring_local', '--dist', (Join-Path $frontend 'dist'), '--n8n-cli', $n8n)
    $folder = if ($env:N8N_USER_FOLDER) { $env:N8N_USER_FOLDER } else { $env:USERPROFILE }
    $eventLog = Join-Path $folder '.n8n\psycheMonitoringEvents.log'
    $arguments += @('--direct', '--n8n-port', [string]$N8nPort, '--event-log', $eventLog)
    if ($AllowLive) { $arguments += '--allow-live' }
    $dashboard = 'https://leweex95.github.io/psyche-monitoring/'
    Write-Host "Opening owner LLMOps / FinOps dashboard: $dashboard"
    Start-Process $dashboard
    & $python @arguments
    exit $LASTEXITCODE
} finally { Pop-Location }
