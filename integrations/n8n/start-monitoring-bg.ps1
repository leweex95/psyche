$ErrorActionPreference = 'Stop'
$repo = 'C:\Users\csibi\Desktop\psyche'
$frontendDist = 'C:\Users\csibi\Desktop\psyche-monitoring\dist'
$python = Join-Path $repo '.venv\Scripts\python.exe'
$npmRoot = (& npm.cmd root -g).Trim()
$n8nCli = Join-Path $npmRoot 'n8n\bin\n8n'
$eventLog = Join-Path $env:USERPROFILE '.n8n\psycheMonitoringEvents.log'

# Wait up to 120s for the Psyche n8n logon task to become ready
$deadline = [DateTime]::UtcNow.AddSeconds(120)
while ([DateTime]::UtcNow -lt $deadline) {
    try {
        $health = Invoke-RestMethod -Uri 'http://127.0.0.1:5678/healthz' -TimeoutSec 2 -MaximumRedirection 0 -UseBasicParsing
        if ($health.status -eq 'ok') { break }
    } catch { }
    Start-Sleep -Seconds 2
}

Set-Location -LiteralPath $repo
& $python -m integrations.n8n.connectors.monitoring_local `
    --dist $frontendDist `
    --n8n-cli $n8nCli `
    --direct `
    --n8n-port 5678 `
    --event-log $eventLog
