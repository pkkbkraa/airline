"""
Phase B 探勘 step 3：實際送出一次華信搜尋（OW、TSA→KNH、明確未來日期），
觀察跳轉 URL、是否被 Cloudflare Turnstile 擋下。

只送一次，出狀況立刻截圖停止。不會做任何訂位動作。

用法：
    python scripts/explore_mandarin_submit.py             # headless
    python scripts/explore_mandarin_submit.py --headed    # 開實體瀏覽器、慢動作
"""
import argparse
import asyncio
from datetime import date, timedelta
from pathlib import Path

from playwright.async_api import async_playwright

URL = "https://www.mandarin-airlines.com/b2c/bookingnpurchase"
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "mandarin_explore"
OUT_DIR.mkdir(parents=True, exist_ok=True)


async def main(headed: bool):
    target_date = (date.today() + timedelta(days=21)).strftime("%Y/%m/%d")
    print(f"目標日期：{target_date}（今天 +21 天，預期應該有航班）")
    print(f"模式：{'headed (你會看到瀏覽器)' if headed else 'headless'}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=not headed,
            slow_mo=600 if headed else 0,
        )
        ctx = await browser.new_context(
            viewport={"width": 1366, "height": 900},
            locale="zh-TW",
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
        )
        page = await ctx.new_page()

        # 監聽所有 navigation 和 response
        nav_log = []
        page.on("framenavigated", lambda f: nav_log.append(("nav", f.url)))
        page.on(
            "response",
            lambda r: nav_log.append(
                ("resp", r.url, r.status)
            ) if "BookingNPurchase" in r.url or "challenges.cloudflare" in r.url else None,
        )

        await page.goto(URL, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(3000)

        # 1. 選出發/目的地 + 等 dropdown populate
        await page.select_option("#departureCity1", "TSA")
        await page.wait_for_timeout(800)
        await page.select_option("#arrivalCity1", "KNH")
        await page.wait_for_timeout(400)

        # 2. 填日期（visible）
        await page.evaluate(
            """({val}) => {
                const el = document.getElementById('deptDate4');
                if (el) {
                    el.value = val;
                    el.dispatchEvent(new Event('input', {bubbles:true}));
                    el.dispatchEvent(new Event('change', {bubbles:true}));
                }
            }""",
            {"val": target_date},
        )

        # 3. dump 送出前的狀態
        before = await page.evaluate(
            """() => ({
                ItinType: document.getElementById('ItinType')?.value,
                DepartureCity: document.getElementById('DepartureCity')?.value,
                ArrivalCity: document.getElementById('ArrivalCity')?.value,
                DepartureDate: document.getElementById('DepartureDate')?.value,
                cf_turnstile_response: document.getElementById('cf_turnstile_response')?.value,
                ADTShow2: document.getElementById('ADTShow2')?.innerText,
                CNNShow2: document.getElementById('CNNShow2')?.innerText,
            })"""
        )
        print(f"\n送出前狀態：{before}")

        # 4. 點搜尋按鈕（觸發 CheckSubmit）
        print("\n→ 點 #querybtn 觸發 CheckSubmit")
        try:
            await page.click("#querybtn")
        except Exception as e:
            print(f"  click failed: {e}")

        # 5. 等可能的跳轉
        try:
            await page.wait_for_url(
                lambda u: "SearchFlight" in u or "challenges.cloudflare" in u,
                timeout=20000,
            )
        except Exception:
            print("  → 沒等到 URL 變動")

        await page.wait_for_timeout(5000)

        # 6. 結果
        final = await page.evaluate(
            """() => ({
                url: location.href,
                title: document.title,
                hasTurnstile: document.querySelectorAll('.cf-turnstile, iframe[src*="challenges.cloudflare"]').length,
                bodyLen: document.body?.innerHTML?.length,
                hasError: document.body?.innerText?.includes('錯誤') || document.body?.innerText?.includes('驗證'),
            })"""
        )
        print(f"\n=== 結果 ===")
        print(f"URL: {final['url']}")
        print(f"Title: {final['title']}")
        print(f"Turnstile widget 出現: {final['hasTurnstile']}")
        print(f"body 含「錯誤」或「驗證」: {final['hasError']}")
        print(f"body 長度: {final['bodyLen']}")

        await page.screenshot(
            path=str(OUT_DIR / "after_submit.png"), full_page=True
        )
        (OUT_DIR / "after_submit.html").write_text(
            await page.content(), encoding="utf-8"
        )

        print(f"\n=== nav/response log（最後 30 條）===")
        for entry in nav_log[-30:]:
            print(f"  {entry}")

        if headed:
            print("\n(瀏覽器停 15 秒讓你看清楚再關閉)")
            await page.wait_for_timeout(15000)
        await browser.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    asyncio.run(main(args.headed))
