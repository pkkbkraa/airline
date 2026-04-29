"""訂票主流程編排。依 BookingJob 跑完整流程，可在任意階段暫停。"""
from __future__ import annotations

import logging
from typing import Callable, Literal, Optional

from app.booking import (
    mandarin_provider,  # noqa: F401  import 觸發註冊
    session,
    uni_provider,  # noqa: F401
)
from app.booking.base import get_provider
from app.booking.errors import NoAvailabilityError
from app.models import BookingJob, _parse_date

logger = logging.getLogger(__name__)

PauseAt = Literal["search", "flight", "confirm", "passenger", "payment", "none"]
ProgressCallback = Callable[[str, dict], None]

# 試的順序：立榮先（票價通常較便宜、CAPTCHA 已穩定），沒票才換華信
PROVIDER_PRIORITY = ["uni", "mandarin"]


async def run_booking(
    job: BookingJob,
    pause_at: PauseAt = "payment",
    headless: bool | None = None,
    pause_seconds: int = 60,
    progress: Optional[ProgressCallback] = None,
    provider_name: str = "uni",
) -> dict:
    """
    跑一筆代訂到指定暫停點，使用指定的 provider。
    pause_at='payment' = 停在付款頁（不送出），等人手動接手。
    """
    job.validate_shape()
    provider = get_provider(provider_name)
    result: dict = {"job_id": job.id, "snapshots": {}, "provider": provider.name}

    async with session.booking_session(headless=headless) as (_browser, page):
        provider_result = await provider.run_to_payment(
            page, job,
            pause_at=pause_at,
            pause_seconds=pause_seconds,
            progress=progress,
        )
        snapshots = provider_result.pop("snapshots", {})
        result["snapshots"].update(snapshots)
        result.update(provider_result)
        return result


async def _try_one_date_all_providers(
    job: BookingJob,
    *,
    pause_at: PauseAt,
    headless: bool | None,
    pause_seconds: int,
    progress: Optional[ProgressCallback],
) -> dict:
    """同一日期依序試所有 provider，第一個成功就 return；都沒票 raise NoAvailabilityError。"""
    emit = progress or (lambda stage, data: None)
    last_err: Optional[BaseException] = None
    tried_providers = []
    for name in PROVIDER_PRIORITY:
        emit("try_provider", {"provider": name})
        logger.info("→ 試 provider [%s]", name)
        try:
            return await run_booking(
                job,
                pause_at=pause_at,
                headless=headless,
                pause_seconds=pause_seconds,
                progress=progress,
                provider_name=name,
            )
        except NoAvailabilityError as e:
            logger.info("  [%s] 沒票：%s", name, e)
            tried_providers.append(f"{name}:no")
            last_err = e
            continue
        # 其他例外往上拋（技術錯誤）
    raise NoAvailabilityError(
        f"所有 provider 都沒票（試過 {tried_providers}）；最後錯誤：{last_err}"
    )


async def run_booking_over_dates(
    job: BookingJob,
    pause_at: PauseAt = "payment",
    headless: bool | None = None,
    pause_seconds: int = 60,
    progress: Optional[ProgressCallback] = None,
) -> dict:
    """
    依 job 的日期區間由近→遠試：
    - OW: 只 loop 去程日期
    - RT: 外層去程、內層回程（略過回程 < 去程的組合）
    遇 NoAvailabilityError 換下一組合。
    """
    job.validate_shape()
    outbound_dates = job.outbound.iter_dates()
    inbound_dates = job.inbound.iter_dates() if job.inbound else [None]
    emit = progress or (lambda stage, data: None)

    # 展開所有合法 (dep, ret) 組合
    combos = []
    for dep in outbound_dates:
        for ret in inbound_dates:
            if ret and _parse_date(ret) < _parse_date(dep):
                continue
            combos.append((dep, ret))
    logger.info(f"日期組合共 {len(combos)} 組：{combos[:5]}{'...' if len(combos) > 5 else ''}")

    tried = []  # list of 顯示字串 "dep" 或 "dep→ret"
    for i, (dep, ret) in enumerate(combos):
        label = f"{dep}" if ret is None else f"{dep} / {ret}"
        logger.info(f"\n══ 試組合 {label}（{i+1}/{len(combos)}）══")
        emit("try_date", {"date": label, "index": i, "total": len(combos)})

        one_job = job.model_copy(deep=True)
        one_job.outbound.depart_date = dep
        one_job.outbound.depart_date_end = None
        if ret is not None and one_job.inbound is not None:
            one_job.inbound.depart_date = ret
            one_job.inbound.depart_date_end = None

        try:
            result = await _try_one_date_all_providers(
                one_job,
                pause_at=pause_at,
                headless=headless,
                pause_seconds=pause_seconds,
                progress=progress,
            )
            result["tried_dates"] = tried + [label]
            result["booked_date"] = label
            result["final_state"] = "booked"
            return result
        except NoAvailabilityError as e:
            logger.info(f"  → {label} 沒票：{e}")
            tried.append(label)
            continue
        except Exception as e:
            logger.error(f"  → {label} 技術錯誤：{e}")
            return {
                "job_id": job.id,
                "tried_dates": tried + [label],
                "booked_date": None,
                "final_state": "failed",
                "error": str(e),
            }

    return {
        "job_id": job.id,
        "tried_dates": tried,
        "booked_date": None,
        "final_state": "no_availability",
    }
