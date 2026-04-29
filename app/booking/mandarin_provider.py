"""華信航空 (Mandarin Airlines) provider。

完整流程（皆已用 Playwright 探勘驗證，見 data/mandarin_explore/）：
  1. /b2c/bookingnpurchase                 搜尋頁
  2. /b2c/BookingNPurchase/SearchFlight    航班列表
  3. (AJAX) /b2c/BookingNPurchase/_ShowFareInfo  票種 modal
  4. /b2c/BookingNPurchase/FlightConfirm   行程確認（勾同意）
  5. /b2c/BookingNPurchase/PassengerInput  旅客 + 聯絡
  6. /b2c/BookingNPurchase/Payment?TXID=…  付款（停下等人）

侷限：
- 機場：TSA, RMQ, KHH, HUN, TTT, KNH, MZG, LZN（沒有 CYI/TNN/MFK）
- 不支援 RT（後續再加；目前 OW 已驗證）
"""
from __future__ import annotations

import logging
from typing import Optional

from playwright.async_api import Page

from app import config
from app.booking import payment as uni_payment  # 截圖工具，可共用
from app.booking.base import (
    BookingProvider,
    PauseAt,
    ProgressCallback,
    register_provider,
)
from app.booking.errors import NoAvailabilityError
from app.models import BookingJob, Trip

logger = logging.getLogger(__name__)

URL_SEARCH = "https://www.mandarin-airlines.com/b2c/bookingnpurchase"

# 立榮 fare_code → 華信 modal select name
FARE_CODE_MAP = {
    "ADT_FULL": "Y",
    "SENIOR": "Y/CD50",
    "DISABLED": "Y/SB50",
    "RESIDENT": "YAF34",
    "RESIDENT_SENIOR": "YAF34CD",
    "RESIDENT_DISABLED": "YAF34SB",
}

# 華信支援的機場
SUPPORTED_AIRPORTS = {"TSA", "RMQ", "KHH", "HUN", "TTT", "KNH", "MZG", "LZN"}


class UnsupportedRouteError(NoAvailabilityError):
    """華信不飛此航線。對 workflow 而言視同沒票，會跳下一個 provider/日期。"""


