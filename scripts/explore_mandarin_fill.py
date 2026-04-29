"""
Phase B 探勘 step 2：填華信搜尋表單但不送出，純觀察 DOM 互動。
- radio 用 JS 直接設（label 包住 input 看不見，click 不到）
- arrivalCity1 看選了出發地後動態 populate 的清單
"""
import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright

URL = "https://www.mandarin-airlines.com/b2c/bookingnpurchase"
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "mandarin_explore"
OUT_DIR.mkdir(parents=True, exist_ok=True)


async def snap(page, label):
    state = await page.evaluate(
        """() => {
            const v = (id) => document.getElementById(id)?.value ?? null;
            const sel = (id) => {
                const el = document.getElementById(id);
                if (!el || el.tagName !== 'SELECT') return null;
                return Array.from(el.options).map(o => ({ value: o.value, text: o.textContent.trim() }));
            };
            return {
                hidden: {
                    DepartureCity: v('DepartureCity'),
                    ArrivalCity: v('ArrivalCity'),
                    DepartureDate: v('DepartureDate'),
                    ReturnDate: v('ReturnDate'),
                    ItinType: v('ItinType'),
                    PassengerNo: v('PassengerNo'),
                    InfantNo: v('InfantNo'),
                    cf_turnstile_response: v('cf_turnstile_response'),
                },
                visible: {
                    departureCity1: v('departureCity1'),
                    arrivalCity1: v('arrivalCity1'),
                    deptDate4: v('deptDate4'),
                    rtDeptDate1: v('rtDeptDate1'),
                    rtRetDate1: v('rtRetDate1'),
                    trip_oneway: document.getElementById('trip_oneway')?.checked,
                    trip_return: document.getElementById('trip_return')?.checked,
                },
                arrivalOptions: sel('arrivalCity1'),
                turnstile_widgets: document.querySelectorAll('.cf-turnstile').length,
                cf_iframe: document.querySelectorAll('iframe[src*="challenges.cloudflare.com"]').length,
            };
        }"""
    )
    print(f"\n=== {label} ===")
    print(json.dumps(state, indent=2, ensure_ascii=False))
    return state


async def set_radio(page, radio_id):
    await page.evaluate(
        """(id) => {
            const el = document.getElementById(id);
            if (!el) return;
            el.checked = true;
            el.dispatchEvent(new Event('change', {bubbles:true}));
            el.dispatchEvent(new Event('click', {bubbles:true}));
        }""",
        radio_id,
    )
    await page.wait_for_timeout(800)


async def set_date(page, input_id, value):
    """填日期欄（type=search）並 fire input/change。"""
    await page.evaluate(
        """({id, val}) => {
            const el = document.getElementById(id);
            if (!el) return;
            el.value = val;
            el.dispatchEvent(new Event('input', {bubbles:true}));
            el.dispatchEvent(new Event('change', {bubbles:true}));
        }""",
        {"id": input_id, "val": value},
    )
    await page.wait_for_timeout(400)


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        ctx = await browser.new_context(
            viewport={"width": 1366, "height": 900},
            locale="zh-TW",
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
        )
        page = await ctx.new_page()
        await page.goto(URL, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(4000)

        await snap(page, "初始")

        # OW 流程
        print("\n→ 選出發地 TSA（看 arrivalCity1 動態 populate）")
        await page.select_option("#departureCity1", "TSA")
        await page.wait_for_timeout(1200)
        s1 = await snap(page, "選 TSA 後")

        # 各機場可選清單
        TSA_arrivals = [(o["value"], o["text"]) for o in (s1.get("arrivalOptions") or []) if o["value"]]
        print(f"\n→ TSA 出發可飛：{TSA_arrivals}")

        print("\n→ 選目的地 KHH")
        try:
            await page.select_option("#arrivalCity1", "KHH")
            await page.wait_for_timeout(800)
            await snap(page, "選 KHH 後")
        except Exception as e:
            print(f"  selOpt KHH 失敗: {e}")

        # 試填日期
        print("\n→ set deptDate4 = 2026/05/01")
        await set_date(page, "deptDate4", "2026/05/01")
        await snap(page, "填 deptDate4 後")

        # 切 RT 試
        print("\n→ 切 trip_return（用 JS）")
        await set_radio(page, "trip_return")
        await snap(page, "切 RT 後")

        print("\n→ 設 rtDeptDate1=2026/05/05, rtRetDate1=2026/05/08")
        await set_date(page, "rtDeptDate1", "2026/05/05")
        await set_date(page, "rtRetDate1", "2026/05/08")
        await snap(page, "RT 日期都填了")

        # 找華信常見的 arrival 對應每一個 origin
        print("\n=== 各出發地 → 可飛目的地清單 ===")
        # 重新 reload 比較乾淨
        await page.goto(URL, wait_until="domcontentloaded")
        await page.wait_for_timeout(3000)
        all_origins = await page.evaluate(
            """() => Array.from(document.querySelectorAll('#departureCity1 option'))
                .map(o => o.value).filter(v => v)"""
        )
        for o in all_origins:
            await page.select_option("#departureCity1", o)
            await page.wait_for_timeout(700)
            arrivals = await page.evaluate(
                """() => Array.from(document.querySelectorAll('#arrivalCity1 option'))
                    .map(o => ({value: o.value, text: o.textContent.trim()})).filter(x => x.value)"""
            )
            print(f"  {o}: {[a['value'] for a in arrivals]}")

        await page.screenshot(path=str(OUT_DIR / "filled_no_submit.png"), full_page=True)
        await browser.close()
        print("\n✓ 完成（沒送出）")


if __name__ == "__main__":
    asyncio.run(main())
