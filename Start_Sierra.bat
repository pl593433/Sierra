@echo off
title Sierra AI Assistant
cd /d "%~dp0"
echo ==============================================
echo           Starting Sierra Desktop Assistant
echo ==============================================
echo.
"%~dp0venv\Scripts\python.exe" main.py
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo An error occurred. Press any key to exit.
    pause
)
