"""Step 5: ubk_payment-detail.aspx — 停在付款頁（人工接手）；
付款完成後 URL 會跳到 ubk_completed.aspx，由本模組偵測並嘗試抓 PNR。"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from playwright.async_api import Page


async def at_payment_page(page: Page) -> bool:
    return "payment-detail" in page.url


async def at_completed_page(page: Page) -> bool:
    return "ubk_completed" in page.url.lower()


async def snapshot(page: Page, out_dir: Path, prefix: str = "payment") -> dict:
    """截圖 + 存 HTML 供 debug。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    png = out_dir / f"{prefix}.png"
    html = out_dir / f"{prefix}.html"
    await page.screenshot(path=str(png), full_page=True)
    html.write_text(await page.content(), encoding="utf-8")
    return {"png": str(png), "html": str(html), "url": page.url}


# 立榮 PNR 通常 6 碼大寫英數，常見標籤：訂位代號 / 訂位編號 / PNR / Booking Reference
_PNR_LABELS = ["訂位代號", "訂位編號", "PNR", "Booking Reference", "代號"]
_PNR_PATTERN = re.compile(r"\b([A-Z0-9]{6})\b")


# 金額顯示的常見 label（兩家航空、付款頁與完成頁）。順序＝優先序。
_AMOUNT_LABELS = ["總金額", "應付金額", "總計", "票價總計", "Grand Total", "Total"]
_AMOUNT_NUM = re.compile(r"([0-9][0-9,]*(?:\.[0-9]+)?)")
_CURRENCY_PATTERN = re.compile(r"\b(TWD|NTD|NT\$|USD|JPY|HKD|RMB|CNY|EUR)\b", re.I)


def _normalize_amount(s: str) -> Optional[str]:
    """'2,137' / 'NT$ 2,137' → '2137.00'；抓不到回 None。"""
    if not s:
        return None
    m = _AMOUNT_NUM.search(s.replace(" ", ""))
    if not m:
        return None
    try:
        return f"{float(m.group(1).replace(',', '')):.2f}"
    except ValueError:
        return None


async def try_extract_amount(page: Page) -> Optional[dict]:
    """從付款頁抓總金額 + 幣別。回傳 {'amount': '2137.00', 'currency': 'TWD'} 或 None。

    抓取策略：
      1. 立榮已知 id：CPH_Body_lb_OC_FareAmount / CPH_Body_lb_OC_Currency
      2. id 含 'TotalAmount'/'FareAmount' 的 element 旁的數字
      3. 找 label 文字（總金額/應付金額/...），向後 80 字內的第一個數字 + 幣別
    """
    # (1) 立榮明確 id
    info = await page.evaluate(
        """() => {
            const amt = document.getElementById('CPH_Body_lb_OC_FareAmount');
            const cur = document.getElementById('CPH_Body_lb_OC_Currency');
            if (amt) return { amount: (amt.innerText||'').trim(), currency: (cur?.innerText||'').trim() };
            return null;
        }"""
    )
    if info and info.get("amount"):
        amt = _normalize_amount(info["amount"])
        if amt:
            return {"amount": amt, "currency": info.get("currency") or "TWD"}

    # (2) id 含 TotalAmount/FareAmount 的 element 內文
    info = await page.evaluate(
        """() => {
            const cands = document.querySelectorAll(
              "[id*='FareAmount'], [id*='TotalAmount'], [id*='GrandTotal'], [id*='Amount']"
            );
            for (const el of cands) {
                const v = (el.innerText || el.value || '').trim();
                if (/[0-9]/.test(v)) return { text: v };
            }
            return null;
        }"""
    )
    if info and info.get("text"):
        amt = _normalize_amount(info["text"])
        if amt:
            return {"amount": amt, "currency": "TWD"}

    # (3) label-proximity (純文字)
    body_text = await page.evaluate("() => document.body?.innerText || ''")
    for label in _AMOUNT_LABELS:
        idx = body_text.find(label)
        if idx < 0:
            continue
        chunk = body_text[idx + len(label): idx + len(label) + 80]
        amt = _normalize_amount(chunk)
        if not amt:
            continue
        cur_match = _CURRENCY_PATTERN.search(chunk)
        currency = cur_match.group(1).upper() if cur_match else "TWD"
        if currency == "NT$":
            currency = "TWD"
        return {"amount": amt, "currency": currency}
    return None


async def try_extract_pnr(page: Page) -> Optional[str]:
    """從完成頁嘗試抓 PNR；找不到回傳 None（不算錯，使用者可手動補）。

    策略：
      1. 先找常見 element id 含 'PNR' / 'BookingReference' 的 input/span
      2. 找頁面上 label 接近的 6 碼大寫英數字
    """
    # (1) id-based
    pnr = await page.evaluate(
        """() => {
            const cands = document.querySelectorAll(
              "[id*='PNR'], [id*='BookingReference'], [id*='RecordLocator']"
            );
            for (const el of cands) {
                const v = (el.value || el.innerText || '').trim();
                if (/^[A-Z0-9]{6}$/.test(v)) return v;
            }
            return null;
        }"""
    )
    if pnr:
        return pnr

    # (2) label-proximity
    body_text = await page.evaluate("() => document.body?.innerText || ''")
    for label in _PNR_LABELS:
        idx = body_text.find(label)
        if idx < 0:
            continue
        # 在 label 後 80 字內找 6 碼英數
        chunk = body_text[idx + len(label): idx + len(label) + 80]
        m = _PNR_PATTERN.search(chunk)
        if m:
            return m.group(1)
    return None
