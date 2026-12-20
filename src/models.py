"""核心資料結構定義模組。"""

from __future__ import annotations

from dataclasses import dataclass, field


TRIP_TYPE_SERPAPI = {
    "round_trip": 1,
    "one_way": 2,
}

STOPS_SERPAPI = {
    "any": 0,
    "nonstop": 1,
    "1_stop": 2,
    "2_stops": 3,
}

STOPS_MAX_COUNT: dict[str, int | None] = {
    "any": None,
    "nonstop": 0,
    "1_stop": 1,
    "2_stops": 2,
}

TRAVEL_CLASS_SERPAPI = {
    "economy": 1,
    "premium_economy": 2,
    "business": 3,
    "first": 4,
}

TRAVEL_CLASS_AMADEUS = {
    "economy": "ECONOMY",
    "premium_economy": "PREMIUM_ECONOMY",
    "business": "BUSINESS",
    "first": "FIRST",
}

TRAVEL_CLASS_FAST_FLIGHTS = {
    "economy": "economy",
    "premium_economy": "premium-economy",
    "business": "business",
    "first": "first",
}


@dataclass(frozen=True)
class GlobalSettings:
    currency: str = "TWD"
    language: str = "zh-tw"
    country: str = "tw"
    provider_order: tuple[str, ...] = ("fast_flights", "serpapi", "travelpayouts")
    cooldown_hours: float = 24.0
    min_price_drop: int = 300
    notify_only_below_target: bool = True
    notify_on_new_low: bool = True
    max_results_per_route: int = 3
    request_delay_seconds: float = 1.2
    history_retention_points: int = 180


@dataclass(frozen=True)
class RouteConfig:
    id: str
    name: str
    enabled: bool
    mode: str  # "fixed" 或 "flexible_month"
    departure_id: str
    arrival_id: str
    trip_type: str  # "round_trip" 或 "one_way"
    target_price: int
    outbound_date: str = ""
    return_date: str = ""
    month: str = ""  # YYYY-MM（彈性月份模式用）
    trip_days: int = 5
    scan_step_days: int = 2
    stops: str = "any"
    adults: int = 1
    travel_class: str = "economy"
    exclude_lcc: bool = False
    include_airlines: tuple[str, ...] = ()
    exclude_airlines: tuple[str, ...] = ()
    provider: str = "auto"  # "auto", "fast_flights", "amadeus", "serpapi", "mock"

    @property
    def max_stops(self) -> int | None:
        return STOPS_MAX_COUNT[self.stops]

    @property
    def state_key(self) -> str:
        if self.mode == "flexible_month":
            return f"{self.id}|{self.departure_id}-{self.arrival_id}|flex:{self.month}:{self.trip_days}d"
        ret = self.return_date or "oneway"
        return f"{self.id}|{self.departure_id}-{self.arrival_id}|{self.outbound_date}|{ret}"


@dataclass(frozen=True)
class AppConfig:
    settings: GlobalSettings
    routes: list[RouteConfig]


@dataclass(frozen=True)
class Secrets:
    line_channel_access_token: str = ""
    line_target_ids: tuple[str, ...] = ()
    serpapi_api_key: str = ""
    travelpayouts_api_token: str = ""
    amadeus_client_id: str = ""
    amadeus_client_secret: str = ""
    amadeus_env: str = "test"


@dataclass(frozen=True)
class FlightOffer:
    price: int
    currency: str
    airline: str
    outbound_date: str
    return_date: str | None
    departure_time: str
    arrival_time: str
    duration_text: str
    stops: int
    provider: str
    booking_url: str
    is_lcc: bool = False
    flight_number: str = ""

    @property
    def stops_label(self) -> str:
        return "直飛" if self.stops == 0 else f"轉機 {self.stops} 次"

    @property
    def date_label(self) -> str:
        if self.return_date:
            return f"{self.outbound_date[5:]} ～ {self.return_date[5:]}"
        return self.outbound_date[5:]


@dataclass(frozen=True)
class PriceInsights:
    price_level: str | None = None  # "low", "typical", "high"
    typical_low: int | None = None
    typical_high: int | None = None

    @property
    def level_zh(self) -> str:
        mapping = {
            "low": "偏低（划算）",
            "typical": "一般行情",
            "high": "偏高",
        }
        return mapping.get((self.price_level or "").lower(), "")


@dataclass
class RouteScanResult:
    route: RouteConfig
    offers: list[FlightOffer]
    provider_used: str
    scanned_date_pairs: int
    price_insights: PriceInsights | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def cheapest(self) -> FlightOffer | None:
        return self.offers[0] if self.offers else None


@dataclass(frozen=True)
class AlertDecision:
    should_notify: bool
    reason: str
    previous_lowest_price: int | None
    average_price: int | None
    last_notified_price: int | None
