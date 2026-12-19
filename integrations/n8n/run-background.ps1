$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).ProviderPath
$folder = if ($env:N8N_USER_FOLDER) { $env:N8N_USER_FOLDER } else { $env:USERPROFILE }
$logDir = Join-Path $folder '.n8n'
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$log = Join-Path $logDir 'psyche-n8n-background.log'
$launcher = Join-Path $PSScriptRoot 'start.ps1'

try {
    & $launcher *>> $log
    exit $LASTEXITCODE
} catch {
    Add-Content -LiteralPath $log -Value "$(Get-Date -Format o) startup failed: $($_.Exception.Message)"
    exit 1
}
