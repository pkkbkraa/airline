@echo off
:: Alrline launcher
:: Starts FastAPI server + opens browser automatically
setlocal

cd /d "%~dp0"

if not exist .venv (
    echo [ERROR] .venv not found. Please run install.bat first.
    pause
    exit /b 1
)

call .venv\Scripts\activate.bat
set PYTHONIOENCODING=utf-8

:: Background: open browser after 3 seconds
start "" /b cmd /c "timeout /t 3 /nobreak > nul && start http://127.0.0.1:8000"

echo ============================================
echo  Alrline starting... (Ctrl+C to stop)
echo ============================================
echo.

python -m app.cli web
