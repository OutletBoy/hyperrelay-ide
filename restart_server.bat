@echo off
title HyperRelay IDE - LOCAL (this machine only)
echo ========================================
echo    HyperRelay IDE  --  LOCAL
echo    This machine only. Nothing on your wifi
echo    can reach it.
echo.
echo    To use the IDE from your phone, close this
echo    and run Start_IDE_For_Phone_EXPOSED.bat
echo    instead.
echo ========================================
echo.

:: --- Detect Python command ---
set PYTHON_CMD=
for %%C in (py python python3) do (
    for /f "delims=" %%P in ('where %%C 2^>nul') do (
        echo %%P | findstr /I /C:"\WindowsApps\" >nul
        if errorlevel 1 (
            set "PYTHON_CMD=%%P"
            goto :found_python
        )
    )
)

echo.
echo ERROR: Python not found! Please install Python 3.10+ and add it to PATH.
echo Download: https://www.python.org/downloads/
echo Make sure to check "Add Python to PATH" during installation.
echo.
pause
exit /b 1

:found_python
echo Using: %PYTHON_CMD%
echo.

echo [1/2] Stopping the IDE server if it is already running...
echo       Only the IDE on port 8080 is stopped. The loop and its
echo       workers keep running.
:: The rule (LISTENING on local 8080 AND running server.py, nothing else)
:: lives in one helper the phone launcher calls too, so the two cannot drift.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\ide-restart\stop_ide.ps1" -Port 8080
if errorlevel 1 goto :port_held
echo.

echo [2/2] Starting fresh Hyper-Relay server...
echo.
echo ========================================
echo   SERVER STARTED - LOCAL ONLY
echo   URL: http://127.0.0.1:8080
echo   Nothing on your wifi can reach this.
echo   Press Ctrl+C to stop
echo ========================================
echo.

:: Browser auto-open is handled by server.py, the moment it is listening.
:: No bat-level open and no fixed wait (T1.0-D: a guessed 4s wait opened the
:: browser before the server was up and showed "Unable to connect").

:: Parallel-tool batch observability (2026-07-04): prints one line when a
:: multi-tool batch starts + one with wall-vs-serial-sum timing when it
:: completes. Set to 0 (or delete) to silence.
set HYPERRELAY_PARALLEL_TOOL_LOG=1

"%PYTHON_CMD%" server.py --host 127.0.0.1

echo.
echo Server stopped.
pause
exit /b 0

:port_held
echo.
echo   The IDE was NOT started, because port 8080 is not free.
echo.
pause
exit /b 1
