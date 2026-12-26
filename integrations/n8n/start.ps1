[CmdletBinding()]
param([switch]$AllowLive, [switch]$AllowTextGenHub, [switch]$AllowTextGenHubUnattended, [switch]$AllowDailyProvider, [switch]$AllowDailyAutomation)
$ErrorActionPreference = 'Stop'
if ($AllowDailyAutomation) {
    $AllowTextGenHub = $true
    $AllowTextGenHubUnattended = $true
    $AllowDailyProvider = $true
}

# TextGenHub 3.1 rejects disposable chats when a persistent task scope is inherited.
if (($AllowTextGenHub -or $AllowDailyProvider) -and $env:TEXTGENHUB_CONVERSATION_SCOPE_FILE) {
    throw 'Disposable evaluations require TEXTGENHUB_CONVERSATION_SCOPE_FILE to be unset. Start in an unscoped terminal.'
}

# This script belongs in <psyche>/integrations/n8n/. All paths are derived here.
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).ProviderPath
$python = Join-Path $repo '.venv\Scripts\python.exe'
$connector = Join-Path $repo 'integrations\n8n\connectors\provider_benchmark.py'
$safetyConnector = Join-Path $repo 'integrations\n8n\connectors\safety_benchmark.py'
$dispatchConnector = Join-Path $repo 'integrations\n8n\connectors\monitoring_dispatch.py'
$retrievalConnector = Join-Path $repo 'integrations\n8n\connectors\monitoring_retrieval.py'
$liveSafetyConnector = Join-Path $repo 'integrations\n8n\connectors\monitoring_live_safety.py'
$evaluationConnector = Join-Path $repo 'integrations\n8n\connectors\monitoring_model_evaluation.py'
foreach ($file in @($python, $connector, $safetyConnector, $dispatchConnector, $retrievalConnector, $liveSafetyConnector, $evaluationConnector)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "Required file missing: $file. Update the Psyche checkout and create its .venv before starting n8n."
    }
}
$n8n = Get-Command n8n.cmd -ErrorAction Stop

# Fail before startup if the browser would reach an existing instance with stale environment.
$port = 5678
if (-not [string]::IsNullOrWhiteSpace($env:N8N_PORT)) {
    if (-not [int]::TryParse($env:N8N_PORT, [ref]$port) -or $port -lt 1 -or $port -gt 65535) {
        throw 'N8N_PORT must be an integer from 1 to 65535.'
    }
}
$listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
if ($listeners | Where-Object { $_.Port -eq $port }) {
    throw "Port $port already has a listener. Stop the existing n8n instance (Ctrl+C in its terminal) before using this launcher."
}

# Enable only the Execute Command node required by this workflow; preserve other exclusions.
$excluded = @('n8n-nodes-base.localFileTrigger')
if (-not [string]::IsNullOrWhiteSpace($env:NODES_EXCLUDE)) {
    $raw = $env:NODES_EXCLUDE.Trim()
    if (-not ($raw.StartsWith('[') -and $raw.EndsWith(']'))) {
        throw 'NODES_EXCLUDE must be a JSON array of node names.'
    }
    foreach ($entry in @(ConvertFrom-Json -InputObject $raw)) {
        if ($null -eq $entry) { continue }
        if ($entry -isnot [string]) { throw 'NODES_EXCLUDE must contain only node names.' }
        if ($entry -ne 'n8n-nodes-base.executeCommand') { $excluded += $entry }
    }
}
$excluded = @($excluded | Select-Object -Unique)
$env:NODES_EXCLUDE = ConvertTo-Json -InputObject $excluded -Compress
$env:N8N_LISTEN_ADDRESS = '127.0.0.1'
$env:PSYCHE_N8N_PYTHON = $python
$env:PSYCHE_N8N_CONNECTOR = $connector
$env:PSYCHE_N8N_SAFETY_CONNECTOR = $safetyConnector
$env:PSYCHE_N8N_DISPATCH_CONNECTOR = $dispatchConnector
$env:PSYCHE_N8N_RETRIEVAL_CONNECTOR = $retrievalConnector
$env:PSYCHE_N8N_LIVE_SAFETY_CONNECTOR = $liveSafetyConnector
$env:PSYCHE_N8N_TEXTGENHUB = if ($AllowTextGenHub) { "1" } else { "0" }
$env:PSYCHE_N8N_TEXTGENHUB_UNATTENDED = if ($AllowTextGenHub -and $AllowTextGenHubUnattended) { "1" } else { "0" }
$env:PSYCHE_N8N_EVALUATION_CONNECTOR = $evaluationConnector
if ([string]::IsNullOrWhiteSpace($env:PSYCHE_N8N_MEMORY_STATE)) {
    $env:PSYCHE_N8N_MEMORY_STATE = Join-Path $env:LOCALAPPDATA 'PSYCHE\n8n-memory'
}
$env:N8N_EVENTBUS_LOGWRITER_LOGBASENAME = 'psycheMonitoringEvents'
$env:PSYCHE_N8N_LIVE = if ($AllowLive) { '1' } else { '0' }
$env:PSYCHE_N8N_DAILY_PROVIDER_PROBE = if ($AllowDailyProvider) { '1' } else { '0' }
$env:PSYCHE_N8N_DAILY_PROVIDER_UNATTENDED = if ($AllowDailyProvider) { '1' } else { '0' }
$env:PSYCHE_N8N_CI_FIXTURES = '0'
$env:PSYCHE_N8N_DAILY_AUTOMATION = if ($AllowDailyAutomation -or $AllowDailyProvider) { '1' } else { '0' }

# Check that the selected interpreter can run the exact connector. No provider calls.
& $python $connector --help | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Psyche connector preflight failed.' }
if ($AllowTextGenHub -or $AllowDailyProvider) {
    # Patched TextGenHub browser transport exposes this content-free exception
    # contract. Fail before enabling the native browser workflows on older builds.
    & $python -c "import inspect; from textgenhub.webui import chatgpt; from textgenhub.core.provider import BrowserRequestError; assert 'delete_chat' in inspect.signature(chatgpt.ask).parameters" 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'TextGenHub browser transport preflight failed. Install the supported patched build (TextGenHub PR #75) in the Psyche virtual environment.' }
}
Write-Host 'Psyche connector preflight passed. Starting private n8n instance.'
Write-Host "Live-provider host opt-in: $env:PSYCHE_N8N_LIVE"
Write-Host "Open http://127.0.0.1:$port for the n8n editor. The owner LLMOps / FinOps dashboard is https://leweex95.github.io/psyche-monitoring/."
$scheduler = $null
if ($AllowDailyAutomation -or $AllowDailyProvider) {
    $schedulerArgs = @('-m','integrations.n8n.connectors.monitoring_daily_scheduler','--port',"$port",'--watch')
    if (-not $AllowDailyAutomation) { $schedulerArgs += '--provider-only' }
    $scheduler = Start-Process -FilePath $python -ArgumentList $schedulerArgs -WorkingDirectory $repo -WindowStyle Hidden -PassThru
}
Push-Location -LiteralPath $repo
try {
    & $n8n.Source start
    exit $LASTEXITCODE
} finally {
    if ($scheduler -and !$scheduler.HasExited) { Stop-Process -Id $scheduler.Id -ErrorAction SilentlyContinue }
    Pop-Location
}
