@echo off
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0scripts\private_autostart.ps1" %*
exit /b %ERRORLEVEL%
