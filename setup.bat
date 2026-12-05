@echo off
setlocal enabledelayedexpansion
echo.
echo  ================================================================
echo       HyperRelay - First-Time Setup
echo  ================================================================
echo.

:: ── Step 1: Detect Python ──────────────────────────────────────
echo  [1/5] Checking for Python...

set PYTHON_CMD=
for %%C in (py python python3) do (
    for /f "delims=" %%P in ('where %%C 2^>nul') do (
        echo %%P | findstr /I /C:"\WindowsApps\" >nul
        if errorlevel 1 (
            set "PYTHON_CMD=%%P"
            goto :check_version
        )
    )
)

echo.
echo  ERROR: Python not found!
echo.
echo  HyperRelay requires Python 3.10 or higher.
echo  Download it from: https://www.python.org/downloads/
echo.
echo  IMPORTANT: During installation, check the box that says:
echo  "Add Python to PATH"
echo.
echo  After installing Python, run this setup script again.
echo.
pause
exit /b 1

:check_version
:: Extract major.minor version
for /f "tokens=2 delims= " %%v in ('"%PYTHON_CMD%" -V 2^>^&1') do set PY_VERSION=%%v
for /f "tokens=1,2 delims=." %%a in ("%PY_VERSION%") do (
    set PY_MAJOR=%%a
    set PY_MINOR=%%b
)

if !PY_MAJOR! LSS 3 (
    echo  ERROR: Python !PY_MAJOR!.!PY_MINOR! detected. Python 3.10+ required.
    echo  Download: https://www.python.org/downloads/
    pause
    exit /b 1
)
if !PY_MAJOR! EQU 3 if !PY_MINOR! LSS 10 (
    echo  ERROR: Python 3.!PY_MINOR! detected. Python 3.10+ required.
    echo  Download: https://www.python.org/downloads/
    pause
    exit /b 1
)

echo  Found: %PYTHON_CMD% (Python !PY_MAJOR!.!PY_MINOR!) - OK
echo.

:: ── Step 2: Install Dependencies ───────────────────────────────
echo  [2/5] Installing dependencies...
echo.

"%PYTHON_CMD%" -m pip install --upgrade pip >nul 2>&1
"%PYTHON_CMD%" -m pip install -r requirements.txt

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo  ERROR: Dependency installation failed.
    echo  Check the output above for details.
    echo.
    pause
    exit /b 1
)

echo.
echo  All dependencies installed successfully.
echo.

:: ── Step 3: Create Config Files ────────────────────────────────
echo  [3/5] Setting up configuration...

if not exist "relay" mkdir relay

if not exist "relay\config.json" (
    if exist "relay\config.example.json" (
        copy "relay\config.example.json" "relay\config.json" >nul
        echo  Created relay\config.json from template.
    ) else (
        echo  WARNING: relay\config.example.json not found. Skipping config setup.
    )
) else (
    echo  relay\config.json already exists - skipping.
)

if not exist "relay\roster.json" (
    if exist "relay\roster.example.json" (
        copy "relay\roster.example.json" "relay\roster.json" >nul
        echo  Created relay\roster.json from template.
    ) else (
        echo  WARNING: relay\roster.example.json not found. Skipping roster setup.
    )
) else (
    echo  relay\roster.json already exists - skipping.
)
echo.

:: ── Step 4: Create Data Directories ────────────────────────────
echo  [4/5] Creating data directories...

if not exist "relay\chats" mkdir relay\chats
if not exist "relay\sessions" mkdir relay\sessions
if not exist ".pinpals" mkdir .pinpals

echo  Data directories ready.
echo.

:: ── Step 5: Verify Installation ────────────────────────────────
echo  [5/5] Verifying installation...

"%PYTHON_CMD%" -c "import pydantic; import yaml; import openai; import httpx; import diff_match_patch; import anthropic; import claude_agent_sdk; print('  All core packages verified.')" 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo  WARNING: Some packages may not have installed correctly.
    echo  Try running: "%PYTHON_CMD%" -m pip install -r requirements.txt
) else (
    echo  All core packages verified.
)

echo.
echo  ================================================================
echo       Setup Complete!
echo  ================================================================
echo.
echo  NEXT STEPS:
echo.
echo  1. Add your API key to relay\config.json
echo     Open the file and find the provider you want to use
echo     (e.g., "google", "openai", "anthropic")
echo     Set "enabled": true and paste your API key.
echo.
echo  2. Start the server:
echo     Double-click restart_server.bat  (recommended)
echo     -or-
echo     Run: "%PYTHON_CMD%" server.py
echo.
echo  3. Open http://localhost:8080 in your browser
echo.
echo  ================================================================
echo.
pause
