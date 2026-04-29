"""訂票任務的資料模型。"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


# 立榮機場代碼 + 中文名
AIRPORT_NAMES = {
    "TSA": "松山",
    "RMQ": "台中",
    "CYI": "嘉義",
    "TNN": "台南",
    "KHH": "高雄",
    "HUN": "花蓮",
    "TTT": "台東",
    "KNH": "金門",
    "MZG": "澎湖",
    "LZN": "南竿",
    "MFK": "北竿",
}
AIRPORTS = set(AIRPORT_NAMES.keys())


def _normalize_date(v: str) -> str:
    parts = v.replace("-", "/").split("/")
    if len(parts) != 3:
        raise ValueError(f"日期格式錯誤 {v}，要 YYYY/MM/DD")
    y, m, d = parts
    return f"{int(y):04d}/{int(m):02d}/{int(d):02d}"


def _parse_date(s: str) -> date:
    return datetime.strptime(s, "%Y/%m/%d").date()


class Trip(BaseModel):
    """單一航段。支援單日或日期區間。

    - depart_date 必填：區間起點（或單日）
    - depart_date_end 選填：區間終點。None 或等於起點 = 單日
    - 搜尋順序由近→遠（start → end）
    """
    origin: str = Field(..., description="出發機場代碼, e.g. KNH")
    destination: str = Field(..., description="到達機場代碼, e.g. TSA")
    depart_date: str = Field(..., description="YYYY/MM/DD，區間起點")
    depart_date_end: Optional[str] = Field(
        default=None,
        description="YYYY/MM/DD，區間終點（含）；None = 單日",
    )
    prefer_dep_time: Optional[str] = Field(
        default=None,
        description="偏好出發時間 HH:MM；找不到就選第一個可訂班次",
    )
    prefer_period: Optional[Literal["AM", "PM"]] = Field(
        default=None,
        description="時段限制：AM = 12:00 之前起飛；PM = 12:00 之後起飛；None = 不限",
    )

    @field_validator("origin", "destination")
    @classmethod
    def _airport(cls, v: str) -> str:
        v = v.upper()
        if v not in AIRPORTS:
            raise ValueError(f"機場代碼 {v} 不在支援清單 {sorted(AIRPORTS)}")
        return v

    @field_validator("depart_date", "depart_date_end")
    @classmethod
    def _date_fmt(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return _normalize_date(v)

    @model_validator(mode="after")
    def _check_range(self) -> "Trip":
        if self.depart_date_end is not None:
            if _parse_date(self.depart_date_end) < _parse_date(self.depart_date):
                raise ValueError(
                    f"depart_date_end {self.depart_date_end} 不可早於 depart_date {self.depart_date}"
                )
        return self

    def iter_dates(self) -> List[str]:
        """產生區間內所有日期（由近→遠）。"""
        start = _parse_date(self.depart_date)
        end = _parse_date(self.depart_date_end or self.depart_date)
        out = []
        cur = start
        while cur <= end:
            out.append(cur.strftime("%Y/%m/%d"))
            cur += timedelta(days=1)
        return out


class Passenger(BaseModel):
    """旅客。中華民國國籍走中文單欄（full_name_zh），外籍走 last/first name_en。"""
    title: Literal["MR", "MS"] = Field(..., description="稱謂 MR=先生, MS=女士")
    full_name_zh: Optional[str] = Field(default=None, description="中文全名，本國人用")
    last_name_en: Optional[str] = Field(default=None)
    first_name_en: Optional[str] = Field(default=None)
    birthday: str = Field(..., description="YYYY/MM/DD")
    id_number: Optional[str] = Field(default=None, description="本國身分證字號")
    passport: Optional[str] = Field(default=None, description="外籍護照/居留證")
    nationality: str = Field(default="TW", description="ISO-2 國碼")

    @field_validator("birthday")
    @classmethod
    def _date_fmt(cls, v: str) -> str:
        parts = v.replace("-", "/").split("/")
        if len(parts) != 3:
            raise ValueError(f"生日格式錯誤 {v}")
        y, m, d = parts
        return f"{int(y):04d}/{int(m):02d}/{int(d):02d}"

    def validate_by_nationality(self) -> None:
        """根據國籍檢查必要欄位。"""
        if self.nationality == "TW":
            if not self.full_name_zh or not self.id_number:
                raise ValueError("本國籍需填 full_name_zh + id_number")
        else:
            if not (self.last_name_en and self.first_name_en and self.passport):
                raise ValueError("外籍需填 last_name_en + first_name_en + passport")


class Contact(BaseModel):
    """聯絡資料。"""
    mobile_national: str = Field(default="886")
    mobile_number: str
    email: str
    tel_national: Optional[str] = Field(default=None)
    tel_location: Optional[str] = Field(default=None)
    tel_number: Optional[str] = Field(default=None)
    tel_ext: Optional[str] = Field(default=None)


class Fare(BaseModel):
    """票種。"""
    # 一般票種 (rpt_FareType=0)：ADT_FULL=全票, SENIOR=敬老, DISABLED=愛心
    # 居民票種 (rpt_FareType=1)：RESIDENT=居民, RESIDENT_SENIOR, RESIDENT_DISABLED
    code: Literal[
        "ADT_FULL",
        "SENIOR",
        "DISABLED",
        "RESIDENT",
        "RESIDENT_SENIOR",
        "RESIDENT_DISABLED",
    ] = "ADT_FULL"
    quantity: int = Field(default=1, ge=1, le=9)

    @property
    def fare_type_index(self) -> int:
        """rpt_FareType 的 outer index: 0=一般, 1=居民。"""
        return 1 if self.code.startswith("RESIDENT") else 0

    @property
    def fare_info_index(self) -> int:
        """rpt_FareInfo 的 inner index: 0=全票/居民, 1=敬老/居敬, 2=愛心/居愛。"""
        table = {
            "ADT_FULL": 0, "SENIOR": 1, "DISABLED": 2,
            "RESIDENT": 0, "RESIDENT_SENIOR": 1, "RESIDENT_DISABLED": 2,
        }
        return table[self.code]

    @property
    def label(self) -> str:
        """票種顯示用中文名稱（給 UI / 通知用）。"""
        return {
            "ADT_FULL": "全票",
            "SENIOR": "敬老票",
            "DISABLED": "愛心票",
            "RESIDENT": "居民票",
            "RESIDENT_SENIOR": "居民敬老",
            "RESIDENT_DISABLED": "居民愛心",
        }.get(self.code, self.code)


class BookingJob(BaseModel):
    """一筆代訂任務。"""
    id: Optional[str] = Field(default=None, description="任務 ID（CRUD 用）")
    trip_type: Literal["OW", "RT"] = "OW"
    outbound: Trip
    inbound: Optional[Trip] = Field(
        default=None, description="RT 時的回程；OW 不設"
    )
    passengers: List[Passenger] = Field(..., min_length=1)
    contact: Contact
    fares: List[Fare] = Field(default_factory=lambda: [Fare()])

    @field_validator("inbound")
    @classmethod
    def _inbound_required_for_rt(cls, v, info):
        return v

    def validate_shape(self) -> None:
        if self.trip_type == "RT" and self.inbound is None:
            raise ValueError("trip_type=RT 需要 inbound")
        if self.trip_type == "OW" and self.inbound is not None:
            raise ValueError("trip_type=OW 不應有 inbound")
        if self.trip_type == "RT":
            # 回程機場反向
            if (self.inbound.origin != self.outbound.destination
                or self.inbound.destination != self.outbound.origin):
                raise ValueError(
                    f"回程機場不符：去程 {self.outbound.origin}->{self.outbound.destination}, "
                    f"回程 {self.inbound.origin}->{self.inbound.destination}"
                )
            # 回程區間最早日期不可早於去程區間最早日期
            out_start = _parse_date(self.outbound.depart_date)
            in_start = _parse_date(self.inbound.depart_date)
            if in_start < out_start:
                raise ValueError(
                    f"回程最早日 {self.inbound.depart_date} 不可早於去程最早日 {self.outbound.depart_date}"
                )
        for p in self.passengers:
            p.validate_by_nationality()
        # 票數跟旅客數要一致
        total_qty = sum(f.quantity for f in self.fares)
        if total_qty != len(self.passengers):
            raise ValueError(
                f"票數 {total_qty} 與旅客數 {len(self.passengers)} 不符"
            )
