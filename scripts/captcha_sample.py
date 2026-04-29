"""
抓 20 張 CAPTCHA 樣本測 ddddocr 辨識率。
改用「重新整理頁面」換圖，確保抓到不同的 CAPTCHA。
"""
import asyncio
from pathlib import Path
from typing import Optional
from playwright.async_api import async_playwright
import ddddocr

URL = "https://www.uniair.com.tw/rwd/B2C/booking/ubk_search.aspx"
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "captcha_samples"
OUT_DIR.mkdir(parents=True, exist_ok=True)

N = 20


async def grab_one(page, idx: int) -> Optional[Path]:
    img = await page.query_selector("img[id*='CaptchaImage']")
    if not img:
        return None
    out = OUT_DIR / f"sample_{idx:02d}.png"
    await img.screenshot(path=str(out))
    return out


async def main():
    # 先抓 N 張
    paths = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        ctx = await browser.new_context(viewport={"width": 1280, "height": 900})
        page = await ctx.new_page()

        for i in range(N):
            await page.goto(URL, wait_until="domcontentloaded")
            await page.wait_for_timeout(600)
            out = await grab_one(page, i)
            if out:
                paths.append(out)
                print(f"  抓到 {out.name}")
            else:
                print(f"  [{i}] 找不到 CAPTCHA")
        await browser.close()

    # 跑 ddddocr
    print("\n=== ddddocr 辨識結果 ===")
    ocr = ddddocr.DdddOcr(show_ad=False)
    for p in paths:
        with open(p, "rb") as f:
            result = ocr.classification(f.read())
        print(f"  {p.name}: {result}")


if __name__ == "__main__":
    asyncio.run(main())
