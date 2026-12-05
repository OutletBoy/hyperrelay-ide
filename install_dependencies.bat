@echo off
echo ========================================
echo   HyperRelay Dependency Installer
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

echo Installing all dependencies from requirements.txt...
"%PYTHON_CMD%" -m pip install -r requirements.txt

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo ERROR: Installation failed. Please check the output above.
    echo.
    pause
    exit /b 1
)

echo.
echo ========================================
echo   Installation Complete!
echo ========================================
echo.
echo All dependencies installed. Run start_relay.bat to start the server.
echo.
pause
