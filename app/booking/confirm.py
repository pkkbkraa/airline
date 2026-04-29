"""Step 3: ubk_confirm-itinerary.aspx — 行程確認頁（勾個資告知 + 下一步）。"""
from __future__ import annotations

from playwright.async_api import Page

from .utils import wait_stable


async def accept_and_next(page: Page) -> None:
    await page.check("#CPH_Body_cb_CheckTrem")
    await page.wait_for_timeout(400)
    await page.click("#CPH_Body_btn_NextStep")
    await wait_stable(page)
