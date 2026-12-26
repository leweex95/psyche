[CmdletBinding()]
param(
    [switch]$AllowLive,
    [switch]$AllowDailyProvider,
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
    # Only recover an explicitly installed default Psyche task. Custom and
    # live instances must be started by their owner with the intended flags.
    $taskName = 'Psyche n8n'
    $deadline = [DateTime]::UtcNow.AddSeconds(120)
    $requested = $false
    $task = $null
    Write-Host "Waiting for n8n readiness on 127.0.0.1:$N8nPort"
    while ($true) {
        try {
            $health = Invoke-RestMethod -Uri "http://127.0.0.1:$N8nPort/healthz/readiness" -TimeoutSec 2 -MaximumRedirection 0 -UseBasicParsing
            if ($health.status -eq 'ok') { break }
        } catch { }
        $listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
        if (-not $requested -and $N8nPort -notin $listeners.Port) {
            if ($AllowLive -or $N8nPort -ne 5678 -or ($env:N8N_PORT -and $env:N8N_PORT -ne '5678')) {
                throw "Start the intended n8n instance on port $N8nPort before opening monitoring."
            }
            $task = Get-ScheduledTask -TaskPath '\' -TaskName $taskName -ErrorAction SilentlyContinue
            if (!$task -or $task.State -eq 'Disabled') {
                throw 'No enabled Psyche n8n task. Run integrations\n8n\autostart.ps1 once or start n8n manually.'
            }
            $requested = $true
            if ($task.State -ne 'Running') {
                Start-ScheduledTask -TaskName $taskName -TaskPath '\'
            }
        }
        if ([DateTime]::UtcNow -ge $deadline) {
            $detail = if ($task) {
                $info = Get-ScheduledTaskInfo -TaskPath '\' -TaskName $taskName
                "Psyche n8n task result: $($info.LastTaskResult)"
            } else { 'Readiness endpoint did not return status ok.' }
            throw "n8n unavailable on port $N8nPort after 120 seconds. $detail"
        }
        Start-Sleep -Seconds 2
    }
    Write-Host 'n8n ready.'
    $dashboard = 'https://leweex95.github.io/psyche-monitoring/'
    Write-Host "Opening owner LLMOps / FinOps dashboard: $dashboard"
    Start-Process $dashboard
    if ($AllowDailyProvider) {
        # The monitor is a separate process from the n8n scheduled task.
        $env:PSYCHE_N8N_DAILY_PROVIDER_PROBE = '1'
        $env:PSYCHE_N8N_DAILY_PROVIDER_UNATTENDED = '1'
    }
    & $python @arguments
    exit $LASTEXITCODE
} finally { Pop-Location }
