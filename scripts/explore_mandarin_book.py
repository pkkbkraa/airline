"""
Phase B 探勘 step 5+：選 1 張全票 → 點確定 → 走完到付款頁前停。
不會實際完成付款。會用合法格式假資料。

每一頁都 dump 結構與截圖供 Phase C 用。
"""
import argparse
import asyncio
import json
from datetime import date, timedelta
from pathlib import Path

from playwright.async_api import async_playwright

URL = "https://www.mandarin-airlines.com/b2c/bookingnpurchase"
TARGET_DATE = "2026/05/26"
ORIGIN = "TSA"
DEST = "KNH"
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "mandarin_explore"
OUT_DIR.mkdir(parents=True, exist_ok=True)

# 合法格式假資料（不會通過信用卡驗證、純粹用來走流程）
FAKE = {
    "name_zh": "測試一二",
    "id": "A123456789",   # 合法 checksum 的測試 ID（公開常見）
    "birthday": "1985/01/02",
    "mobile": "0900000001",
    "email": "test@example.com",
    "title": "MR",
}


async def dump_page_structure(page, label, save_prefix):
    """記下當前頁面所有可填表單欄位與按鈕，供 Phase C 設計 selectors。"""
    info = await page.evaluate(
        """() => {
            const visibleHint = (el) => {
                if (el.type === 'hidden') return 'hidden';
                const r = el.getBoundingClientRect();
                return (r.width > 0 && r.height > 0) ? 'visible' : 'offscreen';
            };
            return {
                url: location.href,
                title: document.title,
                stepText: document.querySelector('.step-active p')?.innerText || null,
                visibleHeadings: Array.from(document.querySelectorAll('h1,h2,h3')).map(h => h.innerText.trim()).filter(Boolean).slice(0, 10),
                bodyTextSnippet: (document.body?.innerText || '').slice(0, 800),
                fields: Array.from(document.querySelectorAll('input,select,textarea,button')).map(el => ({
                    tag: el.tagName.toLowerCase(),
                    type: el.type || null,
                    name: el.name || null,
                    id: el.id || null,
                    classes: el.className || null,
                    placeholder: el.placeholder || null,
                    value: (el.value || '').slice(0, 80),
                    visibility: visibleHint(el),
                    required: el.required,
                    aria: el.getAttribute('aria-label') || null,
                    text: (el.tagName === 'BUTTON') ? el.innerText.trim().slice(0, 40) : null,
                })).filter(f => (f.name || f.id || f.aria) && f.visibility !== 'offscreen'),
            };
        }"""
    )
    (OUT_DIR / f"{save_prefix}.json").write_text(
        json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    await page.screenshot(path=str(OUT_DIR / f"{save_prefix}.png"), full_page=True)
    (OUT_DIR / f"{save_prefix}.html").write_text(await page.content(), encoding="utf-8")
    print(f"\n=== [{label}] {info['url']} ===")
    print(f"  step: {info['stepText']}")
    print(f"  headings: {info['visibleHeadings']}")
    print(f"  fields ({len(info['fields'])}):")
    for f in info["fields"]:
        print(
            f"    {f['tag']:8s} type={str(f['type'] or ''):10s} "
            f"vis={f['visibility']:8s} "
            f"id={str(f['id'] or '')[:32]:32s} "
            f"name={str(f['name'] or '')[:30]:30s} "
            f"req={'Y' if f['required'] else ' '} "
            f"text={f['text'] or ''}"
        )
    return info


async def main(headed: bool):
    print(f"目標：{ORIGIN}→{DEST} {TARGET_DATE}（會走到付款頁前停）")
    print(f"模式：{'headed' if headed else 'headless'}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=not headed, slow_mo=300 if headed else 0,
        )
        ctx = await browser.new_context(
            viewport={"width": 1366, "height": 900},
            locale="zh-TW",
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
        )
        page = await ctx.new_page()
        nav_log = []
        page.on("framenavigated", lambda f: nav_log.append(("nav", f.url)))

        # === Step 1: 搜尋 ===
        await page.goto(URL, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(3000)
        await page.select_option("#departureCity1", ORIGIN)
        await page.wait_for_timeout(800)
        await page.select_option("#arrivalCity1", DEST)
        await page.wait_for_timeout(400)
        await page.evaluate(
            "({val}) => { const el = document.getElementById('deptDate4'); el.value = val; el.dispatchEvent(new Event('change', {bubbles:true})); }",
            {"val": TARGET_DATE},
        )
        await page.click("#querybtn")
        await page.wait_for_url(lambda u: "SearchFlight" in u, timeout=20000)
        await page.wait_for_timeout(3000)

        # === Step 2: 找一個可訂班 ===
        flights = await page.evaluate(
            """() => Array.from(document.querySelectorAll('.ticket-list .ticket-box')).map(b => {
                const buy = b.querySelector('.buybt');
                const m = (buy?.getAttribute('onclick') || '').match(/ShowFareInfo\\((\\d+)\\)/);
                return { flight_no: b.querySelector('.air-type p')?.innerText, fid: m ? m[1] : null };
            }).filter(f => f.fid)"""
        )
        if not flights:
            print("⚠ 沒有可訂班次，停止")
            await browser.close()
            return
        target = flights[0]
        print(f"→ 選班：{target['flight_no']} (id={target['fid']})")

        # === Step 3: 開票種 modal、選 1 張 Y（全票）===
        await page.evaluate("(fid) => ShowFareInfo(parseInt(fid))", target["fid"])
        await page.wait_for_timeout(3500)

        # 在 select[name="Y"][class="<flightNo>"] 改成 1
        result = await page.evaluate(
            """(fid) => {
                // class 是純數字（1269），CSS selector 不能用 .1269，所以用 JS filter
                const sel = Array.from(document.querySelectorAll('#FareInfo select[name="Y"]'))
                    .find(el => el.classList.contains(String(fid)));
                if (!sel) return { ok: false, reason: 'select not found', allSelects: Array.from(document.querySelectorAll('#FareInfo select')).map(s => ({name: s.name, classes: s.className})) };
                const opt = Array.from(sel.options).find(o => o.value === '1') || sel.options[1];
                sel.value = opt.value;
                sel.dispatchEvent(new Event('change', {bubbles: true}));
                return { ok: true, name: sel.name, picked: sel.value, optionsCount: sel.options.length };
            }""",
            target["fid"],
        )
        print(f"→ 選 Y 票 1 張：{result}")
        await page.wait_for_timeout(800)

        # === Step 4: 點 modal 內 #confirmbtn （doSubmit）===
        print("→ 點 #confirmbtn (doSubmit)")
        confirm_clicked = await page.evaluate(
            """(fid) => {
                const btn = document.getElementById('confirmbtn');
                if (!btn) return { ok: false };
                // 直接呼叫 onclick；btn 是 div，click() 不會 trigger onclick
                if (typeof doSubmit === 'function') {
                    doSubmit(parseInt(fid));
                    return { ok: true, called: 'doSubmit' };
                }
                btn.click();
                return { ok: true, called: 'click' };
            }""",
            target["fid"],
        )
        print(f"  {confirm_clicked}")

        # 等可能跳頁
        try:
            await page.wait_for_url(
                lambda u: "SearchFlight" not in u and "bookingnpurchase" not in u.lower(),
                timeout=20000,
            )
        except Exception:
            print("  (URL 沒明顯變動，繼續觀察)")

        await page.wait_for_timeout(5000)
        await dump_page_structure(page, "FlightConfirm 頁", "after_doSubmit")

        # === Step 6: 在 FlightConfirm 頁勾同意 + 點下一步 → 旅客頁 ===
        if "FlightConfirm" in page.url:
            print("\n→ 勾 #iagreetext + 觸發 doSubmit() (form1.submit)")
            await page.evaluate(
                """() => {
                    const cb = document.getElementById('iagreetext');
                    if (cb) {
                        cb.checked = true;
                        cb.dispatchEvent(new Event('change', {bubbles:true}));
                    }
                    if (typeof doSubmit === 'function') doSubmit();
                }"""
            )
            try:
                await page.wait_for_url(lambda u: "FlightConfirm" not in u, timeout=20000)
            except Exception:
                print("  (URL 沒變)")
            await page.wait_for_timeout(5000)
            await dump_page_structure(page, "旅客頁", "after_passenger_page_load")

        # === Step 7: 填假旅客資料 + 送出 → 付款頁 ===
        if "PassengerInput" in page.url:
            print("\n→ 填假旅客資料")
            await page.evaluate(
                """(F) => {
                    const set = (id, val) => {
                        const el = document.getElementById(id);
                        if (el) {
                            el.value = val;
                            el.dispatchEvent(new Event('input', {bubbles:true}));
                            el.dispatchEvent(new Event('change', {bubbles:true}));
                            el.dispatchEvent(new Event('blur', {bubbles:true}));
                        }
                    };
                    // 本國籍預設已勾，無需動
                    set('lastName1', F.last);
                    set('firstName1', F.first);
                    set('id1', F.id);
                    set('contactName', F.last + F.first);
                    set('mobile', F.mobile);
                    set('email', F.email);
                }""",
                {
                    "last": "測",
                    "first": "試一",
                    "id": FAKE["id"],
                    "mobile": FAKE["mobile"],
                    "email": FAKE["email"],
                },
            )
            await page.wait_for_timeout(800)

            print("→ 觸發 doSubmit() (psgForm.submit)")
            await page.evaluate(
                "() => { if (typeof doSubmit === 'function') doSubmit(); }"
            )

            try:
                await page.wait_for_url(
                    lambda u: "PassengerInput" not in u, timeout=20000
                )
            except Exception:
                print("  (URL 沒變，可能驗證失敗)")

            await page.wait_for_timeout(5000)
            await dump_page_structure(page, "送旅客資料後", "after_passenger_submit")

        if headed:
            print("\n(headed: 停 30 秒讓你看)")
            await page.wait_for_timeout(30000)
        await browser.close()
        print("\n✓ 結束。沒有提交任何旅客資料、沒有付款。")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    asyncio.run(main(args.headed))
