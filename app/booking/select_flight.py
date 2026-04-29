"""Step 2: ubk_select-itinerary.aspx — 選航班 + 票種。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List

from playwright.async_api import Page

from app.models import BookingJob, Fare, Trip
from .errors import NoAvailabilityError
from .utils import wait_stable


@dataclass
class FlightOption:
    idx: str
    flight_no: str
    dep_time: str
    arr_time: str
    disabled: bool


async def list_flights(page: Page, segment: str = "GO") -> List[FlightOption]:
    """列出當前可見的航班。segment 預留 GO/BACK 供 RT 區分。"""
    raw = await page.evaluate(
        r"""() => {
            const rows = [];
            const items = document.querySelectorAll("[id^='CPH_Body_uc_SelectFlight_rpt_Flight_pnl_Item_']");
            items.forEach(it => {
                const m = it.id.match(/_(\d+)$/);
                if (!m) return;
                const idx = m[1];
                const flight_no = document.getElementById('CPH_Body_uc_SelectFlight_rpt_Flight_lb_FlightNumber_' + idx)?.innerText?.trim() || '';
                const dep_time = document.getElementById('CPH_Body_uc_SelectFlight_rpt_Flight_lb_DepTime_' + idx)?.innerText?.trim() || '';
                const arr_time = document.getElementById('CPH_Body_uc_SelectFlight_rpt_Flight_lb_ArrTime_' + idx)?.innerText?.trim() || '';
                const a = document.getElementById('CPH_Body_uc_SelectFlight_rpt_Flight_btn_SelectFlight_' + idx);
                const cls = a?.className || '';
                rows.push({ idx, flight_no, dep_time, arr_time, disabled: cls.includes('disabled') });
            });
            return rows;
        }"""
    )
    return [FlightOption(**r) for r in raw]


def _parse_hhmm(s: str) -> tuple[int, int] | None:
    s = (s or "").strip()
    if ":" not in s:
        return None
    try:
        h, m = s.split(":", 1)
        return (int(h), int(m))
    except ValueError:
        return None


# 金門營運時段限制：起飛 ≥ 10:30、抵達航班 < 15:00 起飛
KNH_DEPART_MIN = (10, 30)
KNH_TO_KNH_DEPART_MAX = (15, 0)


def _in_period(t: tuple[int, int], period: str | None) -> bool:
    """AM=12:00 前起飛；PM=12:00 後起飛（含 12:00）；None=不限。"""
    if period == "AM":
        return t[0] < 12
    if period == "PM":
        return t[0] >= 12
    return True


def _filter_by_knh_window(options: List[FlightOption], trip: Trip) -> List[FlightOption]:
    """套用金門時段限制 + 使用者指定時段；不可解析時間的航班保守保留。"""
    out = []
    for o in options:
        t = _parse_hhmm(o.dep_time)
        if t is None:
            out.append(o)
            continue
        if trip.origin == "KNH" and t < KNH_DEPART_MIN:
            continue
        if trip.destination == "KNH" and t >= KNH_TO_KNH_DEPART_MAX:
            continue
        if not _in_period(t, trip.prefer_period):
            continue
        out.append(o)
    return out


def pick_flight(options: List[FlightOption], trip: Trip) -> FlightOption:
    """依偏好時間選班，找不到選第一個可訂。全部不可訂時 raise NoAvailabilityError。"""
    available = [o for o in options if not o.disabled]
    if not available:
        raise NoAvailabilityError("該日期所有航班都不可訂")
    available = _filter_by_knh_window(available, trip)
    if not available:
        raise NoAvailabilityError(
            f"該日期無符合金門時段限制的航班 ({trip.origin}->{trip.destination})"
        )
    if trip.prefer_dep_time:
        for o in available:
            if o.dep_time == trip.prefer_dep_time:
                return o
    return available[0]


async def click_flight(page: Page, opt: FlightOption) -> None:
    await page.click(
        f"#CPH_Body_uc_SelectFlight_rpt_Flight_btn_SelectFlight_{opt.idx}"
    )
    await page.wait_for_timeout(1500)


async def select_fare(page: Page, fare: Fare) -> None:
    """在點完航班後，選票種數量。"""
    sel_id = (
        f"CPH_Body_rpt_FareType_rpt_FareInfo_{fare.fare_type_index}"
        f"_ddl_Num_{fare.fare_info_index}"
    )
    await page.select_option(f"#{sel_id}", str(fare.quantity))
    await page.evaluate(
        "({id}) => document.getElementById(id).dispatchEvent(new Event('change', {bubbles:true}))",
        {"id": sel_id},
    )
    await page.wait_for_timeout(600)


async def confirm_fare(page: Page) -> None:
    """點『確認』進到 step 3 行程確認。"""
    await page.click("#CPH_Body_btn_NextStep")
    await wait_stable(page)


async def select_segment(
    page: Page, trip: Trip, fares: list[Fare]
) -> FlightOption:
    """選一個航段（去程或回程）+ 票種 + 確認。"""
    options = await list_flights(page)
    chosen = pick_flight(options, trip)
    await click_flight(page, chosen)
    # 先選完所有票種再按確認
    for f in fares:
        await select_fare(page, f)
    return chosen


async def select_flights(page: Page, job: BookingJob) -> dict:
    """
    選航班主流程：
    - OW: 選去程 + 票種 + 確認
    - RT: 選去程 + 票種 → 系統跳到回程頁 → 選回程 + 票種 → 確認
    """
    result = {"outbound": None, "inbound": None}
    # 去程
    result["outbound"] = await select_segment(page, job.outbound, job.fares)

    if job.trip_type == "RT":
        # 立榮 RT：同一頁會切到回程航班列表。點「確認」才會從回程跳下一步。
        # 這裡先點確認把去程送出，系統會切顯示回程
        await page.click("#CPH_Body_btn_NextStep")
        await wait_stable(page)
        # 現在應該是回程列表（rpt_Flight 重繪成回程）
        result["inbound"] = await select_segment(page, job.inbound, job.fares)

    # 最後 confirm_fare 進 step 3
    await confirm_fare(page)
    return result
