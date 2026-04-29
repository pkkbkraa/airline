"""航空公司訂票 provider 抽象介面 + 註冊表。

每家航空（立榮、華信…）實作一個 BookingProvider。
workflow 不直接 import 個別 provider，而是透過 get_provider(name) 取用，
讓未來新增 provider 時只要 register_provider 即可，workflow 不用改。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable, List, Literal, Optional

from playwright.async_api import Page

from app.models import BookingJob

ProgressCallback = Callable[[str, dict], None]
PauseAt = Literal["search", "flight", "confirm", "passenger", "payment", "none"]


class BookingProvider(ABC):
    """單家航空的訂票流程介面。"""

    name: str
    display_name: str

    @abstractmethod
    async def run_to_payment(
        self,
        page: Page,
        job: BookingJob,
        *,
        pause_at: PauseAt = "payment",
        pause_seconds: int = 60,
        progress: Optional[ProgressCallback] = None,
    ) -> dict:
        """跑到付款頁。

        回傳 dict 含 flights / snapshots 等資訊；該日期沒票 raise NoAvailabilityError；
        其他例外（CAPTCHA、網路、邏輯）往上拋。
        """


_PROVIDERS: dict[str, BookingProvider] = {}


def register_provider(provider: BookingProvider) -> None:
    _PROVIDERS[provider.name] = provider


def get_provider(name: str) -> BookingProvider:
    if name not in _PROVIDERS:
        raise ValueError(
            f"未知的 airline provider: {name}（已註冊：{list(_PROVIDERS)}）"
        )
    return _PROVIDERS[name]


def list_providers() -> List[BookingProvider]:
    return list(_PROVIDERS.values())
