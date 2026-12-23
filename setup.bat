@echo off
rem Notetaker setup: double-click once after downloading. Safe to run again
rem (for example after an update, or if something went wrong the first time).
setlocal
cd /d "%~dp0"
title Notetaker setup
echo.
echo  ================================================
echo   Notetaker setup
echo   This takes about 10-15 minutes (mostly downloading).
echo  ================================================
echo.

rem ---- 1. Python 3.12 (newer versions don't work with the voice-recognition part)
set "PY="
py -3.12 -c "import sys" >nul 2>&1 && set "PY=py -3.12"
if not defined PY python -c "import sys; raise SystemExit(sys.version_info[:2] != (3, 12))" >nul 2>&1 && set "PY=python"
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PY goto have_python

echo  Python 3.12 is needed but was not found on this computer.
where winget >nul 2>&1 || goto no_python
choice /c YN /m " Install Python 3.12 now"
if errorlevel 2 goto no_python
winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PY goto have_python
goto no_python

:have_python
echo  [1/4] Python 3.12 found.

rem ---- 2. Private Python folder for the app (.venv)
if exist ".venv\Scripts\python.exe" goto have_venv
echo  [2/4] Creating the app's Python folder...
%PY% -m venv .venv || goto failed
:have_venv

rem ---- 3. Everything the app needs (about 1-2 GB the first time)
echo  [3/4] Installing what the app needs. This is the long part...
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet --disable-pip-version-check
".venv\Scripts\python.exe" -m pip install -r requirements.txt --disable-pip-version-check || goto failed

rem ---- 4. Settings file and icons
echo  [4/4] Creating the Notetaker icons...
set "NEW_ENV="
if not exist ".env" (
  copy ".env.example" ".env" >nul
  set "NEW_ENV=1"
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0create_shortcuts.ps1"

echo.
echo  ================================================
echo   Done! There is now a Notetaker icon on your Desktop.
if defined NEW_ENV (
  echo.
  echo   Next: paste your three keys into the file that opens now,
  echo   save it, then start Notetaker from the Desktop icon.
  echo   How to get the keys: see GETTING_STARTED.md
  start "" notepad ".env"
)
echo  ================================================
echo.
pause
exit /b 0

:no_python
echo.
echo  Please install Python 3.12 from:
echo     https://www.python.org/downloads/release/python-31210/
echo  (choose "Windows installer (64-bit)" and tick "Add python.exe to PATH"),
echo  then double-click setup.bat again.
echo.
pause
exit /b 1

:failed
echo.
echo  Something went wrong (see the messages above).
echo  Check your internet connection and double-click setup.bat again;
echo  it continues where it stopped.
echo.
pause
exit /b 1
