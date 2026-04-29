"""訂票流程自訂例外。"""
from __future__ import annotations


class BookingError(Exception):
    """訂票錯誤基底類別。"""


class NoAvailabilityError(BookingError):
    """該日期所有航班都無座位可訂（不是技術錯誤，換日可繼續）。"""


class CaptchaError(BookingError):
    """CAPTCHA 辨識錯誤或送出被拒。"""


class FormValidationError(BookingError):
    """立榮表單驗證錯誤（欄位沒填對）。"""
