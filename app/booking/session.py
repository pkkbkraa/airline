"""Playwright session 啟動與 context manager。"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator, Tuple

from playwright.async_api import Browser, Page, async_playwright

from app import config


@asynccontextmanager
async def booking_session(headless: bool | None = None) -> AsyncIterator[Tuple[Browser, Page]]:
    """啟動瀏覽器 + 新頁面，並在結束時自動關閉。"""
    h = config.HEADLESS if headless is None else headless
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=h, slow_mo=config.SLOW_MO_MS)
        ctx = await browser.new_context(
            viewport=config.VIEWPORT,
            locale="zh-TW",
            user_agent=config.USER_AGENT,
        )
        page = await ctx.new_page()
        try:
            yield browser, page
        finally:
            await browser.close()
