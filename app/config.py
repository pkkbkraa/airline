"""全域設定與路徑。"""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
JOBS_DIR = DATA_DIR / "jobs"
SCREENSHOTS_DIR = DATA_DIR / "screenshots"
CAPTCHA_DIR = DATA_DIR / "captcha_samples"

for d in (JOBS_DIR, SCREENSHOTS_DIR, CAPTCHA_DIR):
    d.mkdir(parents=True, exist_ok=True)

# 從 .env 讀環境變數（可選）
load_dotenv(ROOT / ".env", override=False)

URL_SEARCH = "https://www.uniair.com.tw/rwd/B2C/booking/ubk_search.aspx"

# Playwright 設定
HEADLESS = os.getenv("HEADLESS", "false").lower() in ("1", "true", "yes")
SLOW_MO_MS = 120
VIEWPORT = {"width": 1280, "height": 900}
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/129.0.0.0 Safari/537.36"
)

# 通知 / web 設定
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
BASE_URL = os.getenv("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
