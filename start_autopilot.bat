@echo off
echo ========================================
echo    HyperRelay T9.0 Autopilot Launcher
echo    Server + Watchdog (Side-by-Side)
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

echo ERROR: Python not found!
pause
exit /b 1

:found_python
echo Using: %PYTHON_CMD%
echo.

echo [1/3] Starting HyperRelay server...
start "HyperRelay Server" cmd /k "%PYTHON_CMD% server.py"
echo Server launched in separate window.
echo.

echo [2/3] Waiting 10 seconds for server to initialize...
timeout /t 10 /nobreak >nul
echo.

echo [3/3] Starting Watchdog...
echo ========================================
echo   WATCHDOG ACTIVE
echo   Monitoring: http://localhost:8080/api/health
echo   Press Ctrl+C to stop watchdog
echo ========================================
echo.

"%PYTHON_CMD%" watchdog.py

echo.
echo Watchdog stopped.
pause
