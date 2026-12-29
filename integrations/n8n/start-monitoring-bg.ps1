[CmdletBinding()]
param([string]$MonitoringRepo)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).ProviderPath
if (-not $MonitoringRepo) { $MonitoringRepo = Join-Path (Split-Path -Parent $repo) 'psyche-monitoring' }
$frontend = (Resolve-Path -LiteralPath $MonitoringRepo).ProviderPath
$python = Join-Path $repo '.venv\Scripts\python.exe'
$dist = Join-Path $frontend 'dist'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Create the Psyche virtual environment first.' }
if (-not (Test-Path -LiteralPath (Join-Path $dist 'index.html') -PathType Leaf)) {
    throw 'Build psyche-monitoring once with npm run build before starting the monitor.'
}
$npm = (Get-Command npm.cmd -ErrorAction Stop).Source
$npmRoot = & $npm root -g
if ($LASTEXITCODE -ne 0) { throw 'Unable to resolve the global npm directory.' }
$n8n = Join-Path $npmRoot.Trim() 'n8n\bin\n8n'
if (-not (Test-Path -LiteralPath $n8n -PathType Leaf)) { throw 'Install n8n globally first.' }
$folder = if ($env:N8N_USER_FOLDER) { $env:N8N_USER_FOLDER } else { $env:USERPROFILE }
$eventLog = Join-Path $folder '.n8n\psycheMonitoringEvents.log'
# Keep the server in the foreground so Task Scheduler can supervise it.
# The monitor restores the protected key for this Windows account and retries
# n8n discovery. No live-provider permission is granted by startup.
Push-Location -LiteralPath $repo
try {
    & $python -m integrations.n8n.connectors.monitoring_local --dist $dist --n8n-cli $n8n --direct --n8n-port 5678 --event-log $eventLog
    exit $LASTEXITCODE
} finally { Pop-Location }