class MandarinProvider(BookingProvider):
    name = "mandarin"
    display_name = "華信航空"

    async def run_to_payment(
        self,
        page: Page,
        job: BookingJob,
        *,
        pause_at: PauseAt = "payment",
        pause_seconds: int = 60,
        progress: Optional[ProgressCallback] = None,
    ) -> dict:
        if job.trip_type != "OW":
            # RT 後續再做
            raise UnsupportedRouteError("華信 provider 目前只支援 OW")
        trip: Trip = job.outbound
        if trip.origin not in SUPPORTED_AIRPORTS or trip.destination not in SUPPORTED_AIRPORTS:
            raise UnsupportedRouteError(
                f"華信不支援航線 {trip.origin}->{trip.destination}"
            )

        emit = progress or (lambda stage, data: None)
        result: dict = {"snapshots": {}, "flights": {}}

        # === Step 1: 搜尋頁 ===
        emit("search_start", {})
        logger.info("→ [華信] Step 1: 搜尋頁")
        await page.goto(URL_SEARCH, wait_until="domcontentloaded")
        await page.wait_for_timeout(3000)

        await _fill_search_form(page, trip, len(job.passengers))

        if pause_at == "search":
            await page.wait_for_timeout(pause_seconds * 1000)
            return result

        await page.click("#querybtn")
        try:
            await page.wait_for_url(lambda u: "SearchFlight" in u, timeout=30000)
        except Exception:
            raise RuntimeError("[華信] 送出搜尋後沒進到 SearchFlight 頁")
        await page.wait_for_timeout(3000)
        logger.info("  搜尋完成：%s", page.url)

        # === Step 2: 列航班、判斷沒票 ===
        emit("select_flight_start", {})
        logger.info("→ [華信] Step 2: 找可訂航班")
        flights = await _list_flights(page)
        bookable = [f for f in flights if f["bookable"] and f["flight_id"]]
        logger.info("  共 %s 班，可訂 %s 班", len(flights), len(bookable))
        if not bookable:
            raise NoAvailabilityError(f"[華信] {trip.depart_date} 該日全候補")

        chosen = _pick_flight(bookable, trip)
        result["flights"]["outbound"] = chosen
        logger.info("  選 %s %s", chosen["flight_no"], chosen["times"])

        if pause_at == "flight":
            await page.wait_for_timeout(pause_seconds * 1000)
            return result

        # === Step 3: 票種 modal ===
        fare_code = job.fares[0].code if job.fares else "ADT_FULL"
        mandarin_fare = FARE_CODE_MAP.get(fare_code)
        if not mandarin_fare:
            raise RuntimeError(f"[華信] 不支援的 fare_code {fare_code}")
        qty = job.fares[0].quantity if job.fares else 1
        await _select_fare_in_modal(page, chosen["flight_id"], mandarin_fare, qty)

        # 點 modal 確定 → form1.submit()
        await page.evaluate(
            "(fid) => doSubmit(parseInt(fid))",
            chosen["flight_id"],
        )
        try:
            await page.wait_for_url(lambda u: "FlightConfirm" in u, timeout=30000)
        except Exception:
            raise RuntimeError("[華信] modal 送出後沒進到 FlightConfirm")
        await page.wait_for_timeout(2500)

        # === Step 4: 行程確認 ===
        emit("confirm_start", {})
        logger.info("→ [華信] Step 4: 行程確認（勾同意）")
        await page.evaluate(
            """() => {
                const cb = document.getElementById('iagreetext');
                if (cb) {
                    cb.checked = true;
                    cb.dispatchEvent(new Event('change', {bubbles:true}));
                }
                if (typeof doSubmit === 'function') doSubmit();
            }"""
        )
        try:
            await page.wait_for_url(lambda u: "PassengerInput" in u, timeout=30000)
        except Exception:
            raise RuntimeError("[華信] 確認後沒進到 PassengerInput")
        await page.wait_for_timeout(2500)

        if pause_at == "confirm":
            await page.wait_for_timeout(pause_seconds * 1000)
            return result

        # === Step 5: 旅客 + 聯絡 ===
        emit("passenger_start", {})
        logger.info("→ [華信] Step 5: 旅客 + 聯絡資料")
        await _fill_passenger_and_contact(page, job)

        if pause_at == "passenger":
            await page.wait_for_timeout(pause_seconds * 1000)
            return result

        await page.evaluate("() => doSubmit()")
        try:
            await page.wait_for_url(lambda u: "Payment" in u, timeout=30000)
        except Exception:
            raise RuntimeError("[華信] 旅客送出後沒進到 Payment 頁")
        await page.wait_for_timeout(3000)

        # === Step 6: 付款頁 ===
        logger.info("→ [華信] Step 6: 付款頁（暫停等人工）")
        result["snapshots"]["payment"] = await uni_payment.snapshot(
            page, config.SCREENSHOTS_DIR, f"payment_{job.id or 'job'}_mandarin"
        )
        if "Payment" not in page.url:
            logger.warning("  ⚠️ 沒到付款頁，實際 URL: %s", page.url)
        amt = await uni_payment.try_extract_amount(page)
        if amt:
            logger.info("  ✓ 抓到金額：%s %s", amt["currency"], amt["amount"])
            result["amount"] = amt["amount"]
            result["currency"] = amt["currency"]
        elif chosen.get("price2") or chosen.get("price3"):
            # 付款頁沒抓到 → 用列表頁時抓到的票價當 fallback
            from app.booking.payment import _normalize_amount
            fallback = _normalize_amount(chosen.get("price2") or chosen.get("price3") or "")
            if fallback:
                logger.info("  (fallback) 列表頁價格：TWD %s", fallback)
                result["amount"] = fallback
                result["currency"] = "TWD"

        # times[0] 形如 "06:40起飛" 或 "06:40"；只取前 5 字
        dep_time_raw = (chosen.get("times") or [""])[0]
        dep_time = dep_time_raw[:5] if dep_time_raw else None
        emit("payment_ready", {
            "dep_time": dep_time,
            "flight_no": chosen.get("flight_no"),
            "fare_label": (job.fares[0].label if job.fares else None),
            "amount": result.get("amount"),
            "currency": result.get("currency"),
        })
        if pause_at == "payment":
            logger.info("  瀏覽器保持開啟 %s 秒供人工接手...", pause_seconds)
            await page.wait_for_timeout(pause_seconds * 1000)

        return result


# ---------- helpers ----------

async def _fill_search_form(page: Page, trip: Trip, pax_count: int) -> None:
    """填華信搜尋表單。日期格式 YYYY/MM/DD。人數預設 1，>1 需要點 +。"""
    await page.select_option("#departureCity1", trip.origin)
    await page.wait_for_timeout(800)  # 等 arrivalCity1 動態 populate
    await page.select_option("#arrivalCity1", trip.destination)
    await page.wait_for_timeout(400)

    await page.evaluate(
        """({val}) => {
            const el = document.getElementById('deptDate4');
            if (el) {
                el.value = val;
                el.dispatchEvent(new Event('change', {bubbles:true}));
            }
        }""",
        {"val": trip.depart_date},  # YYYY/MM/DD
    )

    if pax_count > 1:
        # ADTShow2 預設 1，要點 (pax_count-1) 次 +
        for _ in range(pax_count - 1):
            await page.evaluate("() => setpeople_no('ADT', '1')")
            await page.wait_for_timeout(120)


