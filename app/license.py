"""授權驗證流程：啟動時讀 USER_CODE → 連 MySQL → 檢查狀態 + 期限。

任何失敗一律以 sys.exit(非 0) 退出，前端不會啟動。

驗證項目：
  - .env 必須要有 USER_CODE
  - DB_* 必須齊全（明文/加密皆可，由 app.secret 解密）
  - 連得上遠端 MySQL（5 秒 timeout）
  - alrline_licenses.user_code 存在
  - is_active = 1
  - expired_at NULL 或 > now (UTC)
"""
from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from app import remote_db

logger = logging.getLogger(__name__)


@dataclass
class LicenseInfo:
    user_code: str
    user_name: Optional[str]
    expired_at: Optional[datetime]


_VERIFIED: Optional[LicenseInfo] = None


def get_user_code() -> str:
    return (os.getenv("USER_CODE") or "").strip()


def verified() -> Optional[LicenseInfo]:
    """已驗證過的授權（worker 同步訂單時取 user_code 用）。"""
    return _VERIFIED


def _die(msg: str, code: int = 2) -> None:
    """印錯誤訊息 + 退出。run.bat 啟動的 console 會留住這段文字給使用者看。"""
    print("=" * 60, flush=True)
    print(" 啟動失敗：授權驗證未通過", flush=True)
    print("=" * 60, flush=True)
    print(f" 原因：{msg}", flush=True)
    print(" 請聯絡發行端確認授權與 .env 設定後再次啟動。", flush=True)
    print("=" * 60, flush=True)
    sys.exit(code)


def verify_or_exit() -> LicenseInfo:
    """主驗證入口。失敗直接 sys.exit。成功回傳 LicenseInfo（同 process idempotent）。"""
    global _VERIFIED
    if _VERIFIED is not None:
        return _VERIFIED

    user_code = get_user_code()
    if not user_code:
        _die("找不到 USER_CODE，請在 .env 中填入授權碼")

    # 1) DB 連線（解密 + 連線）
    try:
        remote_db.ping()
    except remote_db.RemoteDBConfigError as e:
        _die(f"DB 設定錯誤：{e}")
    except remote_db.RemoteDBConnectError as e:
        _die(f"無法連線到授權伺服器：{e}")
    except Exception as e:
        _die(f"DB 初始化未知錯誤：{e}")

    # 2) schema（MySQL 沒表的話就建；不影響驗證結果）
    try:
        remote_db.ensure_schema()
    except Exception as e:
        # 表建不起來通常代表權限不足，但驗證仍可進行
        logger.debug("[license] ensure_schema 失敗：%s", e)

    # 3) 查 license row
    try:
        row = remote_db.find_license(user_code)
    except Exception as e:
        _die(f"查詢授權時發生錯誤：{e}")

    if row is None:
        _die(f"授權碼不存在：{user_code}")

    if not row.is_active:
        _die(f"授權碼已停用：{user_code}")

    if row.expired_at is not None and row.expired_at < datetime.utcnow():
        _die(
            f"授權已過期：{row.expired_at:%Y-%m-%d %H:%M} (UTC)"
        )

    info = LicenseInfo(
        user_code=row.user_code,
        user_name=row.user_name,
        expired_at=row.expired_at,
    )
    _VERIFIED = info

    # 紀錄一次連線時間（失敗不致命）
    try:
        remote_db.touch_license_last_seen(user_code)
    except Exception:
        pass

    expire_txt = (
        info.expired_at.strftime("%Y-%m-%d %H:%M UTC") if info.expired_at else "永久"
    )
    logger.debug(
        "授權驗證通過：%s（%s），到期 %s",
        info.user_code, info.user_name or "—", expire_txt,
    )
    return info
