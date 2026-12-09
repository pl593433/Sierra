@echo off
title Sierra AI Assistant - First Time Setup
cd /d "%~dp0"
echo ==============================================
echo      Sierra AI Assistant - One-Time Setup
echo ==============================================
echo.

if not exist "venv\Scripts\python.exe" (
    echo [1/3] Creating Python virtual environment...
    where py >nul 2>&1
    if %ERRORLEVEL% EQU 0 (
        py -3.12 -m venv venv 2>nul || py -3.11 -m venv venv 2>nul || py -3 -m venv venv
    ) else (
        python -m venv venv
    )
    if not exist "venv\Scripts\python.exe" (
        echo.
        echo ERROR: Python 3.11 - 3.13 not found!
        echo Please install Python 3.11 or 3.12 from https://www.python.org/downloads/
        echo Make sure to check "Add Python to PATH" during installation.
        pause
        exit /b 1
    )
) else (
    echo [1/3] Virtual environment already exists.
)

echo.
echo [2/3] Updating pip...
"%~dp0venv\Scripts\python.exe" -m pip install --upgrade pip

echo.
echo [3/3] Running setup.py (installing requirements and Playwright)...
"%~dp0venv\Scripts\python.exe" setup.py
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo Setup encountered an error. Check the messages above.
    pause
    exit /b 1
)

echo.
echo ==============================================
echo   Setup Complete! Starting Sierra...
echo ==============================================
echo Next time, just double-click Start_Sierra.bat
echo.
"%~dp0venv\Scripts\python.exe" main.py
pause