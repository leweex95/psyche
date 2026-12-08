@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Psyche environment not installed. Run the existing private workspace setup first.
  exit /b 1
)
".venv\Scripts\python.exe" -m evals.m5_acceptance --live %*
exit /b %ERRORLEVEL%
