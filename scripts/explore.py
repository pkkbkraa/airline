"""
探路：打開立榮訂票頁，dump 表單結構 + 抓 CAPTCHA 圖。
不送出任何訂位請求。
"""
import asyncio
import json
from pathlib import Path
from playwright.async_api import async_playwright

URL = "https://www.uniair.com.tw/rwd/B2C/booking/ubk_search.aspx"
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "captcha_samples"
OUT_DIR.mkdir(parents=True, exist_ok=True)


async def dump_form(page):
    fields = await page.evaluate(
        """() => {
            const pick = (el) => ({
                tag: el.tagName.toLowerCase(),
                type: el.type || null,
                name: el.name || null,
                id: el.id || null,
                value: el.value || null,
                placeholder: el.placeholder || null,
                visible: !!(el.offsetParent || el.tagName === 'INPUT' && el.type === 'hidden'),
            });
            const nodes = [
                ...document.querySelectorAll('input'),
                ...document.querySelectorAll('select'),
                ...document.querySelectorAll('textarea'),
                ...document.querySelectorAll('button'),
            ];
            return nodes.map(pick);
        }"""
    )
    forms = await page.evaluate(
        """() => Array.from(document.forms).map(f => ({
            name: f.name, id: f.id, action: f.action, method: f.method
        }))"""
    )
    return {"forms": forms, "fields": fields}


async def snap_captcha(page, idx: int):
    # BotDetectCaptcha 的圖通常是 <img id="...CaptchaImage"> 或相關 selector
    candidates = await page.query_selector_all("img")
    for img in candidates:
        src = await img.get_attribute("src") or ""
        alt = await img.get_attribute("alt") or ""
        img_id = await img.get_attribute("id") or ""
        if "captcha" in (src + alt + img_id).lower() or "botdetect" in (src + alt + img_id).lower():
            out = OUT_DIR / f"captcha_{idx:02d}.png"
            await img.screenshot(path=str(out))
            return {"id": img_id, "src": src, "saved": str(out)}
    return None


async def reload_captcha(page):
    # 有 reload 按鈕的話點一下換圖
    btn = await page.query_selector("a#BDC_ReloadIcon_uc_Captcha_ctl_captcha, a[id*='ReloadIcon']")
    if btn:
        await btn.click()
        await page.wait_for_timeout(800)
        return True
    return False


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        ctx = await browser.new_context(viewport={"width": 1280, "height": 900})
        page = await ctx.new_page()
        print(f"→ 打開 {URL}")
        await page.goto(URL, wait_until="domcontentloaded")
        await page.wait_for_timeout(2000)

        # 1. dump 表單結構
        struct = await dump_form(page)
        print("\n=== FORMS ===")
        print(json.dumps(struct["forms"], indent=2, ensure_ascii=False))
        print(f"\n=== FIELDS ({len(struct['fields'])}) ===")
        visible_fields = [f for f in struct["fields"] if f.get("name") or f.get("id")]
        for f in visible_fields:
            print(f"  {f['tag']:8s} type={str(f['type']):12s} id={str(f['id'])[:40]:40s} name={str(f['name'])[:40]}")

        # 2. 抓 10 張 CAPTCHA
        print("\n=== CAPTCHA 樣本 ===")
        for i in range(10):
            info = await snap_captcha(page, i)
            if info:
                print(f"  [{i}] {info['saved']}  (img id={info['id']})")
            else:
                print(f"  [{i}] 找不到 CAPTCHA img")
                break
            if i < 9:
                if not await reload_captcha(page):
                    print("  (沒有 reload 按鈕，停止)")
                    break

        # 3. 存整頁 HTML 給事後分析
        html = await page.content()
        (OUT_DIR.parent / "search_page.html").write_text(html, encoding="utf-8")
        print(f"\n→ 整頁 HTML 已存 data/search_page.html ({len(html)} bytes)")

        print("\n✓ 探路完成（沒有送出任何訂位）。瀏覽器留著看 5 秒後關閉。")
        await page.wait_for_timeout(5000)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
