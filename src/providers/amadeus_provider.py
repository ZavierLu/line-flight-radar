"""Amadeus Self-Service API 官方機票查詢供應器。"""

from __future__ import annotations

import time
from typing import Any

import requests

from src.airline_filter import is_lcc_airline
from src.models import (
    FlightOffer,
    GlobalSettings,
    RouteConfig,
    TRAVEL_CLASS_AMADEUS,
)
from src.providers.base import (
    BaseFlightProvider,
    ProviderQueryResult,
    build_google_flights_url,
    parse_iso_duration_zh,
    parse_price_int,
)

AMADEUS_HOSTS = {
    "test": "https://test.api.amadeus.com",
    "production": "https://api.amadeus.com",
}


class AmadeusProvider(BaseFlightProvider):
    """使用 Amadeus 官方 API 查詢即時航班報價（可作為主來源或備援來源）。"""

    name = "amadeus"

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        *,
        env: str = "test",
        timeout: int = 25,
        session: requests.Session | None = None,
    ) -> None:
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self.host = AMADEUS_HOSTS.get(env, AMADEUS_HOSTS["test"])
        self.timeout = timeout
        self.session = session or requests.Session()
        self._access_token: str = ""
        self._token_expires_at: float = 0.0

    def is_available(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def _get_token(self) -> str:
        now = time.time()
        if self._access_token and now < (self._token_expires_at - 30):
            return self._access_token

        url = f"{self.host}/v1/security/oauth2/token"
        resp = self.session.post(
            url,
            data={
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        self._access_token = str(payload["access_token"])
        self._token_expires_at = now + int(payload.get("expires_in", 1799))
        return self._access_token

    def search_date_pair(
        self,
        route: RouteConfig,
        outbound_date: str,
        return_date: str | None,
        settings: GlobalSettings,
    ) -> ProviderQueryResult:
        token = self._get_token()
        params: dict[str, Any] = {
            "originLocationCode": route.departure_id,
            "destinationLocationCode": route.arrival_id,
            "departureDate": outbound_date,
            "adults": route.adults,
            "currencyCode": settings.currency,
            "travelClass": TRAVEL_CLASS_AMADEUS.get(route.travel_class, "ECONOMY"),
            "max": 15,
        }
        if route.trip_type == "round_trip" and return_date:
            params["returnDate"] = return_date
        if route.stops == "nonstop":
            params["nonStop"] = "true"

        url = f"{self.host}/v2/shopping/flight-offers"
        resp = self.session.get(
            url,
            headers={"Authorization": f"Bearer {token}"},
            params=params,
            timeout=self.timeout,
        )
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
        carriers_dict: dict[str, str] = (
            (payload.get("dictionaries") or {}).get("carriers") or {}
        )
        booking_url = build_google_flights_url(
            route.departure_id,
            route.arrival_id,
            outbound_date,
            return_date,
            settings.currency,
        )

        offers: list[FlightOffer] = []
        for item in payload.get("data") or []:
            price_info = item.get("price") or {}
            price = parse_price_int(price_info.get("grandTotal") or price_info.get("total"))
            if price is None:
                continue

            itineraries = item.get("itineraries") or []
            if not itineraries:
                continue

            first_itinerary = itineraries[0]
            segments = first_itinerary.get("segments") or []
            if not segments:
                continue

            carrier_codes: list[str] = []
            for seg in segments:
                code = str(seg.get("carrierCode") or "").strip().upper()
                if code and code not in carrier_codes:
                    carrier_codes.append(code)

            airline_names = [
                carriers_dict.get(code, code).title() for code in carrier_codes
            ]
            airline_display = " / ".join(airline_names) or "未知航空"
            first_seg = segments[0]
            last_seg = segments[-1]
            flight_no = f"{first_seg.get('carrierCode', '')} {first_seg.get('number', '')}".strip()

            dep_iso = str((first_seg.get("departure") or {}).get("at") or "")
            arr_iso = str((last_seg.get("arrival") or {}).get("at") or "")
            dep_time = dep_iso[11:16] if len(dep_iso) >= 16 else dep_iso
            arr_time = arr_iso[11:16] if len(arr_iso) >= 16 else arr_iso

            stops = max(0, len(segments) - 1)
            duration_text = parse_iso_duration_zh(str(first_itinerary.get("duration") or ""))

            offers.append(
                FlightOffer(
                    price=price,
                    currency=str(price_info.get("currency") or settings.currency),
                    airline=airline_display,
                    outbound_date=outbound_date,
                    return_date=return_date,
                    departure_time=dep_time,
                    arrival_time=arr_time,
                    duration_text=duration_text,
                    stops=stops,
                    provider=self.name,
                    booking_url=booking_url,
                    is_lcc=is_lcc_airline(airline_display, flight_no),
                    flight_number=flight_no,
                )
            )

        return ProviderQueryResult(offers=offers, price_insights=None)
