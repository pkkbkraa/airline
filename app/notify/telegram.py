"""Telegram bot 通知。

設定方式：在 .env 填上 TELEGRAM_BOT_TOKEN 與 TELEGRAM_CHAT_ID。
取得方式：
  - bot token：跟 @BotFather 對話 /newbot，依指示拿到 token
  - chat_id：把 bot 加入個人/群組對話、發任意訊息給 bot 後，
            開 https://api.telegram.org/bot<TOKEN>/getUpdates 找 chat.id
"""
from __future__ import annotations

import logging
from typing import Optional

import httpx

from app import config

logger = logging.getLogger(__name__)


def is_configured() -> bool:
    return bool(config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID)


async def send_message(text: str, *, parse_mode: str = "HTML") -> bool:
    """送純文字訊息給設定好的 chat。失敗只記 log，不 raise。

    回傳 True 表示送出成功（200），False 表示失敗或未設定。
    """
    if not is_configured():
        logger.debug("Telegram 未設定，跳過通知")
        return False

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": config.TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": True,
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.post(url, json=payload)
        if r.status_code == 200:
            return True
        logger.warning("Telegram 送出失敗 status=%s body=%s", r.status_code, r.text[:200])
        return False
    except Exception as e:
        logger.warning("Telegram 送出例外：%s", e)
        return False


def _esc(s: Optional[str]) -> str:
    """HTML escape；給 parse_mode=HTML 用。"""
    if s is None:
        return ""
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


async def notify_payment_ready(
    *,
    job_id: int,
    customer_name: str,
    route: str,
    booked_date: str,
    provider_display: str,
    dep_time: Optional[str] = None,
    fare_label: Optional[str] = None,
    amount: Optional[str] = None,
    currency: Optional[str] = None,
) -> bool:
    """付款頁就緒通知。"""
    lines = [
        f"💳 <b>付款待操作</b>",
        "",
        f"任務 #{job_id}　{_esc(customer_name)}",
        f"航線：{_esc(route)}",
        f"日期：{_esc(booked_date)}",
        f"航空：{_esc(provider_display)}",
    ]
    if dep_time:
        lines.append(f"起飛時間：{_esc(dep_time)}")
    if fare_label:
        lines.append(f"票種：{_esc(fare_label)}")
    if amount:
        # 顯示時去掉沒意義的 .00：'2300.00' → '2300'
        amt_display = amount
        if amt_display.endswith(".00"):
            amt_display = amt_display[:-3]
        prefix = f"{currency} " if currency and currency != "TWD" else ""
        lines.append(f"金額：{prefix}{_esc(amt_display)}")
    return await send_message("\n".join(lines))
