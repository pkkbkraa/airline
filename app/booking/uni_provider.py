"""立榮航空 provider —— 包裝現有的 search/select_flight/confirm/passenger/payment 模組。"""
from __future__ import annotations

import logging
from typing import Optional

from playwright.async_api import Page

from app import config
from app.booking import confirm, passenger, payment, search, select_flight
from app.booking.base import (
    BookingProvider,
    PauseAt,
    ProgressCallback,
    register_provider,
)
from app.models import BookingJob

logger = logging.getLogger(__name__)


class UniProvider(BookingProvider):
    name = "uni"
    display_name = "立榮航空"

    async def run_to_payment(
        self,
        page: Page,
        job: BookingJob,
        *,
        pause_at: PauseAt = "payment",
        pause_seconds: int = 60,
        progress: Optional[ProgressCallback] = None,
    ) -> dict:
        emit = progress or (lambda stage, data: None)
        result: dict = {"snapshots": {}, "flights": {}}

        emit("search_start", {})
        logger.info("→ [立榮] Step 1: 搜尋頁")
        await search.open_search_page(page)
        await search.fill_search_form(page, job)
        if pause_at == "search":
            await page.wait_for_timeout(pause_seconds * 1000)
            return result
        await search.submit_search(page)
        logger.info("  搜尋完成：%s", page.url)

        emit("select_flight_start", {})
        logger.info("→ [立榮] Step 2: 選航班 + 票種")
        flight_result = await select_flight.select_flights(page, job)
        result["flights"] = {
            "outbound": flight_result["outbound"].__dict__ if flight_result["outbound"] else None,
            "inbound": flight_result["inbound"].__dict__ if flight_result["inbound"] else None,
        }
        if pause_at == "flight":
            await page.wait_for_timeout(pause_seconds * 1000)
            return result

        emit("confirm_start", {})
        logger.info("→ [立榮] Step 3: 行程確認")
        await confirm.accept_and_next(page)
        if pause_at == "confirm":
            await page.wait_for_timeout(pause_seconds * 1000)
            return result

        emit("passenger_start", {})
        logger.info("→ [立榮] Step 4: 旅客 + 聯絡資料")
        for i, pax in enumerate(job.passengers):
            await passenger.fill_passenger(page, i, pax)
        await passenger.fill_contact(page, job.contact)
        if pause_at == "passenger":
            await page.wait_for_timeout(pause_seconds * 1000)
            return result
        await passenger.submit_passenger(page)

        logger.info("→ [立榮] Step 5: 付款頁（暫停等人工處理）")
        result["snapshots"]["payment"] = await payment.snapshot(
            page, config.SCREENSHOTS_DIR, f"payment_{job.id or 'job'}"
        )
        if not await payment.at_payment_page(page):
            logger.warning("  ⚠️ 沒到付款頁，實際 URL: %s", page.url)
        amt = await payment.try_extract_amount(page)
        if amt:
            logger.info("  ✓ 抓到金額：%s %s", amt["currency"], amt["amount"])
            result["amount"] = amt["amount"]
            result["currency"] = amt["currency"]

        # 集齊資訊後再發 payment_ready，TG 通知才能帶起飛時間/金額
        out = flight_result["outbound"]
        emit("payment_ready", {
            "dep_time": out.dep_time if out else None,
            "flight_no": out.flight_no if out else None,
            "fare_label": (job.fares[0].label if job.fares else None),
            "amount": result.get("amount"),
            "currency": result.get("currency"),
        })

        if pause_at == "payment":
            logger.info("  瀏覽器保持開啟 %s 秒供人工接手...", pause_seconds)
            try:
                # 等使用者完成付款（URL 跳到 ubk_completed.aspx）
                await page.wait_for_url(
                    lambda u: "ubk_completed" in u.lower(),
                    timeout=pause_seconds * 1000,
                )
                # 偵測到付款完成
                logger.info("  ✓ 偵測到付款完成頁：%s", page.url)
                await page.wait_for_timeout(1500)  # 給頁面完全 render
                result["snapshots"]["completed"] = await payment.snapshot(
                    page, config.SCREENSHOTS_DIR, f"completed_{job.id or 'job'}"
                )
                pnr = await payment.try_extract_pnr(page)
                if pnr:
                    logger.info("  ✓ 抓到 PNR：%s", pnr)
                    result["pnr"] = pnr
                else:
                    logger.info("  （未自動抓到 PNR，使用者可從截圖補填）")
                result["payment_completed"] = True
            except Exception:
                # timeout 表示使用者沒在窗口期間完成；不算錯
                logger.info("  使用者未在 %s 秒內完成付款", pause_seconds)
                result["payment_completed"] = False

        return result


register_provider(UniProvider())
