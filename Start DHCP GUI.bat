@echo off
rem Double-click in File Explorer to open the Strata DHCP GUI on Windows.
rem Python packages live in %USERPROFILE%\StrataDHCP: outside OneDrive, and outside
rem AppData, where Microsoft Store Python silently redirects writes to a hidden folder.
setlocal
cd /d "%~dp0"
set "VENV=%USERPROFILE%\StrataDHCP\venv"

if exist "%VENV%\Scripts\pythonw.exe" goto run

echo First-time setup: installing Playwright into %VENV% ...
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (where python >nul 2>nul && set "PY=python")
if not defined PY (
  echo Python 3.10 or newer was not found. Install it from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" during setup, then run this again.
  pause
  exit /b 1
)
%PY% -c "import sys; sys.exit(sys.version_info < (3, 10))" || (
  echo Python 3.10 or newer is required. Install it from https://www.python.org/downloads/
  pause
  exit /b 1
)
%PY% -m venv "%VENV%"
if not exist "%VENV%\Scripts\python.exe" (
  echo Could not create the Python environment in %VENV%.
  goto failed
)
"%VENV%\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
goto run

:failed
echo Setup failed.
if exist "%VENV%" rmdir /s /q "%VENV%"
pause
exit /b 1

:run
start "" "%VENV%\Scripts\pythonw.exe" src\strata_dhcp_gui.py
