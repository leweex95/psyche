@echo off
powershell.exe -NoProfile -File "%~dp0scripts\private_autostart.ps1" %*
exit /b %ERRORLEVEL%
