"""Step 4: ubk_passenger-detail.aspx — 填旅客資料 + 聯絡資料。"""
from __future__ import annotations

from playwright.async_api import Page

from app.models import Contact, Passenger
from .utils import set_val, wait_stable


async def fill_passenger(page: Page, idx: int, pax: Passenger) -> None:
    """填單一旅客（repeater index=idx）。"""
    prefix = "CPH_Body_rpt_PassengerList"

    # 稱謂
    await page.select_option(f"#{prefix}_ddl_Title_{idx}", pax.title)

    # 國籍
    await page.evaluate(
        """({idx, nat, prefix}) => {
            const tb = document.getElementById(`${prefix}_tb_Country_${idx}`);
            const hi = document.getElementById(`${prefix}_hi_Country_${idx}`);
            const display = nat === 'TW' ? '台灣 (TW)' : nat;
            if (tb) { tb.value = display; tb.removeAttribute('readonly'); }
            if (hi) { hi.value = nat; hi.dispatchEvent(new Event('change', {bubbles:true})); }
        }""",
        {"idx": idx, "nat": pax.nationality, "prefix": prefix},
    )
    await page.wait_for_timeout(1200)  # 等 panel collapse 動畫

    # 生日（readonly）
    await page.evaluate(
        """({idx, d, prefix}) => {
            const tb = document.getElementById(`${prefix}_tb_Birthday_${idx}`);
            const hi = document.getElementById(`${prefix}_hi_Birthday_${idx}`);
            if (tb) { tb.value = d; tb.removeAttribute('readonly'); tb.dispatchEvent(new Event('change', {bubbles:true})); }
            if (hi) { hi.value = d; hi.dispatchEvent(new Event('change', {bubbles:true})); }
        }""",
        {"idx": idx, "d": pax.birthday, "prefix": prefix},
    )

    # 身分證 / 護照
    if pax.nationality == "TW":
        await set_val(page, f"{prefix}_tb_ID_NO_{idx}", pax.id_number or "")
    else:
        await set_val(page, f"{prefix}_tb_Passport_{idx}", pax.passport or "")

    # 旅客條款
    await page.check(f"#{prefix}_cb_CheckTrem_{idx}")

    # 姓名 — 最後填，用 type 模擬打字，避免 Country collapse 動畫 reset
    last_sel = f"#{prefix}_tb_LastName_{idx}"
    first_sel = f"#{prefix}_tb_FirstName_{idx}"

    if pax.nationality == "TW":
        await page.click(last_sel)
        await page.evaluate(f"() => {{ const el = document.querySelector('{last_sel}'); if (el) el.value = ''; }}")
        await page.focus(last_sel)
        await page.type(last_sel, pax.full_name_zh or "", delay=50)
        await page.evaluate(f"() => document.querySelector('{last_sel}').blur()")
    else:
        await page.click(last_sel)
        await page.type(last_sel, pax.last_name_en or "", delay=50)
        await page.click(first_sel)
        await page.type(first_sel, pax.first_name_en or "", delay=50)
        await page.evaluate(f"() => document.querySelector('{first_sel}').blur()")


async def fill_contact(page: Page, contact: Contact) -> None:
    """填聯絡資料。電話不填時 National 也不設，避免觸發格式錯誤。"""
    tel_filled = bool(contact.tel_number)
    await page.evaluate(
        """({telFilled}) => {
            // 手機（必填）
            const t2 = document.getElementById('CPH_Body_tb_Contact_Mobile_National');
            const h2 = document.getElementById('CPH_Body_hi_Contact_Mobile_National');
            if (t2) { t2.removeAttribute('readonly'); t2.value = '台灣 (886)'; t2.dispatchEvent(new Event('change', {bubbles:true})); }
            if (h2) { h2.value = '886'; h2.dispatchEvent(new Event('change', {bubbles:true})); }
            if (telFilled) {
                const t1 = document.getElementById('CPH_Body_tb_Contact_TEL_National');
                const h1 = document.getElementById('CPH_Body_hi_Contact_TEL_National');
                if (t1) { t1.removeAttribute('readonly'); t1.value = '台灣 (886)'; t1.dispatchEvent(new Event('change', {bubbles:true})); }
                if (h1) { h1.value = '886'; h1.dispatchEvent(new Event('change', {bubbles:true})); }
            }
        }""",
        {"telFilled": tel_filled},
    )
    if contact.tel_location:
        await set_val(page, "CPH_Body_tb_Contact_TEL_Location", contact.tel_location)
    if contact.tel_number:
        await set_val(page, "CPH_Body_tb_Contact_TEL_Number", contact.tel_number)
    if contact.tel_ext:
        await set_val(page, "CPH_Body_tb_Contact_TEL_EXT", contact.tel_ext)
    # 使用者習慣輸入 0975528011；立榮是 886 + 975528011（去掉 leading 0）
    mobile_for_api = contact.mobile_number.lstrip("0")
    await set_val(page, "CPH_Body_tb_Contact_Mobile_Number", mobile_for_api)
    await set_val(page, "CPH_Body_tb_Email", contact.email)


async def submit_passenger(page: Page) -> None:
    """送出旅客資料頁。若遇到『出生年月日/證照效期不符』確認框，自動點確認送出。"""
    await page.click("#CPH_Body_btn_NextStep")
    await page.wait_for_timeout(2000)

    # 可能彈出確認框
    confirm_btn = await page.query_selector("#CPH_Body_btn_Confirm")
    if confirm_btn and await confirm_btn.is_visible():
        await confirm_btn.click()
        await page.wait_for_timeout(2000)

    await wait_stable(page)
