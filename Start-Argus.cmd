@echo off
rem ARGUS launcher. Creates a private Python environment in this folder on first run, then starts the
rem local service and opens the app in your browser. Nothing is installed outside this folder.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3.12 -m venv .venv || py -3.11 -m venv .venv || goto fail
)
if not exist ".venv\ready-0.2" (
  echo Installing ARGUS dependencies into this folder. Internet is needed for this first setup only.
  .venv\Scripts\python -m pip install --disable-pip-version-check -r service\requirements.txt || goto fail
  echo ok > .venv\ready-0.2
)
if not exist "ui\dist\index.html" (
  echo The interface files are missing ^(ui\dist^). Run scripts\Setup.ps1 to build them.
  goto fail
)
set "PYTHONPATH=%~dp0service"
.venv\Scripts\python -m argus %*
if errorlevel 1 goto fail
exit /b 0
:fail
echo.
echo ARGUS could not start. See docs\TROUBLESHOOTING.md.
echo Most common cause: 64-bit Python 3.12 or 3.11 with the Windows "py" launcher is not installed.
pause
exit /b 1
