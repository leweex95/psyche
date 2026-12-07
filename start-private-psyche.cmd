@echo off
call "%~dp0start-psyche.cmd" --bridge %*
exit /b %ERRORLEVEL%
