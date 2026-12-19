[CmdletBinding()]
param([switch]$Remove)
$ErrorActionPreference = 'Stop'

$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).ProviderPath
$taskName = 'Psyche n8n'
$powershell = (Get-Command powershell.exe -ErrorAction Stop).Source
$runner = Join-Path $PSScriptRoot 'run-background.ps1'
$launcher = Join-Path $PSScriptRoot 'start.ps1'

if ($Remove) {
    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($task) {
        Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    }
    Write-Host 'Psyche n8n automatic startup removed.'
    exit 0
}

foreach ($file in @($runner, $launcher, (Join-Path $repo '.venv\Scripts\python.exe'))) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Required file missing: $file" }
}
if (-not (Get-Command n8n.cmd -ErrorAction SilentlyContinue)) {
    throw 'n8n.cmd is not on this Windows account PATH. Install n8n globally, then reopen PowerShell and retry.'
}

$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$quotedRunner = '"' + $runner + '"'
$arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File $quotedRunner"
$action = New-ScheduledTaskAction -Execute $powershell -Argument $arguments -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings -Description 'Runs Psyche n8n in the background for the local monitoring dashboard.' -Force | Out-Null

# Make the service available now, without starting a duplicate if n8n is already healthy.
$port = 5678
$running = $false
try {
    $response = Invoke-WebRequest -Uri "http://127.0.0.1:$port/healthz/readiness" -TimeoutSec 2 -UseBasicParsing
    $running = $response.StatusCode -eq 200
} catch { }
if (-not $running) {
    Start-ScheduledTask -TaskName $taskName
    Write-Host 'Psyche n8n background startup is registered and starting now.'
} else {
    Write-Host 'Psyche n8n is already running. Background startup is registered for future sign-ins.'
}
Write-Host 'It starts at Windows sign-in, stays running after PowerShell closes, and restarts after failures.'
Write-Host 'Log: ' (Join-Path $(if ($env:N8N_USER_FOLDER) { $env:N8N_USER_FOLDER } else { $env:USERPROFILE }) '.n8n\psyche-n8n-background.log')
