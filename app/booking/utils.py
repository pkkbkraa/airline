"""共用的 Playwright 輔助函式。"""
from __future__ import annotations

from playwright.async_api import Page


async def set_val(page: Page, element_id: str, value: str) -> None:
    """繞過 readonly / 特殊 input，直接寫 DOM value 並觸發 input+change。"""
    await page.evaluate(
        """({id, val}) => {
            const el = document.getElementById(id);
            if (!el) return;
            try { el.removeAttribute('readonly'); } catch(e){}
            const proto = Object.getPrototypeOf(el);
            const desc = Object.getOwnPropertyDescriptor(proto, 'value');
            if (desc && desc.set) desc.set.call(el, val); else el.value = val;
            el.dispatchEvent(new Event('input', {bubbles: true}));
            el.dispatchEvent(new Event('change', {bubbles: true}));
        }""",
        {"id": element_id, "val": value},
    )


async def wait_stable(page: Page, max_rounds: int = 6, per_round_ms: int = 12000) -> None:
    """容錯等頁面穩定（允許多次 navigation / postback）。"""
    for _ in range(max_rounds):
        try:
            await page.wait_for_load_state("networkidle", timeout=per_round_ms)
            await page.wait_for_timeout(800)
            _ = await page.title()  # 能讀 title = context 穩了
            return
        except Exception:
            await page.wait_for_timeout(800)


async def dispatch_postback(page: Page, target: str) -> None:
    """手動觸發 ASP.NET WebForms 的 __doPostBack，適用於繞過部分 JS 包裝。"""
    await page.evaluate(f"__doPostBack({target!r}, '')")
