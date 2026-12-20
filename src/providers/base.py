"""機票資料來源基底介面與共用工具函式。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
import re
from urllib.parse import quote_plus

from src.models import FlightOffer, GlobalSettings, PriceInsights, RouteConfig


@dataclass(frozen=True)
class ProviderQueryResult:
    offers: list[FlightOffer]
    price_insights: PriceInsights | None = None


def parse_price_int(raw_price: object) -> int | None:
    """將各種幣別格式（如 'NT$9,850'、'TWD 11,200'、9850）轉成整數。"""
    if raw_price is None:
        return None
    if isinstance(raw_price, (int, float)):
        val = int(round(raw_price))
        return val if val > 0 else None
    text = str(raw_price).strip()
    if not text:
        return None
    # 先移除千分位逗號，再擷取主要數字（忽略小數部分）
    cleaned = text.replace(",", "")
    match = re.search(r"(\d+)(?:\.\d+)?", cleaned)
    if not match:
        return None
    val = int(match.group(1))
    return val if val > 0 else None


def format_minutes_zh(minutes: int) -> str:
    if minutes <= 0:
        return "未知時長"
    hours, mins = divmod(minutes, 60)
    if hours and mins:
        return f"{hours} 小時 {mins} 分"
    if hours:
        return f"{hours} 小時"
    return f"{mins} 分"


def parse_iso_duration_zh(iso_duration: str) -> str:
    """將 ISO-8601 時長（如 PT3H25M）轉為中文可讀格式。"""
    if not iso_duration:
        return "未知時長"
    match = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?$", iso_duration.strip().upper())
    if not match:
        return iso_duration
    hours = int(match.group(1) or 0)
    mins = int(match.group(2) or 0)
    return format_minutes_zh(hours * 60 + mins)


def build_google_flights_url(
    departure_id: str,
    arrival_id: str,
    outbound_date: str,
    return_date: str | None,
    currency: str = "TWD",
) -> str:
    """組裝可直接開啟 Google Flights 對應日期的查詢連結。"""
    if return_date:
        query = (
            f"Flights from {departure_id} to {arrival_id} "
            f"on {outbound_date} through {return_date}"
        )
    else:
        query = (
            f"One way flights from {departure_id} to {arrival_id} "
            f"on {outbound_date}"
        )
    return f"https://www.google.com/travel/flights?q={quote_plus(query)}&curr={currency}&hl=zh-TW"


class BaseFlightProvider(ABC):
    """所有機票資料來源共同實作的基底類別。"""

    name: str = "base"

    @abstractmethod
    def is_available(self) -> bool:
        """回傳此來源目前是否具備執行條件（如套件或金鑰已就緒）。"""

    @abstractmethod
    def search_date_pair(
        self,
        route: RouteConfig,
        outbound_date: str,
        return_date: str | None,
        settings: GlobalSettings,
    ) -> ProviderQueryResult:
        """查詢指定單組出發／回程日期的航班報價。"""
