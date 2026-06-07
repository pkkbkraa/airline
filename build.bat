@echo off
:: Alrline build script
:: 把 launcher 打包成單檔 dist\airline.exe
setlocal

cd /d "%~dp0"

echo ============================================
echo  Alrline - Build airline.exe
echo ============================================
echo.

:: --- 1. 檢查 .venv ---
if not exist .venv\Scripts\python.exe (
    echo [ERROR] .venv not found. Please run install.bat first.
    pause
    exit /b 1
)

:: --- 2. 檢查 deploy_key ---
if not exist deploy_key (
    echo [ERROR] deploy_key not found in project root.
    echo         打包前請先把 deploy_key 放在這個資料夾。
    pause
    exit /b 1
)

:: --- 3. 啟用 venv ---
call .venv\Scripts\activate.bat

:: --- 4. 確認 PyInstaller 有裝 ---
python -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    echo [build] PyInstaller not installed, installing ...
    python -m pip install pyinstaller
    if errorlevel 1 (
        echo [ERROR] pip install pyinstaller failed.
        pause
        exit /b 1
    )
)

:: --- 5. 跑 build ---
echo.
python tools\build_launcher.py
set BUILD_RC=%errorlevel%
echo.

if %BUILD_RC% neq 0 (
    echo [ERROR] Build failed (exit=%BUILD_RC%).
    pause
    exit /b %BUILD_RC%
)

if not exist dist\airline.exe (
    echo [ERROR] Build finished but dist\airline.exe not found.
    pause
    exit /b 1
)

echo ============================================
echo  Build OK
echo ============================================
echo.
echo Output: %CD%\dist\airline.exe
echo.
echo 派發給使用者時：把 dist\airline.exe 連同整個專案資料夾
echo （含 .venv、install.bat 等）一起給對方即可。
echo.
pause
exit /b 0