async def _list_flights(page: Page) -> list[dict]:
    return await page.evaluate(
        """() => Array.from(document.querySelectorAll('.ticket-list .ticket-box')).map((b, i) => {
            const text = (sel) => b.querySelector(sel)?.innerText?.trim() || null;
            const bookable = b.querySelector('.buybt');
            const waitlist = b.querySelector('.buybt01');
            const btn = bookable || waitlist;
            const m = (btn?.getAttribute('onclick') || '').match(/(?:ShowFareInfo|doConfirm)\\((\\d+)\\)/);
            return {
                index: i,
                flight_no: text('.air-type p'),
                times: Array.from(b.querySelectorAll('.flight-time')).map(t => t.innerText.trim()),
                aircraft: text('.flight-icon3 p'),
                price2: text('.price2 p'),
                price3: text('.price3 p'),
                flight_id: m ? m[1] : null,
                bookable: !!bookable,
            };
        })"""
    )


def _pick_flight(bookable: list[dict], trip: Trip) -> dict:
    """套用 prefer_dep_time + KNH 時段限制。沒符合的丟 NoAvailabilityError。"""
    # 先過 KNH 時段限制（與立榮一致）
    def parse_hhmm(s: str) -> tuple[int, int] | None:
        s = (s or "").strip()
        if ":" not in s:
            return None
        try:
            h, m = s.split(":", 1)
            return (int(h), int(m))
        except ValueError:
            return None

    def dep_time(f):
        # times[0] 形如 "06:40起飛" 或 "06:40" — 取冒號前後 5 字
        t = f["times"][0] if f["times"] else ""
        return t[:5]  # "06:40"

    def in_period(t):
        if trip.prefer_period == "AM":
            return t[0] < 12
        if trip.prefer_period == "PM":
            return t[0] >= 12
        return True

    filtered = []
    for f in bookable:
        t = parse_hhmm(dep_time(f))
        if t is None:
            filtered.append(f)
            continue
        if trip.origin == "KNH" and t < (10, 30):
            continue
        if trip.destination == "KNH" and t >= (15, 0):
            continue
        if not in_period(t):
            continue
        filtered.append(f)
    if not filtered:
        raise NoAvailabilityError(
            f"[華信] {trip.depart_date} 無符合時段限制的可訂班次"
        )

    if trip.prefer_dep_time:
        for f in filtered:
            if dep_time(f) == trip.prefer_dep_time:
                return f
    return filtered[0]


async def _select_fare_in_modal(
    page: Page, flight_id: str, fare_name: str, qty: int
) -> None:
    """在 modal 內選票種數量。"""
    # 先打開 modal
    await page.evaluate("(fid) => ShowFareInfo(parseInt(fid))", flight_id)
    await page.wait_for_timeout(3500)  # 等 AJAX 與渲染

    result = await page.evaluate(
        """({fid, name, qty}) => {
            const sel = Array.from(document.querySelectorAll('#FareInfo select'))
                .find(el => el.name === name && el.classList.contains(String(fid)));
            if (!sel) {
                return {
                    ok: false,
                    reason: 'select not found',
                    available: Array.from(document.querySelectorAll('#FareInfo select')).map(s => s.name),
                };
            }
            const opt = Array.from(sel.options).find(o => o.value === String(qty));
            if (!opt) return { ok: false, reason: `qty ${qty} not selectable`, options: Array.from(sel.options).map(o => o.value) };
            sel.value = String(qty);
            sel.dispatchEvent(new Event('change', {bubbles: true}));
            return { ok: true };
        }""",
        {"fid": flight_id, "name": fare_name, "qty": qty},
    )
    if not result["ok"]:
        raise RuntimeError(f"[華信] 選票種失敗：{result}")
    await page.wait_for_timeout(800)


async def _fill_passenger_and_contact(page: Page, job: BookingJob) -> None:
    """填本國籍旅客 + 聯絡資料。"""
    pax = job.passengers[0]
    name = pax.full_name_zh or ""
    if not name:
        raise RuntimeError("[華信] 本國籍旅客必須有 full_name_zh")
    if not pax.id_number:
        raise RuntimeError("[華信] 本國籍旅客必須有身分證號")

    # 中文姓名拆姓 / 名（複姓不處理，先取首字當姓）
    last = name[0]
    first = name[1:] or name

    await page.evaluate(
        """(F) => {
            const set = (id, val) => {
                const el = document.getElementById(id);
                if (el) {
                    el.value = val;
                    el.dispatchEvent(new Event('input', {bubbles:true}));
                    el.dispatchEvent(new Event('change', {bubbles:true}));
                    el.dispatchEvent(new Event('blur', {bubbles:true}));
                }
            };
            // 本國籍 radio 預設 checked，無需動
            set('lastName1', F.last);
            set('firstName1', F.first);
            set('id1', F.id);
            set('contactName', F.contact_name);
            set('mobile', F.mobile);
            set('email', F.email);
        }""",
        {
            "last": last,
            "first": first,
            "id": pax.id_number,
            "contact_name": name,
            "mobile": job.contact.mobile_number,
            "email": job.contact.email,
        },
    )
    await page.wait_for_timeout(800)


register_provider(MandarinProvider())
