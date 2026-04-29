"""SQLite + SQLModel 儲存 BookingJob。

狀態機：
  pending         剛建立，等處理
  running         worker 正在跑
  waiting_payment 已到付款頁，等人工接手輸入卡號 + 3DS
  done            付款完成、取得 PNR
  no_availability 日期區間內全部沒票
  failed          技術錯誤（CAPTCHA、網路、邏輯等）
  cancelled       使用者取消
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import List, Literal, Optional

from sqlalchemy import or_
from sqlmodel import Field, Session, SQLModel, create_engine, select

from app import config
from app.models import BookingJob


DB_PATH = config.DATA_DIR / "app.db"
ENGINE = create_engine(f"sqlite:///{DB_PATH}", echo=False)

JobStatus = Literal[
    "pending", "running", "waiting_payment",
    "done", "no_availability", "failed", "cancelled",
]


class JobRow(SQLModel, table=True):
    """Job DB row。完整的 BookingJob 以 JSON 存 spec 欄位。"""
    __tablename__ = "jobs"

    id: Optional[int] = Field(default=None, primary_key=True)

    # 摘要（方便列表顯示、搜尋，不用 parse JSON）
    customer_name: str
    trip_type: str = Field(index=True)             # OW / RT
    origin: str
    destination: str
    date_start: str                                 # 去程起
    date_end: str                                   # 去程迄（單日時 = start）
    return_date: Optional[str] = None               # RT 回程起
    return_date_end: Optional[str] = None           # RT 回程迄（單日時 = start）

    # 完整 BookingJob JSON（含 passengers/contact/fares 等）
    spec_json: str

    # 狀態機
    status: str = Field(default="pending", index=True)
    tried_dates_json: str = Field(default="[]")     # ["2026/04/30", "2026/05/01"]
    booked_date: Optional[str] = None
    pnr: Optional[str] = None
    error_message: Optional[str] = None
    payment_screenshot: Optional[str] = None

    # 時戳
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    last_attempt_at: Optional[datetime] = None  # 最後一次 worker 嘗試時間（含失敗）
    attempt_count: int = Field(default=0)

    # --- helpers ---
    @property
    def spec(self) -> BookingJob:
        return BookingJob.model_validate(json.loads(self.spec_json))

    @property
    def tried_dates(self) -> list:
        return json.loads(self.tried_dates_json or "[]")


def init_db() -> None:
    SQLModel.metadata.create_all(ENGINE)
    _migrate()


def _migrate() -> None:
    """簡易 migration：補加在 schema 演進後才新增的欄位。"""
    from sqlalchemy import text
    with ENGINE.connect() as conn:
        cols = {
            r[1]
            for r in conn.execute(text("PRAGMA table_info(jobs)")).fetchall()
        }
        if "last_attempt_at" not in cols:
            conn.execute(text("ALTER TABLE jobs ADD COLUMN last_attempt_at DATETIME"))
        if "attempt_count" not in cols:
            conn.execute(text("ALTER TABLE jobs ADD COLUMN attempt_count INTEGER DEFAULT 0"))
        if "return_date_end" not in cols:
            conn.execute(text("ALTER TABLE jobs ADD COLUMN return_date_end VARCHAR"))
        conn.commit()


def _summary_fields(spec: BookingJob) -> dict:
    pax0 = spec.passengers[0]
    name = pax0.full_name_zh or f"{pax0.last_name_en or ''} {pax0.first_name_en or ''}".strip()
    return {
        "customer_name": name,
        "trip_type": spec.trip_type,
        "origin": spec.outbound.origin,
        "destination": spec.outbound.destination,
        "date_start": spec.outbound.depart_date,
        "date_end": spec.outbound.depart_date_end or spec.outbound.depart_date,
        "return_date": spec.inbound.depart_date if spec.inbound else None,
        "return_date_end": (
            (spec.inbound.depart_date_end or spec.inbound.depart_date)
            if spec.inbound else None
        ),
    }


def create_job(spec: BookingJob) -> JobRow:
    spec.validate_shape()
    row = JobRow(
        **_summary_fields(spec),
        spec_json=spec.model_dump_json(),
    )
    with Session(ENGINE) as s:
        s.add(row)
        s.commit()
        s.refresh(row)
        # 把 DB 自動分配的 id 回寫到 spec.id
        spec.id = str(row.id)
        row.spec_json = spec.model_dump_json()
        s.add(row)
        s.commit()
        s.refresh(row)
    return row


def list_jobs(
    status: Optional[str] = None,
    limit: int = 200,
) -> List[JobRow]:
    with Session(ENGINE) as s:
        stmt = select(JobRow)
        if status:
            stmt = stmt.where(JobRow.status == status)
        stmt = stmt.order_by(JobRow.created_at.desc()).limit(limit)
        return list(s.exec(stmt).all())


def get_job(job_id: int) -> Optional[JobRow]:
    with Session(ENGINE) as s:
        return s.get(JobRow, job_id)


def update_job(job_id: int, **fields) -> Optional[JobRow]:
    with Session(ENGINE) as s:
        row = s.get(JobRow, job_id)
        if not row:
            return None
        for k, v in fields.items():
            if k == "tried_dates":
                row.tried_dates_json = json.dumps(v, ensure_ascii=False)
            else:
                setattr(row, k, v)
        row.updated_at = datetime.utcnow()
        s.add(row)
        s.commit()
        s.refresh(row)
        return row


def update_spec(job_id: int, spec: BookingJob) -> Optional[JobRow]:
    """覆寫 spec_json 並同步摘要欄位。保留原本的 status / tried_dates / 時戳。"""
    spec.validate_shape()
    with Session(ENGINE) as s:
        row = s.get(JobRow, job_id)
        if not row:
            return None
        # 保留原本 spec.id（資料庫主鍵）
        spec.id = str(row.id)
        for k, v in _summary_fields(spec).items():
            setattr(row, k, v)
        row.spec_json = spec.model_dump_json()
        row.updated_at = datetime.utcnow()
        s.add(row)
        s.commit()
        s.refresh(row)
        return row


def delete_job(job_id: int) -> bool:
    with Session(ENGINE) as s:
        row = s.get(JobRow, job_id)
        if not row:
            return False
        s.delete(row)
        s.commit()
        return True


def pick_next_job(
    retry_cooldown_seconds: int = 10,
    origin: Optional[str] = None,
) -> Optional[JobRow]:
    """
    撈下一筆應該跑的 job（worker 用）。

    優先序：
      1. pending（從沒跑過）
      2. no_availability / failed 且 last_attempt_at 超過 cooldown

    排序：pending 先，再按 last_attempt_at 最早者優先（相同狀態內）。

    可選 origin：只挑指定出發地的 job（per-origin 並行用）。
    """
    cutoff = datetime.utcnow() - timedelta(seconds=retry_cooldown_seconds)
    with Session(ENGINE) as s:
        stmt = (
            select(JobRow)
            .where(
                or_(
                    JobRow.status == "pending",
                    (JobRow.status.in_(["no_availability", "failed"]))
                    & (
                        (JobRow.last_attempt_at == None)  # noqa: E711
                        | (JobRow.last_attempt_at < cutoff)
                    ),
                )
            )
            .order_by(
                (JobRow.status != "pending"),
                JobRow.last_attempt_at.asc().nulls_first(),
                JobRow.created_at.asc(),
            )
            .limit(1)
        )
        if origin:
            stmt = stmt.where(JobRow.origin == origin)
        return s.exec(stmt).first()


def count_by_status() -> dict:
    """統計各狀態筆數（給 UI 顯示）。"""
    with Session(ENGINE) as s:
        rows = s.exec(select(JobRow.status)).all()
    counts: dict = {}
    for st in rows:
        counts[st] = counts.get(st, 0) + 1
    return counts


def reset_stale_running() -> int:
    """
    啟動時把 status='running' 的 job 重設回 pending。
    這些通常是上次 server 被強制中斷時卡住的。
    """
    with Session(ENGINE) as s:
        stmt = select(JobRow).where(JobRow.status == "running")
        stales = list(s.exec(stmt).all())
        for r in stales:
            r.status = "pending"
            r.updated_at = datetime.utcnow()
            s.add(r)
        s.commit()
        return len(stales)
