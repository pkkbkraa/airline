"""BotDetect CAPTCHA 辨識。"""
from __future__ import annotations

import ddddocr
from playwright.async_api import Page

_ocr: ddddocr.DdddOcr | None = None


def get_ocr() -> ddddocr.DdddOcr:
    global _ocr
    if _ocr is None:
        _ocr = ddddocr.DdddOcr(show_ad=False)
    return _ocr


async def is_recaptcha_passed(page: Page) -> bool:
    """判斷 reCAPTCHA v3 是否通過（通過時 hi_Captcha='N'）。"""
    val = await page.evaluate(
        "() => document.getElementById('CPH_Body_hi_Captcha')?.value || ''"
    )
    return val == "N"


async def reload_botdetect(page: Page) -> bool:
    """點 BotDetect 換圖按鈕；找不到就回 False。"""
    btn = await page.query_selector("a[id*='ReloadIcon']")
    if not btn:
        return False
    try:
        await btn.click()
    except Exception:
        return False
    await page.wait_for_timeout(400)
    return True


async def wait_for_recaptcha(page: Page, timeout_ms: int = 8000) -> bool:
    """等 reCAPTCHA v3 把 hi_Captcha 設成 'N'。回傳是否通過。"""
    try:
        await page.wait_for_function(
            "() => { const el = document.getElementById('CPH_Body_hi_Captcha');"
            " return el && el.value === 'N'; }",
            timeout=timeout_ms,
        )
        return True
    except Exception:
        return False


async def solve_botdetect(page: Page) -> str:
    """抓 BotDetect CAPTCHA 圖 + 用 ddddocr 辨識。"""
    img = await page.query_selector("img[id*='CaptchaImage']")
    if not img:
        raise RuntimeError("找不到 CAPTCHA 圖")
    png = await img.screenshot()
    return get_ocr().classification(png)


async def solve_and_fill_if_needed(page: Page) -> tuple[bool, str | None]:
    """
    回傳 (是否需要填 CAPTCHA, 填入的值)。
    reCAPTCHA v3 通過時回傳 (False, None)，否則填 BotDetect。
    """
    passed = await wait_for_recaptcha(page)
    if passed:
        return (False, None)
    code = await solve_botdetect(page)
    await page.fill("#CPH_Body_txt_CaptchaCode", code)
    return (True, code)
