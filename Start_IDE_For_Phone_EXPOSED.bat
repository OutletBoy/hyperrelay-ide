@echo off
title *** EXPOSED ON YOUR WIFI *** HyperRelay IDE - anyone on your wifi can use it

echo ================================================================
echo    HyperRelay IDE  --  PHONE MODE (EXPOSED TO YOUR WIFI)
echo ================================================================
echo.
echo   Anyone on your wifi can use your IDE, your keys and your files.
echo   Your wifi -- and, if Tailscale is running on this PC, your own phone from anywhere. Never the open internet.
echo.
echo   The key your phone needs is printed below once the server has
echo   finished starting. It stays the same until you press Make a new key
echo   in the IDE, so your phone can bookmark it once.
echo.
echo   Leave this window open while you use the IDE. The warning stays
echo   in its title bar, and it repeats here every few minutes.
echo.
echo   You did not have to open this window: Phone mode in the IDE
echo   toolbar turns the same thing on and off without a restart.
echo.
echo   For this machine only, close this and run restart_server.bat.
echo ================================================================
echo.

:: --- Detect Python command (same probe the local launcher uses) ---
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
echo       workers keep running. Anything else on that port is left
echo       alone, and this window stops instead.
:: The same helper restart_server.bat calls, so the two cannot drift.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\ide-restart\stop_ide.ps1" -Port 8080
if errorlevel 1 goto :port_held
goto :port_free

:port_held
echo.
echo   The IDE was NOT started, because port 8080 is not free.
echo.
pause
exit /b 1

:port_free
echo Port 8080 is free.
echo.
echo [2/2] Starting the IDE on every interface now.
echo       Closing this window at any time takes it off your wifi.
echo.
:: No fixed wait here: the IDE starts at once and opens your browser itself
:: the moment it is listening (tests/test_fastboot_launcher_start.py).

:: Parallel-tool batch observability, same as the local launcher.
set HYPERRELAY_PARALLEL_TOOL_LOG=1

"%PYTHON_CMD%" server.py --host 0.0.0.0

echo.
echo ================================================================
echo   IDE stopped. It is off your wifi again.
echo ================================================================
pause
