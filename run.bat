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

:: ============================================
:: Git auto-update (best effort; skip on any failure)
:: ============================================
where git >nul 2>nul
if errorlevel 1 (
    echo [Update] git not installed, skip auto update.
    goto SKIP_GIT
)
if not exist .git (
    echo [Update] not a git repo, skip auto update.
    goto SKIP_GIT
)

echo [Update] checking remote ...
:: 沒網路時讓 git 8 秒內 fail 而不是無限等
set GIT_HTTP_LOW_SPEED_LIMIT=1000
set GIT_HTTP_LOW_SPEED_TIME=8

:: Deploy key：若專案根目錄有 deploy_key 就用它做 SSH 認證（不必 GitHub 帳密）
if exist "%~dp0deploy_key" (
    set "GIT_SSH_COMMAND=ssh -i \"%~dp0deploy_key\" -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=\"%~dp0.known_hosts\""
)

git fetch --quiet 2>nul
if errorlevel 1 (
    echo [Update] fetch failed, continue with current version.
    goto SKIP_GIT
)

set "LOCAL_REV="
set "REMOTE_REV="
for /f "delims=" %%h in ('git rev-parse HEAD 2^>nul') do set "LOCAL_REV=%%h"
for /f "delims=" %%h in ('git rev-parse @{u} 2^>nul') do set "REMOTE_REV=%%h"

if "%LOCAL_REV%"=="" goto SKIP_GIT
if "%REMOTE_REV%"=="" (
    echo [Update] no upstream branch, skip.
    goto SKIP_GIT
)
if "%LOCAL_REV%"=="%REMOTE_REV%" (
    echo [Update] already up to date.
    goto SKIP_GIT
)

echo [Update] new version found, pulling ...
git pull --ff-only
if errorlevel 1 (
    echo.
    echo [Update] git pull failed.
    echo         Possible reasons: dirty working tree / merge conflict / network.
    echo         Continuing with current local version.
    echo.
    goto SKIP_GIT
)

:: 看哪些檔案被改了；requirements.txt 變了才重跑 install
git diff --name-only %LOCAL_REV% HEAD | findstr /b /c:"requirements.txt" >nul
if errorlevel 1 (
    echo [Update] code updated, no dependency change.
) else (
    echo [Update] requirements.txt changed, re-running install ...
    call install.bat /silent
    if errorlevel 1 (
        echo.
        echo [Update] dependency install reported errors. Check messages above.
        pause
    )
)

:SKIP_GIT
:: ============================================
:: 啟動 FastAPI
:: ============================================
call .venv\Scripts\activate.bat
set PYTHONIOENCODING=utf-8

:: Background: open browser after 3 seconds
start "" /b cmd /c "timeout /t 3 /nobreak > nul && start http://127.0.0.1:8000"

echo ============================================
echo  Alrline starting... (Ctrl+C to stop)
echo ============================================
echo.

python -m app.cli web
