"""Step 1: ubk_search.aspx — 填搜尋條件 + 送出。"""
from __future__ import annotations

import logging

from playwright.async_api import Page

from app import config
from app.models import BookingJob
from .captcha import (
    reload_botdetect,
    solve_and_fill_if_needed,
    solve_botdetect,
)
from .utils import wait_stable

logger = logging.getLogger(__name__)

# OCR 經常會錯字，過去全靠 worker cooldown 重整個流程，搶票會卡很久。
# 改在 submit 階段直接 reload + 再辨識，連續失敗 N 次才放棄交給 worker。
CAPTCHA_RETRY_MAX = 4


async def open_search_page(page: Page) -> None:
    await page.goto(config.URL_SEARCH, wait_until="domcontentloaded")
    await page.wait_for_timeout(600)


async def fill_search_form(page: Page, job: BookingJob) -> None:
    """填搜尋條件（支援 OW/RT）。"""
    # 單/來回
    if job.trip_type == "RT":
        # label 沒有 for 屬性，用 :has 選
        await page.click("label:has(#CPH_Body_rb_TripType_RT)")
        await page.wait_for_timeout(800)
    # 否則 OW 是預設 (checked)，不用動

    dep = job.outbound.origin
    arr = job.outbound.destination

    # 出發地/目的地：ddl_DEP / ddl_ARR 只是 UI，送 server 的是 hi_DEP / hi_ARR
    await page.select_option("#ddl_DEP", dep)
    await page.select_option("#ddl_ARR", arr)
    await page.evaluate(
        """({dep, arr}) => {
            const d = document.getElementById('CPH_Body_hi_DEP');
            const a = document.getElementById('CPH_Body_hi_ARR');
            if (d) { d.value = dep; d.dispatchEvent(new Event('change', {bubbles:true})); }
            if (a) { a.value = arr; a.dispatchEvent(new Event('change', {bubbles:true})); }
        }""",
        {"dep": dep, "arr": arr},
    )

    # 日期
    # 立榮 hi_TRIP_DATE 在 RT 時 JS 用 .split('-') 解析
    # → 所以 hidden 值必須是 "YYYY/MM/DD-YYYY/MM/DD"（無空格）
    # → 顯示值 tb_TRIP_DATE 在畫面上通常有空格 "YYYY/MM/DD - YYYY/MM/DD" 給人看
    if job.trip_type == "OW":
        tb_value = job.outbound.depart_date
        hi_value = job.outbound.depart_date
    else:
        tb_value = f"{job.outbound.depart_date} - {job.inbound.depart_date}"
        hi_value = f"{job.outbound.depart_date}-{job.inbound.depart_date}"

    await page.evaluate(
        """({tb_val, hi_val}) => {
            const tb = document.getElementById('CPH_Body_tb_TRIP_DATE');
            const hi = document.getElementById('CPH_Body_hi_TRIP_DATE');
            if (tb) { tb.value = tb_val; tb.dispatchEvent(new Event('change', {bubbles:true})); }
            if (hi) { hi.value = hi_val; hi.dispatchEvent(new Event('change', {bubbles:true})); }
        }""",
        {"tb_val": tb_value, "hi_val": hi_value},
    )

    # 人數：預設 1 大人 0 嬰兒，若 job 有多旅客要改
    pax_adult = len([p for p in job.passengers if True])  # 先假設都是成人
    if pax_adult != 1:
        await page.evaluate(
            """({n}) => {
                const setv = (id, v) => {
                    const el = document.getElementById(id);
                    if (el) { el.value = v; el.dispatchEvent(new Event('change', {bubbles:true})); }
                };
                setv('CPH_Body_tb_PaxNumAdult', String(n));
                setv('CPH_Body_hi_PaxNumAdult', String(n));
            }""",
            {"n": pax_adult},
        )


async def submit_search(page: Page) -> None:
    """過 CAPTCHA + 點搜尋鈕。OCR 錯時就近 reload + 重辨識，避免上層 cooldown 重啟。"""
    # 第一次嘗試：用 reCAPTCHA v3 快路；不通過才填 BotDetect
    await solve_and_fill_if_needed(page)
    await page.click("#CPH_Body_btn_SelectFlight")
    await wait_stable(page)
    if "ubk_search" not in page.url:
        return

    # 留在搜尋頁 = 被擋。reCAPTCHA v3 通常已經通過，所以 inline 重試
    # 只針對 BotDetect OCR 錯字的情況；這裡不用再等 reCAPTCHA。
    for attempt in range(1, CAPTCHA_RETRY_MAX):
        logger.info("[search] 送出被擋（attempt=%s），reload + 重辨識 CAPTCHA", attempt)
        if not await reload_botdetect(page):
            # 沒 reload 按鈕 → 直接重新辨識同一張
            await page.wait_for_timeout(200)
        try:
            code = await solve_botdetect(page)
            await page.fill("#CPH_Body_txt_CaptchaCode", code)
        except Exception as e:
            logger.warning("[search] 重辨識失敗：%s", e)
            await page.wait_for_timeout(300)
            continue
        await page.click("#CPH_Body_btn_SelectFlight")
        await wait_stable(page)
        if "ubk_search" not in page.url:
            return

    debug_png = config.SCREENSHOTS_DIR / "search_rejected.png"
    await page.screenshot(path=str(debug_png), full_page=True)
    debug_html = config.SCREENSHOTS_DIR / "search_rejected.html"
    debug_html.write_text(await page.content(), encoding="utf-8")
    raise RuntimeError(
        f"搜尋連續 {CAPTCHA_RETRY_MAX} 次沒送出成功。截圖: {debug_png}"
    )
