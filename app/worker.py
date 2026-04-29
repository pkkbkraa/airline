"""背景 Worker：輪詢 DB 撈待處理 job，per-origin 並行執行。

並行模型：
- 每個出發地（origin）一個 slot；同 origin 序列、跨 origin 並行
- 設計理由：避免同站 (立榮/華信) 兩個 chrome 同時開搶 CAPTCHA 或 session
- 最大並行 = 不同 origin 的 pending 任務數（上限 = AIRPORTS 數）
"""
from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

from app import license as license_mod, remote_db, store, workflow
from app.booking.errors import NoAvailabilityError
from app.models import AIRPORT_NAMES, AIRPORTS
from app.notify import telegram as tg

logger = logging.getLogger(__name__)


def _envint(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


@dataclass
class WorkerState:
    enabled: bool = True
    # 搶票模式：縮短輪詢與冷卻時間，OCR 失敗後盡快再試
    poll_interval_seconds: int = field(default_factory=lambda: _envint("WORKER_POLL_SECONDS", 3))
    retry_cooldown_seconds: int = field(default_factory=lambda: _envint("WORKER_RETRY_COOLDOWN_SECONDS", 10))
    payment_wait_seconds: int = 900   # 到付款頁留多久給人接手
    # origin → 正在跑的 job_id（claim 動作 sync 進來，避免 race）
    current_jobs: Dict[str, int] = field(default_factory=dict)
    last_tick_at: Optional[datetime] = None
    loop_task: Optional[asyncio.Task] = None


STATE = WorkerState()


# ---------- 公開查詢介面（給 web/main.py 用）----------

def is_job_running(job_id: int) -> bool:
    return job_id in STATE.current_jobs.values()


def running_job_ids() -> List[int]:
    return list(STATE.current_jobs.values())


def running_count() -> int:
    return len(STATE.current_jobs)


# ---------- 執行 ----------

async def run_job_now(job_id: int) -> None:
    """手動觸發：若該 origin 沒人跑就立刻跑；正在忙就不動，等 worker 撿。"""
    row = store.get_job(job_id)
    if not row:
        logger.warning("job %s not found", job_id)
        return
    origin = row.origin
    if origin in STATE.current_jobs:
        logger.info("#%s origin=%s 已忙，留給 worker 接手", job_id, origin)
        return
    STATE.current_jobs[origin] = job_id
    try:
        await _run_one(job_id)
    finally:
        STATE.current_jobs.pop(origin, None)


async def _run_origin_slot(origin: str, job_id: int) -> None:
    """worker_loop 啟動 task 時的 wrapper，負責保證 slot 被釋放。"""
    try:
        await _run_one(job_id)
    finally:
        STATE.current_jobs.pop(origin, None)


def sync_order_to_remote(
    job_id: int,
    *,
    provider: Optional[str] = None,
    amount: Optional[str] = None,
    currency: Optional[str] = None,
) -> None:
    """同步該筆訂單到遠端 DB。只送對帳必要欄位（不含個資）。"""
    info = license_mod.verified()
    if not info:
        logger.debug("[remote_sync] 沒有授權資訊，跳過 job %s 同步", job_id)
        return
    row = store.get_job(job_id)
    if not row:
        return
    payload = {
        "user_code": info.user_code,
        "local_job_id": row.id,
        "customer_name": row.customer_name,           # 客戶名稱（OK 同步）
        "trip_type": row.trip_type,
        "origin": row.origin,
        "destination": row.destination,
        "booked_date": row.booked_date,
        "provider": provider,
        "amount": amount,
        "currency": currency,
        "status": row.status,
        "finished_at": row.finished_at,
    }
    try:
        remote_db.upsert_order(payload)
        logger.debug("[remote_sync] 訂單 #%s 已同步至遠端（status=%s）", job_id, row.status)
    except Exception as e:
        logger.debug("[remote_sync] 訂單 #%s 同步失敗：%s", job_id, e)


async def _run_one(job_id: int) -> None:
    """執行一筆 job 的完整生命週期。呼叫者已把 origin slot 標為 busy。"""
    row = store.get_job(job_id)
    if not row:
        return
    if row.status not in ("pending", "no_availability", "failed"):
        logger.info(
            "skip #%s, status=%s (可能已被其他執行路徑處理)", job_id, row.status
        )
        return

    store.update_job(
        job_id,
        status="running",
        started_at=datetime.utcnow(),
        last_attempt_at=datetime.utcnow(),
        attempt_count=row.attempt_count + 1,
    )

    # 記下當前進度，供 payment_ready 通知時組訊息
    session_state = {"current_date": None, "current_provider": None}

    def _fire(coro):
        """fire-and-forget async call from sync callback。"""
        try:
            asyncio.get_running_loop().create_task(coro)
        except RuntimeError:
            pass

    def _provider_display(name: str | None) -> str:
        return {"uni": "立榮航空", "mandarin": "華信航空"}.get(name or "", name or "—")

    def on_progress(stage: str, data: dict) -> None:
        if stage == "try_date":
            session_state["current_date"] = data.get("date")
            r = store.get_job(job_id)
            if r:
                tried = r.tried_dates
                d = data.get("date")
                if d and d not in tried:
                    tried.append(d)
                store.update_job(job_id, tried_dates=tried)
        elif stage == "try_provider":
            session_state["current_provider"] = data.get("provider")
        elif stage == "payment_ready":
            store.update_job(job_id, status="waiting_payment")
            r = store.get_job(job_id)
            if r:
                route = (
                    f"{AIRPORT_NAMES.get(r.origin, r.origin)} → "
                    f"{AIRPORT_NAMES.get(r.destination, r.destination)}"
                )
                _fire(tg.notify_payment_ready(
                    job_id=job_id,
                    customer_name=r.customer_name,
                    route=route,
                    booked_date=session_state["current_date"] or "?",
                    provider_display=_provider_display(session_state["current_provider"]),
                    dep_time=data.get("dep_time"),
                    fare_label=data.get("fare_label"),
                    amount=data.get("amount"),
                    currency=data.get("currency"),
                ))

    try:
        result = await workflow.run_booking_over_dates(
            row.spec,
            pause_at="payment",
            pause_seconds=STATE.payment_wait_seconds,
            progress=on_progress,
        )
        final = result.get("final_state")
        fields = {
            "tried_dates": result.get("tried_dates", []),
            "booked_date": result.get("booked_date"),
            "finished_at": datetime.utcnow(),
        }
        snap = result.get("snapshots", {}).get("payment")
        if snap:
            fields["payment_screenshot"] = snap.get("png")

        synced_provider = result.get("provider")

        if final == "booked":
            current = store.get_job(job_id)
            user_already_set = current and current.status in ("done", "cancelled")
            if result.get("payment_completed"):
                if not user_already_set:
                    fields["status"] = "done"
                    pnr = result.get("pnr")
                    if pnr:
                        fields["pnr"] = pnr
                    logger.info("自動標記 #%s done（PNR=%s）", job_id, pnr or "—")
            else:
                if current and current.status != "waiting_payment" and not user_already_set:
                    fields["status"] = "waiting_payment"
        elif final == "no_availability":
            fields["status"] = "no_availability"
        elif final == "failed":
            fields["status"] = "failed"
            fields["error_message"] = result.get("error", "")
        store.update_job(job_id, **fields)

        # 同步至遠端 DB：done / waiting_payment 都送（避免使用者忘記手動完成時 PNR 對不到帳）
        latest = store.get_job(job_id)
        if latest and latest.status in ("done", "waiting_payment"):
            sync_order_to_remote(
                job_id,
                provider=synced_provider,
                amount=result.get("amount"),
                currency=result.get("currency"),
            )
    except Exception as e:
        logger.exception("job %s failed", job_id)
        store.update_job(
            job_id,
            status="failed",
            error_message=str(e),
            finished_at=datetime.utcnow(),
        )


async def _worker_loop() -> None:
    logger.info(
        "Worker loop 啟動，interval=%ss，retry_cooldown=%ss，per-origin 並行（最大 = %s 站）",
        STATE.poll_interval_seconds, STATE.retry_cooldown_seconds, len(AIRPORTS),
    )
    while True:
        try:
            STATE.last_tick_at = datetime.utcnow()
            if STATE.enabled:
                _tick_schedule()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception("worker loop tick failed: %s", e)
        await asyncio.sleep(STATE.poll_interval_seconds)


def _tick_schedule() -> None:
    """每個 free origin 撈一筆 + spawn task。claim 動作 sync 完成避免 race。"""
    for origin in sorted(AIRPORTS):
        if origin in STATE.current_jobs:
            continue
        row = store.pick_next_job(
            retry_cooldown_seconds=STATE.retry_cooldown_seconds,
            origin=origin,
        )
        if not row:
            continue
        logger.info(
            "→ Worker 撿到 #%s %s [%s] (origin=%s)",
            row.id, row.customer_name, row.status, origin,
        )
        STATE.current_jobs[origin] = row.id
        asyncio.create_task(_run_origin_slot(origin, row.id))


def start_worker() -> None:
    if STATE.loop_task and not STATE.loop_task.done():
        return
    STATE.loop_task = asyncio.create_task(_worker_loop())


def stop_worker() -> None:
    if STATE.loop_task and not STATE.loop_task.done():
        STATE.loop_task.cancel()
    STATE.loop_task = None
