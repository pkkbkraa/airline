"""
Phase B 探勘 step 4：搜 TSA→KNH 2026/05/26（應該有票），
找出可訂的航班、點一次 doConfirm()，捕捉下一頁結構。
不填任何旅客資料、不送出任何訂位。

用法：
    python scripts/explore_mandarin_pick.py             # headless
    python scripts/explore_mandarin_pick.py --headed    # 看實體瀏覽器
"""
import argparse
import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright

URL = "https://www.mandarin-airlines.com/b2c/bookingnpurchase"
TARGET_DATE = "2026/05/26"
ORIGIN = "TSA"
DEST = "KNH"
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "mandarin_explore"
OUT_DIR.mkdir(parents=True, exist_ok=True)


async def list_flights(page):
    """從 SearchFlight 頁抓所有 .ticket-box，回傳結構化清單。

    華信兩種按鈕：
      .buybt01 + onclick=doConfirm(N)      → 沒票（候補）
      .buybt   + onclick=ShowFareInfo(N)   → 有票（開票種 modal）
    """
    return await page.evaluate(
        """() => {
            const boxes = document.querySelectorAll('.ticket-list .ticket-box');
            return Array.from(boxes).map((b, idx) => {
                const text = (sel) => b.querySelector(sel)?.innerText?.trim() || null;
                const bookable = b.querySelector('.buybt');         // 有票
                const waitlist = b.querySelector('.buybt01');       // 沒票
                const btn = bookable || waitlist;
                const onclick = btn?.getAttribute('onclick') || '';
                const fnoMatch = onclick.match(/(?:ShowFareInfo|doConfirm)\\((\\d+)\\)/);
                return {
                    index: idx,
                    flight_no: text('.air-type p'),
                    times: Array.from(b.querySelectorAll('.flight-time')).map(t => t.innerText.trim()),
                    aircraft: text('.flight-icon3 p'),
                    price2: text('.price2 p'),
                    price3: text('.price3 p'),
                    onclick,
                    flight_id: fnoMatch ? fnoMatch[1] : null,
                    bookable: !!bookable,
                };
            });
        }"""
    )


async def main(headed: bool):
    print(f"目標：{ORIGIN}→{DEST} {TARGET_DATE}")
    print(f"模式：{'headed' if headed else 'headless'}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=not headed,
            slow_mo=400 if headed else 0,
        )
        ctx = await browser.new_context(
            viewport={"width": 1366, "height": 900},
            locale="zh-TW",
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
        )
        page = await ctx.new_page()

        nav_log = []
        page.on("framenavigated", lambda f: nav_log.append(("nav", f.url)))

        # 1. 搜尋
        print(f"\n→ 開搜尋頁")
        await page.goto(URL, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(3000)

        await page.select_option("#departureCity1", ORIGIN)
        await page.wait_for_timeout(800)
        await page.select_option("#arrivalCity1", DEST)
        await page.wait_for_timeout(400)
        await page.evaluate(
            """({val}) => {
                const el = document.getElementById('deptDate4');
                el.value = val;
                el.dispatchEvent(new Event('change', {bubbles:true}));
            }""",
            {"val": TARGET_DATE},
        )

        print("→ 點 #querybtn")
        await page.click("#querybtn")
        try:
            await page.wait_for_url(lambda u: "SearchFlight" in u, timeout=20000)
        except Exception:
            print("  (未跳轉到 SearchFlight)")
        await page.wait_for_timeout(3000)

        # 2. 列航班
        flights = await list_flights(page)
        print(f"\n=== 共 {len(flights)} 班航班 ===")
        for f in flights:
            mark = "[可訂]" if f["bookable"] else "[候補]"
            print(
                f"  {mark} #{f['index']} {f['flight_no']:8s} "
                f"{f['times'][0] if f['times'] else '-':10s}"
                f"→{f['times'][1] if len(f['times'])>1 else '-':10s} "
                f"price2={f['price2']:8s} price3={f['price3']:8s}"
            )

        # 存下航班列表頁
        await page.screenshot(
            path=str(OUT_DIR / "list_0526.png"), full_page=True
        )
        (OUT_DIR / "list_0526.html").write_text(
            await page.content(), encoding="utf-8"
        )
        (OUT_DIR / "flights_0526.json").write_text(
            json.dumps(flights, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        print("→ 已存 list_0526.png/.html, flights_0526.json")

        # 3. 找一個可訂的班次點 ShowFareInfo（開票種 modal）
        bookable = [f for f in flights if f["bookable"] and f["flight_id"]]
        if not bookable:
            print("\n⚠ 沒有任何可訂班次（全部 候補）")
            await browser.close()
            return

        target = bookable[0]
        print(f"\n→ 第一班可訂：{target['flight_no']} {target['times'][0]} (id={target['flight_id']})")
        print("  呼叫 ShowFareInfo() 開票種 modal、等 AJAX response")

        # 監聽 _ShowFareInfo AJAX
        modal_html = {"value": None}

        async def capture_response(resp):
            if "_ShowFareInfo" in resp.url:
                try:
                    modal_html["value"] = await resp.text()
                    print(f"  ← _ShowFareInfo response 收到 ({len(modal_html['value'])} bytes)")
                except Exception as e:
                    print(f"  ← response read 失敗: {e}")

        page.on("response", capture_response)

        await page.evaluate(
            "(fid) => ShowFareInfo(parseInt(fid))",
            target["flight_id"],
        )
        # 等 AJAX 完成
        await page.wait_for_timeout(4000)

        next_state = await page.evaluate(
            """() => ({
                url: location.href,
                fareInfoHtml: document.getElementById('FareInfo')?.innerHTML?.length || 0,
                ticketModalVisible: getComputedStyle(document.getElementById('ticket-modal') || {}).display !== 'none',
                visibleModals: Array.from(document.querySelectorAll('.modal'))
                    .filter(m => getComputedStyle(m).display !== 'none')
                    .map(m => m.id),
                fareSelectors: Array.from(document.querySelectorAll('#FareInfo select, #FareInfo input'))
                    .map(el => ({
                        tag: el.tagName.toLowerCase(),
                        type: el.type,
                        id: el.id,
                        name: el.name,
                        classes: el.className,
                        value: (el.value || '').slice(0, 40),
                    })),
            })"""
        )
        print(f"\n=== ShowFareInfo 後狀態 ===")
        print(json.dumps(next_state, indent=2, ensure_ascii=False))

        await page.screenshot(path=str(OUT_DIR / "after_showFareInfo.png"), full_page=True)
        (OUT_DIR / "after_showFareInfo.html").write_text(
            await page.content(), encoding="utf-8"
        )
        if modal_html["value"]:
            (OUT_DIR / "fare_modal_ajax.html").write_text(
                modal_html["value"], encoding="utf-8"
            )
            print(f"→ AJAX modal HTML 存 fare_modal_ajax.html ({len(modal_html['value'])} bytes)")
        print("→ 整頁已存 after_showFareInfo.png/.html")

        print(f"\n=== nav log ===")
        for entry in nav_log:
            print(f"  {entry}")

        if headed:
            print("\n(瀏覽器停 20 秒讓你看)")
            await page.wait_for_timeout(20000)
        await browser.close()
        print("\n✓ 完成。沒有送出任何訂位。")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    asyncio.run(main(args.headed))
