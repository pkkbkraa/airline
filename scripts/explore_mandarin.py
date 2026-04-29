"""
Phase B 探勘：打開華信航空訂票頁。
不送出任何訂位請求。

用法：
    python scripts/explore_mandarin.py            # headless dump
    python scripts/explore_mandarin.py --headed   # 顯示瀏覽器並停 60 秒
    python scripts/explore_mandarin.py --inspect  # 只 dump 機場選項與重點欄位
"""
import argparse
import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright

URL = "https://www.mandarin-airlines.com/b2c/bookingnpurchase"
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "mandarin_explore"
OUT_DIR.mkdir(parents=True, exist_ok=True)


async def dump_full(page):
    return await page.evaluate(
        """() => {
            const visibleHint = (el) => {
                if (el.type === 'hidden') return 'hidden';
                const r = el.getBoundingClientRect();
                return (r.width > 0 && r.height > 0) ? 'visible' : 'offscreen';
            };
            const fieldPick = (el) => ({
                tag: el.tagName.toLowerCase(),
                type: el.type || null,
                name: el.name || null,
                id: el.id || null,
                placeholder: el.placeholder || null,
                value: (el.value || '').slice(0, 80),
                visibility: visibleHint(el),
                aria: el.getAttribute('aria-label') || null,
            });
            const fields = [
                ...document.querySelectorAll('input,select,textarea,button')
            ].map(fieldPick);
            const forms = Array.from(document.forms).map(f => ({
                name: f.name, id: f.id, action: f.action, method: f.method,
            }));
            const selectOptions = (id) => {
                const el = document.getElementById(id);
                if (!el || el.tagName !== 'SELECT') return null;
                return Array.from(el.options).map(o => ({
                    value: o.value, text: o.textContent.trim(), selected: o.selected,
                }));
            };
            return {
                meta: { url: location.href, title: document.title },
                forms, fields,
                airports: {
                    departureCity1: selectOptions('departureCity1'),
                    arrivalCity1: selectOptions('arrivalCity1'),
                },
                tripOptions: {
                    trip_oneway: !!document.getElementById('trip_oneway'),
                    trip_return: !!document.getElementById('trip_return'),
                },
                captchaHints: {
                    cf_turnstile_response: !!document.getElementById('cf_turnstile_response'),
                    turnstile_widgets: document.querySelectorAll('.cf-turnstile').length,
                    cf_iframe: document.querySelectorAll('iframe[src*="challenges.cloudflare.com"]').length,
                },
                form1Action: document.getElementById('form1')?.action || null,
            };
        }"""
    )


async def main(headed: bool, inspect_only: bool):
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=not headed)
        ctx = await browser.new_context(
            viewport={"width": 1366, "height": 900},
            locale="zh-TW",
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
        )
        page = await ctx.new_page()
        print(f"→ 打開 {URL}")
        await page.goto(URL, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(4000)
        try:
            await page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass

        d = await dump_full(page)
        (OUT_DIR / "structure.json").write_text(
            json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        await page.screenshot(path=str(OUT_DIR / "search_page.png"), full_page=True)
        (OUT_DIR / "search_page.html").write_text(await page.content(), encoding="utf-8")

        print("\n=== form1 action ===")
        print(d["form1Action"])

        print("\n=== 行程類型 radio ===", d["tripOptions"])

        print("\n=== CAPTCHA 線索 ===", d["captchaHints"])

        print("\n=== 出發機場（departureCity1） ===")
        for o in d["airports"]["departureCity1"] or []:
            print(f"  {o['value']:6s}  {o['text']}")

        print("\n=== 目的機場（arrivalCity1，依預設依賴出發地，可能空） ===")
        for o in d["airports"]["arrivalCity1"] or []:
            print(f"  {o['value']:6s}  {o['text']}")

        if inspect_only:
            await browser.close()
            return

        if headed:
            print("\n(headed: 停 60s 讓你手動探索)")
            await page.wait_for_timeout(60000)
        await browser.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--inspect", action="store_true")
    args = ap.parse_args()
    asyncio.run(main(args.headed, args.inspect))
