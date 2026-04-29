"""
打開搜尋頁、切到「來回」模式，dump 新出現的欄位。
不送出任何搜尋請求、不消耗 CAPTCHA。
"""
import asyncio
import json
from pathlib import Path
from playwright.async_api import async_playwright

URL = "https://www.uniair.com.tw/rwd/B2C/booking/ubk_search.aspx"
OUT_DIR = Path(__file__).resolve().parent.parent / "data"


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        ctx = await browser.new_context(viewport={"width": 1280, "height": 900})
        page = await ctx.new_page()
        await page.goto(URL, wait_until="domcontentloaded")
        await page.wait_for_timeout(1500)

        # 先 dump OW 狀態所有可見輸入欄位
        def snap_js():
            return r"""() => {
                const pick = (el) => ({
                    tag: el.tagName.toLowerCase(),
                    type: el.type || null,
                    id: el.id || null,
                    name: el.name || null,
                    visible: el.offsetParent !== null,
                    readonly: !!el.readOnly,
                });
                const nodes = [
                    ...document.querySelectorAll('input'),
                    ...document.querySelectorAll('select'),
                    ...document.querySelectorAll('textarea'),
                ];
                return nodes.map(pick).filter(n => n.id || n.name);
            }"""

        before = await page.evaluate(snap_js())
        print(f"=== OW 模式可見欄位 ({sum(1 for f in before if f['visible'])} visible) ===")

        # 切到來回：label 沒有 for，用 :has 定位 or 直接點含 input 的 label
        await page.click("label:has(#CPH_Body_rb_TripType_RT)")
        await page.wait_for_timeout(1500)

        after = await page.evaluate(snap_js())
        print(f"=== RT 模式可見欄位 ({sum(1 for f in after if f['visible'])} visible) ===")

        # 比對差異：哪些欄位新變 visible
        before_vis = {f["id"] or f["name"] for f in before if f["visible"]}
        after_vis = {f["id"] or f["name"] for f in after if f["visible"]}

        new_visible = after_vis - before_vis
        hidden_now = before_vis - after_vis

        print(f"\n→ 切 RT 後新可見欄位（{len(new_visible)} 個）:")
        for f in after:
            key = f["id"] or f["name"]
            if key in new_visible:
                print(f"  + {f['tag']:8s} type={str(f['type']):10s} id={str(f['id'])[:50]:50s} readonly={f['readonly']}")

        print(f"\n→ 切 RT 後變隱藏欄位（{len(hidden_now)} 個）:")
        for f in before:
            key = f["id"] or f["name"]
            if key in hidden_now:
                print(f"  - {f['tag']:8s} id={str(f['id'])[:50]}")

        # 截圖 RT 模式
        shot = OUT_DIR / "rt_mode.png"
        await page.screenshot(path=str(shot), full_page=False)
        print(f"\nRT 模式截圖: {shot}")

        # dump RT 模式完整 HTML 備用
        html = await page.content()
        (OUT_DIR / "search_page_rt.html").write_text(html, encoding="utf-8")
        print(f"RT 模式 HTML: {OUT_DIR / 'search_page_rt.html'} ({len(html)} bytes)")

        await page.wait_for_timeout(2000)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
