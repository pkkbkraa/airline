@echo off
:: Alrline Windows installer
:: Usage:
::   install.bat            interactive (pause on done / errors)
::   install.bat /silent    silent mode (no pause; called from run.bat after git pull)
setlocal enabledelayedexpansion

cd /d "%~dp0"

set "ALRLINE_SILENT="
if /i "%~1"=="/silent" set "ALRLINE_SILENT=1"
if /i "%~1"=="--silent" set "ALRLINE_SILENT=1"

if defined ALRLINE_SILENT (
    :: silent 模式由 run.bat 在 git pull 後觸發；強制重新安裝套件
    if exist .venv\.alrline_packages_v2 del /q .venv\.alrline_packages_v2 >nul 2>nul
)

echo ============================================
echo  Alrline - Windows Installer
echo ============================================
echo.
echo Project dir: %CD%
if defined ALRLINE_SILENT echo Mode: silent (auto-update from run.bat)
echo.

:: --- 1. Check / install Python ---
echo [1/5] Checking Python 3.12 ...
call :FIND_PYTHON
if not "!PY_LAUNCHER!"=="" goto PY_OK
echo   Python 3.12 not found. Attempting auto-install via winget...
echo   This may take a few minutes, please wait.
echo.
call :INSTALL_PYTHON
if errorlevel 1 goto NO_PYTHON
call :FIND_PYTHON
if "!PY_LAUNCHER!"=="" goto NO_PYTHON
:PY_OK
echo   Using launcher: !PY_LAUNCHER!
for /f "tokens=*" %%v in ('!PY_LAUNCHER! --version 2^>^&1') do echo   Version: %%v
echo.

:: --- 2. Create or reuse venv ---
echo [2/5] Preparing virtual environment .venv ...
if not exist .venv goto VENV_NEW
if not exist .venv\pyvenv.cfg goto VENV_BAD
if not exist .venv\Scripts\python.exe goto VENV_BAD
findstr /b /c:"version = 3.12" .venv\pyvenv.cfg >nul
if errorlevel 1 goto VENV_BAD
echo   Existing .venv is OK
goto VENV_VERIFY
:VENV_BAD
echo   Existing .venv is incomplete or wrong Python version, removing...
rmdir /s /q .venv
:VENV_NEW
echo   Creating new .venv with !PY_LAUNCHER! ...
!PY_LAUNCHER! -m venv .venv
if errorlevel 1 goto VENV_FAIL
:VENV_VERIFY
echo   .venv Python version:
.venv\Scripts\python.exe --version
echo.

:: --- 3. Install Python packages ---
echo [3/5] Installing Python packages ...
call .venv\Scripts\activate.bat
if exist .venv\.alrline_packages_v2 goto PIP_SKIP
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if errorlevel 1 goto PIP_FAIL
type nul > .venv\.alrline_packages_v2
goto PIP_DONE
:PIP_SKIP
echo   Already installed, skipping ^(delete .venv\.alrline_packages_v2 to force reinstall^)
:PIP_DONE
echo.

:: --- 4. Install Playwright Chromium ---
echo [4/5] Installing Chromium browser, about 150MB on first run ...
if exist .venv\.alrline_chromium goto PW_SKIP
python -m playwright install chromium
if errorlevel 1 goto PW_FAIL
type nul > .venv\.alrline_chromium
goto PW_DONE
:PW_SKIP
echo   Already installed, skipping ^(delete .venv\.alrline_chromium to force reinstall^)
:PW_DONE
echo.

:: --- 5. Init .env ---
echo [5/5] Initializing .env ...
if exist .env goto ENV_KEEP
if not exist .env.example goto ENV_NO_EXAMPLE
copy .env.example .env > nul
echo   Created .env from .env.example
echo   Open .env in Notepad and fill in:
echo     TELEGRAM_BOT_TOKEN=token from BotFather
echo     TELEGRAM_CHAT_ID=your chat id
echo   Leaving them blank still works, you just won't get notifications.
goto DONE
:ENV_KEEP
echo   .env already exists, kept as-is
goto DONE
:ENV_NO_EXAMPLE
echo   .env.example not found, skipping

:DONE
echo.
echo ============================================
echo  Install complete
echo ============================================
echo.
if defined ALRLINE_SILENT goto DONE_SILENT
echo To start the service: double-click run.bat
echo The browser will open http://127.0.0.1:8000 automatically.
echo.
pause
:DONE_SILENT
exit /b 0


:: ============================================
:: Subroutines
:: ============================================

:FIND_PYTHON
:: Sets PY_LAUNCHER to a working Python 3.12 launcher, or empty if none found.
:: Project requires Python 3.12 (some packages don't support 3.13 yet).
set "PY_LAUNCHER="

:: Try py launcher with explicit 3.12 (most reliable, ignores App Execution Aliases)
set "PY_VER="
for /f "tokens=*" %%v in ('py -3.12 --version 2^>nul') do set "PY_VER=%%v"
if not "!PY_VER!"=="" (
    set "PY_LAUNCHER=py -3.12"
    goto :EOF
)
goto :EOF


:INSTALL_PYTHON
:: Auto-install Python via winget (Windows 10 1809+ / Windows 11)
where winget >nul 2>nul
if errorlevel 1 (
    echo   winget is not available on this system.
    exit /b 1
)
winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
if errorlevel 1 (
    echo   winget install failed.
    exit /b 1
)
echo.
echo   Python installed.
exit /b 0


:: ============================================
:: Error labels
:: ============================================

:NO_PYTHON
echo.
echo [ERROR] Could not find or auto-install Python.
echo.
echo   Manual fix:
echo     1. Download Python 3.12+ from https://www.python.org/downloads/
echo     2. During install, CHECK "Add python.exe to PATH"
echo     3. Disable Microsoft Store python aliases:
echo          Settings -^> Apps -^> Advanced app settings -^> App execution aliases
echo          Turn OFF python.exe and python3.exe
echo     4. Close all cmd windows, open a new one, re-run install.bat
echo.
if not defined ALRLINE_SILENT pause
exit /b 1

:VENV_FAIL
echo [ERROR] Failed to create .venv
echo   Try manually:  !PY_LAUNCHER! -m venv .venv
if not defined ALRLINE_SILENT pause
exit /b 1

:PIP_FAIL
echo [ERROR] Package install failed. Check network, or run manually:
echo   .venv\Scripts\activate.bat
echo   pip install -r requirements.txt
if not defined ALRLINE_SILENT pause
exit /b 1

:PW_FAIL
echo [ERROR] Playwright Chromium download failed.
echo   Activate .venv later and run: python -m playwright install chromium
if not defined ALRLINE_SILENT pause
exit /b 1
