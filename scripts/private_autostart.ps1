param([switch]$Disable)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$taskName = 'Psyche Private Workspace'
if ($Disable) {
    if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    }
    Write-Host 'Automatic startup removed.'
    exit 0
}
$python = Join-Path $root '.venv\Scripts\pythonw.exe'
$bridge = Join-Path $env:LOCALAPPDATA 'Psyche\bridge.dpapi'
$workspace = Join-Path $env:LOCALAPPDATA 'Psyche\workspace.dpapi'
if (!(Test-Path -LiteralPath $python) -or !(Test-Path -LiteralPath $bridge) -or !(Test-Path -LiteralPath $workspace)) {
    throw 'Complete the one-time private workspace setup first.'
}
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $python -Argument '-m psyche.cli bridge --no-browser' -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Write-Host 'Automatic startup registered and start requested. The bridge will reconnect on Windows sign-in.'
Write-Host 'Verify Connected on the private website. If another bridge is running, stop it first.'
