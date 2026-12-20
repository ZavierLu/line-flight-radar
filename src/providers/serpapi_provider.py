"""SerpApi Google Flights 查詢供應器（含價格行情評估）。"""

from __future__ import annotations

from typing import Any

import requests

from src.airline_filter import is_lcc_airline
from src.models import (
    FlightOffer,
    GlobalSettings,
    PriceInsights,
    RouteConfig,
    STOPS_SERPAPI,
    TRAVEL_CLASS_SERPAPI,
    TRIP_TYPE_SERPAPI,
)
from src.providers.base import (
    BaseFlightProvider,
    ProviderQueryResult,
    build_google_flights_url,
    format_minutes_zh,
    parse_price_int,
)

SERPAPI_ENDPOINT = "https://serpapi.com/search.json"


def _short_time(raw: str) -> str:
    parts = raw.strip().split(" ")
    return parts[-1] if len(parts) >= 2 else raw.strip()


class SerpApiProvider(BaseFlightProvider):
    """使用 SerpApi 查詢 Google Flights，穩定度高且回傳行情指標。"""

    name = "serpapi"

    def __init__(
        self,
        api_key: str,
        *,
        timeout: int = 30,
        session: requests.Session | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.timeout = timeout
        self.session = session or requests.Session()

    def is_available(self) -> bool:
        return bool(self.api_key)

    def search_date_pair(
        self,
        route: RouteConfig,
        outbound_date: str,
        return_date: str | None,
        settings: GlobalSettings,
    ) -> ProviderQueryResult:
        params: dict[str, Any] = {
            "engine": "google_flights",
            "api_key": self.api_key,
            "departure_id": route.departure_id,
            "arrival_id": route.arrival_id,
            "outbound_date": outbound_date,
            "type": TRIP_TYPE_SERPAPI[route.trip_type],
            "currency": settings.currency,
            "hl": settings.language,
            "gl": settings.country,
            "adults": route.adults,
            "travel_class": TRAVEL_CLASS_SERPAPI[route.travel_class],
            "stops": STOPS_SERPAPI[route.stops],
            "sort_by": 2,
        }
        if route.trip_type == "round_trip" and return_date:
            params["return_date"] = return_date

        resp = self.session.get(SERPAPI_ENDPOINT, params=params, timeout=self.timeout)
        resp.raise_for_status()
        payload = resp.json()
        return self.parse_response(payload, route, outbound_date, return_date, settings)

    def parse_response(
        self,
        payload: dict[str, Any],
        route: RouteConfig,
        outbound_date: str,
        return_date: str | None,
        settings: GlobalSettings,
    ) -> ProviderQueryResult:
        if "error" in payload:
            raise RuntimeError(f"SerpApi 回傳錯誤：{payload['error']}")

        meta = payload.get("search_metadata") or {}
        booking_url = str(meta.get("google_flights_url") or "").strip() or build_google_flights_url(
            route.departure_id,
            route.arrival_id,
            outbound_date,
            return_date,
            settings.currency,
        )

        offers: list[FlightOffer] = []
        raw_groups = list(payload.get("best_flights") or []) + list(
            payload.get("other_flights") or []
        )
        for group in raw_groups:
            price = parse_price_int(group.get("price"))
            legs = group.get("flights") or []
            if price is None or not legs:
                continue

            airlines: list[str] = []
            for leg in legs:
                name = str(leg.get("airline") or "未知航空").strip()
                if name not in airlines:
                    airlines.append(name)

            airline_display = " / ".join(airlines)
            first_leg = legs[0]
            last_leg = legs[-1]
            flight_no = str(first_leg.get("flight_number") or "").strip()

            layovers = group.get("layovers")
            stops = len(layovers) if isinstance(layovers, list) else max(0, len(legs) - 1)
            total_minutes = int(
                group.get("total_duration")
                or sum(int(leg.get("duration") or 0) for leg in legs)
            )

            offers.append(
                FlightOffer(
                    price=price,
                    currency=settings.currency,
                    airline=airline_display,
                    outbound_date=outbound_date,
                    return_date=return_date,
                    departure_time=_short_time(
                        str((first_leg.get("departure_airport") or {}).get("time") or "")
                    ),
                    arrival_time=_short_time(
                        str((last_leg.get("arrival_airport") or {}).get("time") or "")
                    ),
                    duration_text=format_minutes_zh(total_minutes),
                    stops=stops,
                    provider=self.name,
                    booking_url=booking_url,
                    is_lcc=is_lcc_airline(airline_display, flight_no),
                    flight_number=flight_no,
                )
            )

        raw_insights = payload.get("price_insights") or {}
        insights: PriceInsights | None = None
        if raw_insights:
            typical = raw_insights.get("typical_price_range") or []
            insights = PriceInsights(
                price_level=raw_insights.get("price_level"),
                typical_low=parse_price_int(typical[0]) if len(typical) >= 2 else None,
                typical_high=parse_price_int(typical[1]) if len(typical) >= 2 else None,
            )

        return ProviderQueryResult(offers=offers, price_insights=insights)
