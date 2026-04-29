"""
實測：用 ddddocr 自動打 CAPTCHA，送出「金門 → 松山、2026/04/30、1 大人」搜尋。
用 headed 模式跑，方便人眼驗證。
會對立榮發一次真實查詢請求（不是訂位、不開票、無票務成本）。
"""
import asyncio
from pathlib import Path
from playwright.async_api import async_playwright
import ddddocr

URL = "https://www.uniair.com.tw/rwd/B2C/booking/ubk_search.aspx"
OUT_DIR = Path(__file__).resolve().parent.parent / "data"
OUT_DIR.mkdir(parents=True, exist_ok=True)

# 實測參數
DEP = "KNH"      # 金門
ARR = "TSA"      # 松山
TRIP_DATE = "2026/04/30"
# 航班偏好
PREFER_DEP_TIME = "08:55"

# 旅客資料
# 註：中華民國國籍時，立榮用單欄「全名」= LastName 放完整姓名，FirstName panel hide
PAX_FULLNAME = "汪志陽"
PAX_LASTNAME_EN = "Wang"       # 外籍備用
PAX_FIRSTNAME_EN = "Chih-Yang" # 外籍備用
PAX_TITLE_VALUE = "MR"         # ddl_Title 的 value: MR=先生 / MS=女士
PAX_BIRTHDAY = "1986/09/06"
PAX_ID_NO = "N124951855"

# 聯絡資料（真實）
# 國碼固定台灣 886，寫在 evaluate block 裡
# 電話非必填，留空
CONTACT_TEL_LOCATION = ""
CONTACT_TEL_NUMBER = ""
CONTACT_MOBILE_NUMBER = "975528011"
CONTACT_EMAIL = "henrywang906@qq.com"


async def set_val(page, element_id: str, value: str) -> None:
    """繞過 readonly / 特殊 input，直接寫 DOM value 並觸發 input+change。"""
    await page.evaluate(
        """({id, val}) => {
            const el = document.getElementById(id);
            if (!el) { console.warn('set_val: no element', id); return; }
            try { el.removeAttribute('readonly'); } catch(e){}
            const proto = Object.getPrototypeOf(el);
            const desc = Object.getOwnPropertyDescriptor(proto, 'value');
            if (desc && desc.set) desc.set.call(el, val); else el.value = val;
            el.dispatchEvent(new Event('input', {bubbles: true}));
            el.dispatchEvent(new Event('change', {bubbles: true}));
        }""",
        {"id": element_id, "val": value},
    )


async def solve_captcha(page, ocr: ddddocr.DdddOcr) -> str:
    img = await page.query_selector("img[id*='CaptchaImage']")
    if not img:
        raise RuntimeError("找不到 CAPTCHA 圖")
    png_bytes = await img.screenshot()
    code = ocr.classification(png_bytes)
    print(f"  CAPTCHA → {code}")
    return code


