"""遠端 MySQL：授權驗證 + 訂單同步。

兩張表：
  alrline_licenses  使用者授權清單，啟動時驗證
  alrline_orders    每筆訂單完成同步進來，供發行端對帳

連線資訊由 .env 加密儲存（DB_HOST/DB_USERNAME/DB_PASSWORD 等），
程式啟動時透過 app.secret 解密。

連不上 / 找不到 user_code / 授權過期 → 由 app.license 判斷後 sys.exit。
"""
from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger, Column, DateTime, ForeignKey, Integer, Numeric, String, Text,
    UniqueConstraint, create_engine, func, select,
)
from sqlalchemy.orm import DeclarativeBase, Session, relationship
from sqlalchemy.exc import SQLAlchemyError

from app import secret

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


class License(Base):
    """發行端維護的授權清單。"""
    __tablename__ = "alrline_licenses"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_code = Column(String(64), nullable=False, unique=True, index=True)
    user_name = Column(String(128), nullable=True)
    contact = Column(String(255), nullable=True)             # email / Telegram / 備註
    is_active = Column(Integer, nullable=False, default=1)   # 0=停用 1=啟用
    expired_at = Column(DateTime, nullable=True)             # NULL=永久
    note = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime, nullable=False,
        server_default=func.now(), onupdate=func.now(),
    )
    last_seen_at = Column(DateTime, nullable=True)

    orders = relationship(
        "RemoteOrder",
        back_populates="license",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class RemoteOrder(Base):
    """每筆完成（或進到付款頁等可對帳階段）的訂單同步紀錄。

    僅同步對帳所需欄位；不寫身分證、生日、手機、email 等個資。
    """
    __tablename__ = "alrline_orders"
    __table_args__ = (
        UniqueConstraint("user_code", "local_job_id", name="uq_user_local_job"),
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    user_code = Column(
        String(64),
        ForeignKey("alrline_licenses.user_code", onupdate="CASCADE", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    local_job_id = Column(Integer, nullable=False)
    customer_name = Column(String(128), nullable=False)
    trip_type = Column(String(4), nullable=False)            # OW / RT
    origin = Column(String(8), nullable=False)
    destination = Column(String(8), nullable=False)
    booked_date = Column(String(40), nullable=True)          # "2026/05/03" or "2026/05/03 / 2026/05/06"
    provider = Column(String(16), nullable=True)             # uni / mandarin
    amount = Column(Numeric(10, 2), nullable=True)           # 票價總計（從付款頁抓）
    currency = Column(String(8), nullable=True)              # TWD / USD ...
    status = Column(String(20), nullable=False)              # done / waiting_payment / failed ...
    finished_at = Column(DateTime, nullable=True)
    synced_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime, nullable=False,
        server_default=func.now(), onupdate=func.now(),
    )

    license = relationship("License", back_populates="orders")


# ---------- 連線 ----------

_engine = None


class RemoteDBConfigError(RuntimeError):
    """.env 缺項或解密失敗。"""


class RemoteDBConnectError(RuntimeError):
    """MySQL 連不上。"""


def _read_env_decrypted(name: str) -> str:
    raw = os.getenv(name, "").strip()
    if not raw:
        return ""
    try:
        return secret.decrypt(raw)
    except Exception as e:
        raise RemoteDBConfigError(f"{name} 解密失敗：{e}") from e


def get_db_url() -> str:
    """從 .env 組出 SQLAlchemy 連線字串（皆為加密欄位）。"""
    conn = _read_env_decrypted("DB_CONNECTION") or "mysql"
    host = _read_env_decrypted("DB_HOST")
    port = _read_env_decrypted("DB_PORT") or "3306"
    db = _read_env_decrypted("DB_DATABASE")
    user = _read_env_decrypted("DB_USERNAME")
    pwd = _read_env_decrypted("DB_PASSWORD")
    missing = [
        k for k, v in (("DB_HOST", host), ("DB_DATABASE", db),
                       ("DB_USERNAME", user), ("DB_PASSWORD", pwd))
        if not v
    ]
    if missing:
        raise RemoteDBConfigError(f".env 缺少必填欄位：{missing}")
    if conn != "mysql":
        raise RemoteDBConfigError(f"目前只支援 mysql，DB_CONNECTION={conn}")
    # SQLAlchemy 用 pymysql driver（純 Python，Windows 安裝最簡單）
    from urllib.parse import quote_plus
    return (
        f"mysql+pymysql://{quote_plus(user)}:{quote_plus(pwd)}"
        f"@{host}:{port}/{db}?charset=utf8mb4"
    )


def get_engine():
    global _engine
    if _engine is None:
        url = get_db_url()
        # 短 timeout：搶票場景連不到馬上回，不要拖
        _engine = create_engine(
            url,
            pool_pre_ping=True,
            pool_recycle=3600,
            connect_args={"connect_timeout": 5},
        )
    return _engine


def ping() -> None:
    """測試連線；連不到拋 RemoteDBConnectError。"""
    from sqlalchemy import text
    try:
        eng = get_engine()
        with eng.connect() as c:
            c.execute(text("SELECT 1"))
    except SQLAlchemyError as e:
        raise RemoteDBConnectError(f"無法連線到遠端 MySQL：{e}") from e


def ensure_schema() -> None:
    """缺表就建。MySQL 不像 SQLite 自動建表，所以同樣用 SQLAlchemy create_all。"""
    Base.metadata.create_all(get_engine())


# ---------- 業務 ----------

def find_license(user_code: str) -> Optional[License]:
    with Session(get_engine()) as s:
        return s.scalar(select(License).where(License.user_code == user_code))


def touch_license_last_seen(user_code: str) -> None:
    with Session(get_engine()) as s:
        row = s.scalar(select(License).where(License.user_code == user_code))
        if not row:
            return
        row.last_seen_at = datetime.utcnow()
        s.commit()


def upsert_order(payload: dict) -> None:
    """以 (user_code, local_job_id) 為唯一鍵 upsert。失敗只 log 不丟。"""
    required = ("user_code", "local_job_id", "customer_name",
                "trip_type", "origin", "destination", "status")
    for k in required:
        if payload.get(k) in (None, ""):
            logger.debug("[remote_db] upsert_order 缺欄位 %s，跳過：%s", k, payload)
            return
    try:
        with Session(get_engine()) as s:
            row = s.scalar(
                select(RemoteOrder).where(
                    RemoteOrder.user_code == payload["user_code"],
                    RemoteOrder.local_job_id == payload["local_job_id"],
                )
            )
            if row is None:
                row = RemoteOrder(**payload)
                s.add(row)
            else:
                # update：None 值不覆蓋舊值，避免後續手動 mark done 把已抓到的金額洗掉
                for k, v in payload.items():
                    if v is None:
                        continue
                    setattr(row, k, v)
            s.commit()
    except SQLAlchemyError as e:
        # 同步失敗不影響本地任務狀態，下一筆完成或下次啟動再補
        logger.debug("[remote_db] 訂單同步失敗 job=%s：%s",
                     payload.get("local_job_id"), e)
