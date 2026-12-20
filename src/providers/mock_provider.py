"""內建模擬票價供應器（零成本測試完整流程、廉航篩選與彈性月份排序）。"""

from __future__ import annotations

import hashlib

from src.airline_filter import is_lcc_airline
from src.models import FlightOffer, GlobalSettings, PriceInsights, RouteConfig
from src.providers.base import (
    BaseFlightProvider,
    ProviderQueryResult,
    build_google_flights_url,
)


class MockProvider(BaseFlightProvider):
    """產生穩定可重現的模擬機票報價（同時包含廉航與傳統航空）。"""

    name = "mock"

    def is_available(self) -> bool:
        return True

    def search_date_pair(
        self,
        route: RouteConfig,
        outbound_date: str,
        return_date: str | None,
        settings: GlobalSettings,
    ) -> ProviderQueryResult:
        # 依日期與航線產生可重現的微幅價差，讓彈性月份能看出高低日差異
        seed_text = f"{route.departure_id}-{route.arrival_id}-{outbound_date}"
        digest = int(hashlib.md5(seed_text.encode("utf-8")).hexdigest()[:6], 16)
        offset = (digest % 2400) - 1200  # -1200 ~ +1199

        lcc_price = max(3500, int(route.target_price * 0.84) + offset)
        fsc_price = max(5500, int(route.target_price * 0.93) + offset)
        biz_price = max(7500, int(route.target_price * 1.06) + offset)

        booking_url = build_google_flights_url(
            route.departure_id,
            route.arrival_id,
            outbound_date,
            return_date,
            settings.currency,
        )

        offers = [
            FlightOffer(
                price=lcc_price,
                currency=settings.currency,
                airline="台灣虎航（模擬）",
                outbound_date=outbound_date,
                return_date=return_date,
                departure_time="06:35",
                arrival_time="10:50",
                duration_text="3 小時 15 分",
                stops=0,
                provider=self.name,
                booking_url=booking_url,
                is_lcc=is_lcc_airline("台灣虎航", "IT 200"),
                flight_number="IT 200",
            ),
            FlightOffer(
                price=fsc_price,
                currency=settings.currency,
                airline="星宇航空（模擬）",
                outbound_date=outbound_date,
                return_date=return_date,
                departure_time="08:30",
                arrival_time="12:45",
                duration_text="3 小時 15 分",
                stops=0,
                provider=self.name,
                booking_url=booking_url,
                is_lcc=False,
                flight_number="JX 800",
            ),
            FlightOffer(
                price=biz_price,
                currency=settings.currency,
                airline="長榮航空（模擬）",
                outbound_date=outbound_date,
                return_date=return_date,
                departure_time="09:20",
                arrival_time="13:40",
                duration_text="3 小時 20 分",
                stops=0,
                provider=self.name,
                booking_url=booking_url,
                is_lcc=False,
                flight_number="BR 198",
            ),
        ]

        insights = PriceInsights(
            price_level="low",
            typical_low=int(route.target_price * 1.05),
            typical_high=int(route.target_price * 1.45),
        )
        return ProviderQueryResult(offers=offers, price_insights=insights)
