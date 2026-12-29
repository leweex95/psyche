[CmdletBinding()]
param([switch]$Remove, [string]$MonitoringRepo)
$ErrorActionPreference = 'Stop'
$taskName = 'Psyche Monitoring'
if ($Remove) {
    $task = Get-ScheduledTask -TaskPath '\' -TaskName $taskName -ErrorAction SilentlyContinue
    if ($task) {
        Stop-ScheduledTask -TaskPath '\' -TaskName $taskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskPath '\' -TaskName $taskName -Confirm:$false
    }
    Write-Host 'Monitoring automatic startup removed. The n8n task is unchanged.'
    exit 0
}
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).ProviderPath
if (-not $MonitoringRepo) { $MonitoringRepo = Join-Path (Split-Path -Parent $repo) 'psyche-monitoring' }
$frontend = (Resolve-Path -LiteralPath $MonitoringRepo).ProviderPath
$launcher = Join-Path $PSScriptRoot 'start-monitoring-bg.ps1'
foreach ($file in @($launcher, (Join-Path $repo '.venv\Scripts\python.exe'), (Join-Path $frontend 'dist\index.html'))) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Required file missing: $file" }
}
if (-not (Get-Command npm.cmd -ErrorAction SilentlyContinue) -or -not (Get-Command n8n.cmd -ErrorAction SilentlyContinue)) {
    throw 'npm.cmd and n8n.cmd must be available on this Windows account PATH.'
}
# Preserve an existing n8n task, including its owner-selected permissions.
$n8nTask = Get-ScheduledTask -TaskPath '\' -TaskName 'Psyche n8n' -ErrorAction SilentlyContinue
if ($n8nTask -and $n8nTask.State -eq 'Disabled') { throw 'Psyche n8n task is disabled. Review it before enabling startup.' }
if (-not $n8nTask) {
    & (Join-Path $PSScriptRoot 'autostart.ps1') -RegisterOnly
}
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$powershell = (Get-Command powershell.exe -ErrorAction Stop).Source
$arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$launcher`" -MonitoringRepo `"$frontend`""
$action = New-ScheduledTaskAction -Execute $powershell -Argument $arguments -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskPath '\' -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Description 'Supervises the local Psyche monitoring API for this Windows account.' -Force | Out-Null
$listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
if (5678 -notin $listeners.Port) { Start-ScheduledTask -TaskPath '\' -TaskName 'Psyche n8n' }
if (8765 -notin $listeners.Port) {
    Start-ScheduledTask -TaskPath '\' -TaskName $taskName
    Write-Host 'Monitoring startup requested. The dashboard reconnects when n8n is ready.'
} else {
    Write-Host 'Port 8765 is already in use. Stop the manually started monitor before starting the scheduled task, or sign out and back in.'
}
Write-Host 'Monitoring registered for this Windows account at sign-in. No live-provider permissions were added.'
