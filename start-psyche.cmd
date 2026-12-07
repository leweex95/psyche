@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" scripts\start_web.py %*
  goto finish
)
py -3.13 -c "import sys" >nul 2>nul
if not errorlevel 1 (
  py -3.13 scripts\start_web.py %*
  goto finish
)
py -3.12 -c "import sys" >nul 2>nul
if not errorlevel 1 (
  py -3.12 scripts\start_web.py %*
  goto finish
)
python -c "import sys; sys.exit(sys.version_info[:2] not in [(3,12),(3,13)])" >nul 2>nul
if not errorlevel 1 (
  python scripts\start_web.py %*
  goto finish
)
echo Install Python 3.12 or 3.13 from python.org, then run this launcher again.
exit /b 1
:finish
set "PSYCHE_EXIT=%ERRORLEVEL%"
if not "%PSYCHE_EXIT%"=="0" pause
exit /b %PSYCHE_EXIT%
