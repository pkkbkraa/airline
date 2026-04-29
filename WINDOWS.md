# Alrline 代訂系統 — Windows 安裝指南

## 系統需求

- Windows 10 / 11
- 約 800MB 磁碟空間（含 Python 套件與 Chromium 瀏覽器）
- 網路連線（首次安裝時下載套件 + 瀏覽器）

## 安裝步驟

### 1. 安裝 Python 3.12

到 <https://www.python.org/downloads/> 下載 Python 3.12（或更新版）的 Windows 安裝檔。

> ⚠️ **安裝時務必勾選** ☑ **「Add Python to PATH」**，否則之後 .bat 腳本會找不到 python。

### 2. 把整個 alrline 專案資料夾複製到 Windows

例如解壓到 `C:\alrline\`。

### 3. 執行安裝腳本

打開檔案總管，進到 `C:\alrline\`，**雙擊 `install.bat`**。

腳本會自動：
- 建立 `.venv` 虛擬環境
- `pip install -r requirements.txt`
- 下載 Chromium 瀏覽器（首次約 150 MB）
- 從 `.env.example` 複製出 `.env`

完成後按任意鍵關閉視窗。

### 4. 設定 Telegram 通知（選用）

用記事本打開專案根目錄的 `.env`，填入：

```
TELEGRAM_BOT_TOKEN=（@BotFather 給的 bot token）
TELEGRAM_CHAT_ID=（你的 chat id）
```

不填也能正常使用，只是不會收到「付款待操作」通知。

### 5. 啟動

雙擊 `run.bat`，會：
- 啟動 FastAPI server（停服務按 `Ctrl+C`）
- 3 秒後自動用預設瀏覽器開 <http://127.0.0.1:8000>

## 日常使用

每次要用就雙擊 `run.bat` 即可。要停止就在黑色終端機視窗按 `Ctrl+C`。

## 升級程式

替換掉專案資料夾的程式碼後，重新跑一次 `install.bat`（會跳過已存在的 venv，只更新套件）。如果套件版本有大改變，可以先跑 `uninstall.bat` 再 `install.bat` 全新建立。

## 排錯

### 「找不到 python 指令」
Python 沒裝，或安裝時沒勾「Add Python to PATH」。重裝 Python 並勾選該選項。

### 「套件安裝失敗」
通常是網路問題。重新跑 `install.bat`。
若要手動裝：
```
cd C:\alrline
.venv\Scripts\activate.bat
pip install -r requirements.txt
```

### Chromium 下載失敗
公司防火牆可能擋了 playwright.azureedge.net。設定 proxy 後重跑：
```
set HTTPS_PROXY=http://your-proxy:port
.venv\Scripts\activate.bat
python -m playwright install chromium
```

### 啟動後瀏覽器沒自動開
手動到瀏覽器輸入 <http://127.0.0.1:8000> 即可。

### 想開放給區網其他電腦連
編輯 `run.bat`，把最後一行改成：
```
python -m app.cli web --host 0.0.0.0
```
然後其他電腦用 `http://<這台機器的 IP>:8000` 連。

### 多個瀏覽器同時開的時候很亂
可以調 `app/config.py` 的 `HEADLESS = True`（或在 `.env` 加 `HEADLESS=true`），讓瀏覽器不顯示視窗（背景跑）。但付款頁需要人工操作就不能用 headless。

## 資料保存位置

- 任務 DB：`data/app.db`（SQLite，可備份）
- 截圖：`data/screenshots/`
- 設定：`.env`
