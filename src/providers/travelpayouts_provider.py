"""Travelpayouts / Aviasales 免費機票資料 API 供應器（支援 1 次查詢掃描整個月份）。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import requests

from src.airline_filter import is_lcc_airline
from src.models import FlightOffer, GlobalSettings, RouteConfig
from src.providers.base import (
    BaseFlightProvider,
    ProviderQueryResult,
    build_google_flights_url,
    format_minutes_zh,
    parse_price_int,
)

TRAVELPAYOUTS_PRICES_ENDPOINT = (
    "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
)

# 台灣與亞洲航線常見航空公司 IATA 代碼中文對照
AIRLINE_CODE_NAMES: dict[str, str] = {
    "CI": "中華航空",
    "BR": "長榮航空",
    "JX": "星宇航空",
    "IT": "台灣虎航",
    "AE": "華信航空",
    "B7": "立榮航空",
    "JL": "日本航空",
    "NH": "全日空 ANA",
    "MM": "樂桃航空",
    "GK": "捷星日本",
    "JQ": "捷星航空",
    "3K": "捷星亞洲",
    "CX": "國泰航空",
    "HX": "香港航空",
    "UO": "香港快運",
    "MH": "馬來西亞航空",
    "OD": "峇迪航空",
    "AK": "亞洲航空",
    "D7": "亞洲航空 X",
    "SQ": "新加坡航空",
    "TR": "酷航",
    "TG": "泰國國際航空",
    "SL": "泰獅航",
    "FD": "泰亞航",
    "VN": "越南航空",
    "VJ": "越捷航空",
    "KE": "大韓航空",
    "OZ": "韓亞航空",
    "7C": "濟州航空",
    "TW": "德威航空",
    "LJ": "真航空",
    "BX": "釜山航空",
    "PR": "菲律賓航空",
    "5J": "宿霧太平洋",
    "EK": "阿聯酋航空",
    "QR": "卡達航空",
    "KL": "荷蘭皇家航空",
    "AF": "法國航空",
    "LH": "漢莎航空",
    "UA": "聯合航空",
    "DL": "達美航空",
    "AC": "加拿大航空",
}


def _extract_date_and_time(iso_str: str) -> tuple[str, str]:
    raw = str(iso_str or "").strip()
    if not raw:
        return "", ""
    if "T" in raw:
        date_part, rest = raw.split("T", 1)
        return date_part[:10], rest[:5]
    return raw[:10], ""


class TravelpayoutsProvider(BaseFlightProvider):
    """透過 Travelpayouts Aviasales v3 API 查詢免費機票（適合彈性月份 1 次查整月）。"""

    name = "travelpayouts"

    def __init__(
        self,
        api_token: str,
        *,
        timeout: int = 25,
        session: requests.Session | None = None,
    ) -> None:
        self.api_token = api_token.strip()
        self.timeout = timeout
        self.session = session or requests.Session()

    def is_available(self) -> bool:
        return bool(self.api_token)

    def _request_prices(self, params: dict[str, Any]) -> dict[str, Any]:
        resp = self.session.get(
            TRAVELPAYOUTS_PRICES_ENDPOINT,
            headers={
                "X-Access-Token": self.api_token,
                "Accept-Encoding": "gzip",
            },
            params=params,
            timeout=self.timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("success") is False:
            raise RuntimeError(
                f"Travelpayouts API 錯誤：{payload.get('error') or payload}"
            )
        return payload

    def parse_response(
        self,
        payload: dict[str, Any],
        route: RouteConfig,
        settings: GlobalSettings,
        *,
        expected_trip_days: int | None = None,
    ) -> ProviderQueryResult:
        offers: list[FlightOffer] = []
        items = payload.get("data") or []

        for item in items:
            price_per_person = parse_price_int(item.get("price"))
            if price_per_person is None:
                continue

            # Travelpayouts 回傳的是單人票價，依航線成人數換算成總價
            total_price = price_per_person * max(1, route.adults)

            out_date, dep_time = _extract_date_and_time(item.get("departure_at", ""))
            ret_date, _ = _extract_date_and_time(item.get("return_at", ""))
            if not out_date:
                continue

            if route.trip_type == "round_trip" and expected_trip_days is not None:
                if not ret_date:
                    continue
                try:
                    actual_days = (
                        date.fromisoformat(ret_date) - date.fromisoformat(out_date)
                    ).days
                except ValueError:
                    continue
                # 彈性整月掃描允許目標天數 ±1 天彈性，更容易找到超甜價
                if abs(actual_days - expected_trip_days) > 1:
                    continue

            carrier_code = str(item.get("airline") or "").strip().upper()
            airline_name = AIRLINE_CODE_NAMES.get(carrier_code, carrier_code or "未知航空")
            flight_no_raw = str(item.get("flight_number") or "").strip()
            flight_no = f"{carrier_code} {flight_no_raw}".strip() if carrier_code else flight_no_raw

            transfers = int(item.get("transfers") or 0)
            duration_to = int(item.get("duration_to") or item.get("duration") or 0)
            duration_text = format_minutes_zh(duration_to)

            effective_ret = ret_date if (route.trip_type == "round_trip" and ret_date) else None
            booking_url = build_google_flights_url(
                route.departure_id,
                route.arrival_id,
                out_date,
                effective_ret,
                settings.currency,
            )

            offers.append(
                FlightOffer(
                    price=total_price,
                    currency=settings.currency,
                    airline=airline_name,
                    outbound_date=out_date,
                    return_date=effective_ret,
                    departure_time=dep_time,
                    arrival_time="",
                    duration_text=duration_text,
                    stops=max(0, transfers),
                    provider=self.name,
                    booking_url=booking_url,
                    is_lcc=is_lcc_airline(airline_name, carrier_code),
                    flight_number=flight_no,
                )
            )

        return ProviderQueryResult(offers=offers, price_insights=None)

    def search_flexible_month(
        self, route: RouteConfig, settings: GlobalSettings
    ) -> ProviderQueryResult:
        """一次 API 請求直接取得指定月份所有最便宜日期組合（免消耗 SerpApi 額度）。"""
        params: dict[str, Any] = {
            "origin": route.departure_id,
            "destination": route.arrival_id,
            "departure_at": route.month,
            "currency": settings.currency.lower(),
            "one_way": "true" if route.trip_type == "one_way" else "false",
            "direct": "true" if route.stops == "nonstop" else "false",
            "sorting": "price",
            "limit": 50,
            "unique": "false",
            "token": self.api_token,
        }
        payload = self._request_prices(params)
        return self.parse_response(
            payload,
            route,
            settings,
            expected_trip_days=route.trip_days if route.trip_type == "round_trip" else None,
        )

    def search_date_pair(
        self,
        route: RouteConfig,
        outbound_date: str,
        return_date: str | None,
        settings: GlobalSettings,
    ) -> ProviderQueryResult:
        params: dict[str, Any] = {
            "origin": route.departure_id,
            "destination": route.arrival_id,
            "departure_at": outbound_date,
            "currency": settings.currency.lower(),
            "one_way": "true" if (route.trip_type == "one_way" or not return_date) else "false",
            "direct": "true" if route.stops == "nonstop" else "false",
            "sorting": "price",
            "limit": 30,
            "unique": "false",
            "token": self.api_token,
        }
        if route.trip_type == "round_trip" and return_date:
            params["return_at"] = return_date

        payload = self._request_prices(params)
        return self.parse_response(payload, route, settings)
