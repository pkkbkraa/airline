@echo off
:: Remove virtual environment (keeps source code and data)
setlocal

cd /d "%~dp0"

echo About to delete .venv (source code, data, .env will be kept).
set /p ANS=Confirm? (y/N)
if /i not "%ANS%"=="y" (
    echo Cancelled
    pause
    exit /b 0
)

if exist .venv (
    rmdir /s /q .venv
    echo .venv removed
) else (
    echo .venv does not exist
)

pause