async def main():
    ocr = ddddocr.DdddOcr(show_ad=False)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=150)
        ctx = await browser.new_context(
            viewport={"width": 1280, "height": 900},
            locale="zh-TW",
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/129.0.0.0 Safari/537.36"
            ),
        )
        page = await ctx.new_page()

        print(f"→ 打開 {URL}")
        await page.goto(URL, wait_until="domcontentloaded")
        # 等頁面 JS + grecaptcha 跑完。reCAPTCHA v3 成功會設 hi_Captcha='N'
        print("→ 等 reCAPTCHA v3 驗證 (最多 8 秒)...")
        try:
            await page.wait_for_function(
                "() => { const el = document.getElementById('CPH_Body_hi_Captcha'); return el && el.value === 'N'; }",
                timeout=8000,
            )
            print("  ✓ reCAPTCHA v3 通過，hi_Captcha='N'（免 BotDetect）")
        except Exception:
            print("  ✗ reCAPTCHA v3 未通過或逾時，仍會嘗試用 ddddocr 打 BotDetect")

        # 1. 單程（預設應該就是單程，但顯式 click 保險）
        print("→ 選單程")
        await page.check("#CPH_Body_rb_TripType_OW")

        # 2. 出發地 / 目的地
        # ddl_DEP/ddl_ARR 是 UI select，沒 name → 不會送 server
        # 真正送 server 的是 hidden hi_DEP/hi_ARR，要手動同步
        print(f"→ 出發地 {DEP}、目的地 {ARR}")
        await page.select_option("#ddl_DEP", DEP)
        await page.select_option("#ddl_ARR", ARR)
        await page.evaluate(
            """({dep, arr}) => {
                const dDep = document.getElementById('CPH_Body_hi_DEP');
                const dArr = document.getElementById('CPH_Body_hi_ARR');
                if (dDep) { dDep.value = dep; dDep.dispatchEvent(new Event('change', {bubbles:true})); }
                if (dArr) { dArr.value = arr; dArr.dispatchEvent(new Event('change', {bubbles:true})); }
            }""",
            {"dep": DEP, "arr": ARR},
        )
        await page.wait_for_timeout(400)

        # 3. 日期
        print(f"→ 日期 {TRIP_DATE}")
        # 直接填 hidden + 顯示欄位，再觸發 change
        await page.evaluate(
            """({d}) => {
                const tb = document.getElementById('CPH_Body_tb_TRIP_DATE');
                const hi = document.getElementById('CPH_Body_hi_TRIP_DATE');
                if (tb) { tb.value = d; tb.dispatchEvent(new Event('change', {bubbles:true})); }
                if (hi) { hi.value = d; hi.dispatchEvent(new Event('change', {bubbles:true})); }
            }""",
            {"d": TRIP_DATE},
        )
        await page.wait_for_timeout(300)

        # 4. 人數（預設 1 大人 0 嬰兒，不動）

        # 5. CAPTCHA（只在 reCAPTCHA v3 沒過時才需要）
        hi_captcha = await page.evaluate(
            "() => document.getElementById('CPH_Body_hi_Captcha')?.value || ''"
        )
        if hi_captcha == "N":
            print("→ 跳過 BotDetect（reCAPTCHA v3 已通過）")
        else:
            print("→ 辨識 BotDetect CAPTCHA (ddddocr)")
            code = await solve_captcha(page, ocr)
            await page.fill("#CPH_Body_txt_CaptchaCode", code)
            await page.wait_for_timeout(300)

        # 6. 送出前截圖
        before = OUT_DIR / "before_submit.png"
        await page.screenshot(path=str(before), full_page=False)
        print(f"  送出前截圖: {before}")

        # 7. 送出：點真正的「搜尋」按鈕 #CPH_Body_btn_SelectFlight
        # 按鈕 onclick='of_Check()' 會做表單驗證，過了才 __doPostBack
        print("→ click 搜尋按鈕 #CPH_Body_btn_SelectFlight")
        await page.click("#CPH_Body_btn_SelectFlight")

        # 容錯等穩定：允許多次 navigation
        for attempt in range(8):
            try:
                await page.wait_for_load_state("networkidle", timeout=15000)
                await page.wait_for_timeout(1000)
                _ = await page.title()  # 成功讀到 = context 穩了
                break
            except Exception as e:
                print(f"  (等頁面穩定... 第 {attempt+1} 次: {type(e).__name__})")
                await page.wait_for_timeout(1000)

        new_url = page.url
        try:
            title = await page.title()
        except Exception:
            title = "(讀不到)"
        print(f"\n✓ 搜尋完成")
        print(f"  新 URL: {new_url}")
        print(f"  新 title: {title}")

        after = OUT_DIR / "after_submit.png"
        await page.screenshot(path=str(after), full_page=True)
        html = await page.content()
        (OUT_DIR / "after_submit.html").write_text(html, encoding="utf-8")

        # 8. 解析航班清單
        print("\n=== 航班清單 ===")
        flights = await page.evaluate(
            r"""() => {
                const rows = [];
                const items = document.querySelectorAll("[id^='CPH_Body_uc_SelectFlight_rpt_Flight_pnl_Item_']");
                items.forEach((it, i) => {
                    const idx = it.id.match(/_(\d+)$/)[1];
                    const no = document.getElementById('CPH_Body_uc_SelectFlight_rpt_Flight_lb_FlightNumber_' + idx)?.innerText?.trim() || '';
                    const dep = document.getElementById('CPH_Body_uc_SelectFlight_rpt_Flight_lb_DepTime_' + idx)?.innerText?.trim() || '';
                    const arr = document.getElementById('CPH_Body_uc_SelectFlight_rpt_Flight_lb_ArrTime_' + idx)?.innerText?.trim() || '';
                    const a = document.getElementById('CPH_Body_uc_SelectFlight_rpt_Flight_btn_SelectFlight_' + idx);
                    const cls = a?.className || '';
                    rows.push({ idx, no, dep, arr, disabled: cls.includes('disabled') });
                });
                return rows;
            }"""
        )
        for f in flights:
            flag = "❌ 不可訂" if f["disabled"] else "🟢 可訂"
            print(f"  [{f['idx']}] {f['no']}  {f['dep']} → {f['arr']}  {flag}")

        # 9. 選航班
        available = [f for f in flights if not f["disabled"]]
        if not available:
            print("\n✗ 沒有可訂航班，結束")
            await browser.close()
            return
        chosen = next((f for f in available if f["dep"] == PREFER_DEP_TIME), available[0])
        print(f"\n→ 選擇 {chosen['no']} {chosen['dep']}")

        await page.click(f"#CPH_Body_uc_SelectFlight_rpt_Flight_btn_SelectFlight_{chosen['idx']}")
        await page.wait_for_timeout(2000)

        # 容錯等頁面穩定
        for attempt in range(6):
            try:
                await page.wait_for_load_state("networkidle", timeout=12000)
                await page.wait_for_timeout(800)
                _ = await page.title()
                break
            except Exception:
                await page.wait_for_timeout(800)

        # 10. 下一頁：可能是票種選擇或行程確認
        url2 = page.url
        try:
            title2 = await page.title()
        except Exception:
            title2 = "(讀不到)"
        print(f"\n✓ 選完航班")
        print(f"  URL: {url2}")
        print(f"  title: {title2}")
        after2 = OUT_DIR / "after_select_flight.png"
        await page.screenshot(path=str(after2), full_page=True)
        html2 = await page.content()
        (OUT_DIR / "after_select_flight.html").write_text(html2, encoding="utf-8")
        print(f"  截圖: {after2}")
        print(f"  HTML: {len(html2)} bytes")

        # 11. 選票種（全票 = 一般區第 0 項）
        print("\n→ 選 全票 × 1")
        # 先看 select 的 options 值有哪些
        fare_opts = await page.evaluate(
            "() => Array.from(document.getElementById('CPH_Body_rpt_FareType_rpt_FareInfo_0_ddl_Num_0').options).map(o => ({v: o.value, t: o.text}))"
        )
        print(f"  全票 ddl_Num options: {fare_opts}")

        await page.select_option(
            "#CPH_Body_rpt_FareType_rpt_FareInfo_0_ddl_Num_0", "1"
        )
        # 觸發 change 以防 JS 監聽
        await page.evaluate(
            """() => {
                const el = document.getElementById('CPH_Body_rpt_FareType_rpt_FareInfo_0_ddl_Num_0');
                el.dispatchEvent(new Event('change', {bubbles: true}));
            }"""
        )
        await page.wait_for_timeout(800)

        # 12. 點「確認」
        print("→ click 確認 #CPH_Body_btn_NextStep")
        await page.click("#CPH_Body_btn_NextStep")
        await page.wait_for_timeout(2000)
        for _ in range(6):
            try:
                await page.wait_for_load_state("networkidle", timeout=12000)
                await page.wait_for_timeout(800)
                _t = await page.title()
                break
            except Exception:
                await page.wait_for_timeout(800)

        url3 = page.url
        try:
            title3 = await page.title()
        except Exception:
            title3 = "(讀不到)"
        print(f"\n✓ 確認票種完成")
        print(f"  URL: {url3}")
        print(f"  title: {title3}")
        after3 = OUT_DIR / "after_fare.png"
        await page.screenshot(path=str(after3), full_page=True)
        html3 = await page.content()
        (OUT_DIR / "after_fare.html").write_text(html3, encoding="utf-8")
        print(f"  截圖: {after3}")
        print(f"  HTML: {len(html3)} bytes")

        # 13. 行程確認頁 → 勾同意條款 + 點「下一步」進旅客資料頁
        print("\n→ 勾同意個資告知 #CPH_Body_cb_CheckTrem")
        await page.check("#CPH_Body_cb_CheckTrem")
        await page.wait_for_timeout(500)
        print("→ click 下一步 #CPH_Body_btn_NextStep（進旅客資料頁）")
        await page.click("#CPH_Body_btn_NextStep")
        await page.wait_for_timeout(2000)
        for _ in range(6):
            try:
                await page.wait_for_load_state("networkidle", timeout=12000)
                await page.wait_for_timeout(800)
                _t = await page.title()
                break
            except Exception:
                await page.wait_for_timeout(800)

        url4 = page.url
        print(f"\n✓ 進到：{url4}")
        after4 = OUT_DIR / "passenger_page.png"
        await page.screenshot(path=str(after4), full_page=True)
        html4 = await page.content()
        (OUT_DIR / "passenger_page.html").write_text(html4, encoding="utf-8")
        print(f"  截圖: {after4}")
        print(f"  HTML: {len(html4)} bytes")

        # 14. 填旅客資料
        print("\n→ 填旅客資料")
        # 稱謂 MR/MS
        await page.select_option(
            "#CPH_Body_rpt_PassengerList_ddl_Title_0", PAX_TITLE_VALUE
        )

        # 切國籍 TW（本國人）
        await page.evaluate(
            """() => {
                const tb = document.getElementById('CPH_Body_rpt_PassengerList_tb_Country_0');
                const hi = document.getElementById('CPH_Body_rpt_PassengerList_hi_Country_0');
                if (tb) { tb.value = '台灣 (TW)'; tb.removeAttribute('readonly'); }
                if (hi) {
                    hi.value = 'TW';
                    hi.dispatchEvent(new Event('change', {bubbles:true}));
                }
            }"""
        )
        await page.wait_for_timeout(1500)  # 等 panel collapse 動畫結束

        # 生日
        await page.evaluate(
            """({birthday}) => {
                const tb = document.getElementById('CPH_Body_rpt_PassengerList_tb_Birthday_0');
                const hi = document.getElementById('CPH_Body_rpt_PassengerList_hi_Birthday_0');
                if (tb) { tb.value = birthday; tb.removeAttribute('readonly'); tb.dispatchEvent(new Event('change', {bubbles:true})); }
                if (hi) { hi.value = birthday; hi.dispatchEvent(new Event('change', {bubbles:true})); }
            }""",
            {"birthday": PAX_BIRTHDAY},
        )

        # 身分證
        await set_val(page, "CPH_Body_rpt_PassengerList_tb_ID_NO_0", PAX_ID_NO)
        print(f"  身分證 {PAX_ID_NO} 已填入")

        # 勾旅客條款
        await page.check("#CPH_Body_rpt_PassengerList_cb_CheckTrem_0")

        # 聯絡資訊
        # 電話完全不填時，連 National 也不設，避免觸發「電話格式錯誤」
        print("→ 填聯絡資訊")
        tel_filled = bool(CONTACT_TEL_NUMBER)
        await page.evaluate(
            """({telFilled}) => {
                // 手機（必填）
                const t2 = document.getElementById('CPH_Body_tb_Contact_Mobile_National');
                const h2 = document.getElementById('CPH_Body_hi_Contact_Mobile_National');
                if (t2) { t2.removeAttribute('readonly'); t2.value = '台灣 (886)'; t2.dispatchEvent(new Event('change', {bubbles:true})); }
                if (h2) { h2.value = '886'; h2.dispatchEvent(new Event('change', {bubbles:true})); }
                // 電話（只在要填時才設）
                if (telFilled) {
                    const t1 = document.getElementById('CPH_Body_tb_Contact_TEL_National');
                    const h1 = document.getElementById('CPH_Body_hi_Contact_TEL_National');
                    if (t1) { t1.removeAttribute('readonly'); t1.value = '台灣 (886)'; t1.dispatchEvent(new Event('change', {bubbles:true})); }
                    if (h1) { h1.value = '886'; h1.dispatchEvent(new Event('change', {bubbles:true})); }
                }
            }""",
            {"telFilled": tel_filled},
        )
        if CONTACT_TEL_LOCATION:
            await set_val(page, "CPH_Body_tb_Contact_TEL_Location", CONTACT_TEL_LOCATION)
        if CONTACT_TEL_NUMBER:
            await set_val(page, "CPH_Body_tb_Contact_TEL_Number", CONTACT_TEL_NUMBER)
        await set_val(page, "CPH_Body_tb_Contact_Mobile_Number", CONTACT_MOBILE_NUMBER)
        await set_val(page, "CPH_Body_tb_Email", CONTACT_EMAIL)

        # 姓名 — 最後填，避免 Country 切換後的 collapse 動畫 reset 值
        # 用 click + type 模擬真實打字，觸發完整 key/input/blur 事件
        print(f"  姓名用 type 模擬打字：{PAX_FULLNAME}")
        last_sel = "#CPH_Body_rpt_PassengerList_tb_LastName_0"
        first_sel = "#CPH_Body_rpt_PassengerList_tb_FirstName_0"
        # 清空再輸入
        await page.click(last_sel)
        await page.evaluate(f"() => {{ const el = document.querySelector('{last_sel}'); if (el) el.value = ''; }}")
        await page.focus(last_sel)
        await page.type(last_sel, PAX_FULLNAME, delay=50)
        # 觸發 blur（離開欄位）讓 validator 跑
        await page.evaluate(f"() => document.querySelector('{last_sel}').blur()")
        await page.wait_for_timeout(400)

        # 確認姓名真的寫進去了
        ln_val = await page.evaluate(f"() => document.querySelector('{last_sel}').value")
        fn_visible = await page.evaluate(
            f"() => {{ const el = document.querySelector('{first_sel}'); return el ? !!el.offsetParent : false; }}"
        )
        print(f"  LastName 實際值 = {ln_val!r}, FirstName 可見 = {fn_visible}")
        if fn_visible:
            # 外籍分支（保險：雖然 TW 本來就該 hide，但若還顯示就填英文保底）
            print("  FirstName 仍可見，回退填英文姓名")
            await page.focus(last_sel)
            await page.evaluate(f"() => {{ const el = document.querySelector('{last_sel}'); el.value = ''; el.dispatchEvent(new Event('input',{{bubbles:true}})); }}")
            await page.type(last_sel, PAX_LASTNAME_EN, delay=50)
            await page.click(first_sel)
            await page.type(first_sel, PAX_FIRSTNAME_EN, delay=50)
            await page.evaluate(f"() => document.querySelector('{first_sel}').blur()")

        await page.wait_for_timeout(500)

        # 15. 點「下一步」進付款頁
        print("→ click 下一步（進付款頁）")
        filled_shot = OUT_DIR / "passenger_filled.png"
        await page.screenshot(path=str(filled_shot), full_page=True)
        print(f"  填完截圖: {filled_shot}")

        await page.click("#CPH_Body_btn_NextStep")
        await page.wait_for_timeout(2000)

        # 立榮可能跳確認提示 (例：出生年月日/證照效期不符)，點「確認送出」繼續
        try:
            confirm_btn = await page.query_selector("#CPH_Body_btn_Confirm")
            if confirm_btn and await confirm_btn.is_visible():
                print("  偵測到確認提示彈框 → 自動點「確認送出」")
                await confirm_btn.click()
                await page.wait_for_timeout(2000)
        except Exception as e:
            print(f"  (確認彈框處理: {e})")

        for _ in range(6):
            try:
                await page.wait_for_load_state("networkidle", timeout=12000)
                await page.wait_for_timeout(800)
                _t = await page.title()
                break
            except Exception:
                await page.wait_for_timeout(800)

        url5 = page.url
        print(f"\n✓ 進到：{url5}")
        final_shot = OUT_DIR / "payment_page.png"
        await page.screenshot(path=str(final_shot), full_page=True)
        html5 = await page.content()
        (OUT_DIR / "payment_page.html").write_text(html5, encoding="utf-8")
        print(f"  截圖: {final_shot}")
        print(f"  HTML: {len(html5)} bytes")

        # 檢查是否有錯誤
        errors = await page.evaluate(
            """() => {
                const texts = [];
                document.querySelectorAll('[data-role=error_msg], .error, [id*=ErrorMessage]').forEach(e => {
                    const t = (e.innerText || '').trim();
                    if (t) texts.push(t);
                });
                return texts;
            }"""
        )
        if errors:
            print("\n⚠️ 表單訊息：")
            for t in errors[:10]:
                print(f"    - {t}")

        print("\n瀏覽器保持開啟 60 秒讓你檢查，不送出任何訂位。")
        await page.wait_for_timeout(60000)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
