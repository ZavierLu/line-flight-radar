"""免 API Key 的 Google Flights 抓取供應器（防呆解析 + 自動重試，相容 fast-flights v2 與 v3.1+）。"""

from __future__ import annotations

import importlib
import inspect
import json
import re
import time
from typing import Any

from src.airline_filter import is_lcc_airline
from src.models import (
    FlightOffer,
    GlobalSettings,
    PriceInsights,
    RouteConfig,
    TRAVEL_CLASS_FAST_FLIGHTS,
)
from src.providers.base import (
    BaseFlightProvider,
    ProviderQueryResult,
    build_google_flights_url,
    format_minutes_zh,
    parse_price_int,
)


def _safe_get(obj: Any, *indices: int, default: Any = None) -> Any:
    curr = obj
    for idx in indices:
        if isinstance(curr, (list, tuple)) and -len(curr) <= idx < len(curr):
            curr = curr[idx]
        else:
            return default
    return curr


def _parse_stops(raw_stops: Any) -> int:
    if isinstance(raw_stops, int):
        return max(0, raw_stops)
    text = str(raw_stops or "").strip().lower()
    if not text or "nonstop" in text or "直飛" in text:
        return 0
    match = re.search(r"(\d+)", text)
    return int(match.group(1)) if match else 0


def _format_simple_time(dt_obj: Any) -> str:
    """將 fast-flights v3 的 SimpleDatetime(time=(H, M)) 或 [H, M] 或字串轉為 HH:MM。"""
    if dt_obj is None:
        return ""
    time_tuple = getattr(dt_obj, "time", None)
    if isinstance(time_tuple, (tuple, list)) and len(time_tuple) >= 2:
        return f"{int(time_tuple[0] or 0):02d}:{int(time_tuple[1] or 0):02d}"
    if isinstance(dt_obj, (tuple, list)):
        padded = list(dt_obj) + [0, 0]
        return f"{int(padded[0] or 0):02d}:{int(padded[1] or 0):02d}"
    return str(dt_obj).strip()


def _normalize_language(lang: str) -> str:
    lowered = lang.strip().lower()
    if lowered == "zh-tw":
        return "zh-TW"
    if lowered == "zh-cn":
        return "zh-CN"
    return lang.strip()


def _parse_google_flights_html_defensively(
    html: str,
    outbound_date: str,
    return_date: str | None,
    currency: str,
    booking_url: str,
    provider_name: str,
) -> list[FlightOffer] | None:
    """安全解析 Google Flights HTML 內的 script.ds:1 JSON，不因單筆缺欄位而崩潰。"""
    from selectolax.lexbor import LexborHTMLParser

    parser = LexborHTMLParser(html)
    script = parser.css_first(r"script.ds\:1")
    if script is None:
        return None
    js_text = script.text()
    if "data:" not in js_text:
        return None

    data_part = js_text.split("data:", 1)[1].rsplit(",", 1)[0]
    if data_part.endswith("errorHasStatus: true"):
        return []

    payload = json.loads(data_part)
    # Google Flights 通常將最佳航班放 payload[2][0]，其他航班放 payload[3][0]
    candidate_groups: list[Any] = []
    for bucket_idx in (2, 3):
        bucket = _safe_get(payload, bucket_idx, 0)
        if isinstance(bucket, list):
            candidate_groups.extend(bucket)

    offers: list[FlightOffer] = []
    seen_keys: set[tuple[int, str, str, str]] = set()

    for entry in candidate_groups:
        flight = _safe_get(entry, 0)
        price_raw = _safe_get(entry, 1, 0, 1)
        price = parse_price_int(price_raw)
        if not isinstance(flight, list) or price is None:
            continue

        carrier_code = str(_safe_get(flight, 0, default="") or "").strip().upper()
        raw_airlines = _safe_get(flight, 1, default=[])
        if isinstance(raw_airlines, list) and raw_airlines:
            airline = " / ".join(str(a).strip() for a in raw_airlines if a)
        else:
            airline = carrier_code or "未知航空"

        legs = _safe_get(flight, 2, default=[])
        if not isinstance(legs, list) or not legs:
            continue

        first_leg = legs[0]
        last_leg = legs[-1]
        dep_time = _format_simple_time(_safe_get(first_leg, 8))
        arr_time = _format_simple_time(_safe_get(last_leg, 10))
        total_mins = sum(
            int(_safe_get(leg, 11, default=0) or 0)
            for leg in legs
            if isinstance(leg, list)
        )
        duration = format_minutes_zh(total_mins)
        stops = max(0, len(legs) - 1)

        dedup_key = (price, airline, dep_time, arr_time)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        offers.append(
            FlightOffer(
                price=price,
                currency=currency,
                airline=airline,
                outbound_date=outbound_date,
                return_date=return_date,
                departure_time=dep_time,
                arrival_time=arr_time,
                duration_text=duration,
                stops=stops,
                provider=provider_name,
                booking_url=booking_url,
                is_lcc=is_lcc_airline(airline, carrier_code),
                flight_number=carrier_code,
            )
        )

    return offers


class FastFlightsProvider(BaseFlightProvider):
    """透過 fast-flights 直接查詢 Google Flights，無需 API Key，適合整月掃描。"""

    name = "fast_flights"

    def is_available(self) -> bool:
        try:
            importlib.import_module("fast_flights")
            return True
        except Exception:  # noqa: BLE001
            return False

    def search_date_pair(
        self,
        route: RouteConfig,
        outbound_date: str,
        return_date: str | None,
        settings: GlobalSettings,
    ) -> ProviderQueryResult:
        ff = importlib.import_module("fast_flights")
        trip_value = (
            "round-trip"
            if (route.trip_type == "round_trip" and return_date)
            else "one-way"
        )
        seat_value = TRAVEL_CLASS_FAST_FLIGHTS.get(route.travel_class, "economy")
        passengers = ff.Passengers(adults=route.adults)
        booking_url = build_google_flights_url(
            route.departure_id,
            route.arrival_id,
            outbound_date,
            return_date,
            settings.currency,
        )

        # fast-flights v3.x（create_query / fetch_flights_html）採防呆解析＋自動重試
        if hasattr(ff, "create_query") and hasattr(ff, "FlightQuery"):
            legs = [
                ff.FlightQuery(
                    date=outbound_date,
                    from_airport=route.departure_id,
                    to_airport=route.arrival_id,
                )
            ]
            if trip_value == "round-trip" and return_date:
                legs.append(
                    ff.FlightQuery(
                        date=return_date,
                        from_airport=route.arrival_id,
                        to_airport=route.departure_id,
                    )
                )

            q_sig = inspect.signature(ff.create_query)
            langs_to_try = [_normalize_language(settings.language), ""]
            last_error: Exception | None = None

            for attempt, lang_opt in enumerate(langs_to_try):
                if attempt > 0:
                    time.sleep(1.5)
                try:
                    q_kwargs: dict[str, Any] = {
                        "flights": legs,
                        "seat": seat_value,
                        "trip": trip_value,
                        "passengers": passengers,
                        "currency": settings.currency,
                    }
                    if "language" in q_sig.parameters and lang_opt:
                        q_kwargs["language"] = lang_opt
                    if "max_stops" in q_sig.parameters and route.max_stops is not None:
                        q_kwargs["max_stops"] = route.max_stops

                    query = ff.create_query(**q_kwargs)

                    if hasattr(ff, "fetch_flights_html"):
                        html = ff.fetch_flights_html(query)
                        parsed_offers = _parse_google_flights_html_defensively(
                            html,
                            outbound_date,
                            return_date,
                            settings.currency,
                            booking_url,
                            self.name,
                        )
                        if parsed_offers is not None:
                            return ProviderQueryResult(
                                offers=parsed_offers, price_insights=None
                            )
                        raise RuntimeError("Google Flights 暫時回傳非航班頁面（將自動重試）")

                    raw_result = ff.get_flights(query)
                    return self._convert_legacy_result(
                        raw_result,
                        outbound_date,
                        return_date,
                        settings.currency,
                        booking_url,
                    )
                except Exception as exc:  # noqa: BLE001
                    last_error = exc

            raise RuntimeError(str(last_error or "fast_flights 查詢失敗"))

        # fast-flights v2.x 相容路徑
        legs = [
            ff.FlightData(
                date=outbound_date,
                from_airport=route.departure_id,
                to_airport=route.arrival_id,
            )
        ]
        if trip_value == "round-trip" and return_date:
            legs.append(
                ff.FlightData(
                    date=return_date,
                    from_airport=route.arrival_id,
                    to_airport=route.departure_id,
                )
            )

        if hasattr(ff, "create_filter") and hasattr(ff, "get_flights_from_filter"):
            filter_sig = inspect.signature(ff.create_filter)
            filter_kwargs: dict[str, Any] = {
                "flight_data": legs,
                "trip": trip_value,
                "seat": seat_value,
                "passengers": passengers,
            }
            if "max_stops" in filter_sig.parameters and route.max_stops is not None:
                filter_kwargs["max_stops"] = route.max_stops
            tfs_filter = ff.create_filter(**filter_kwargs)
            sig = inspect.signature(ff.get_flights_from_filter)
            kwargs: dict[str, Any] = {}
            if "currency" in sig.parameters:
                kwargs["currency"] = settings.currency
            if "mode" in sig.parameters:
                kwargs["mode"] = "common"
            raw_result = ff.get_flights_from_filter(tfs_filter, **kwargs)
        else:
            sig = inspect.signature(ff.get_flights)
            kwargs = {
                "flight_data": legs,
                "trip": trip_value,
                "seat": seat_value,
                "passengers": passengers,
            }
            if "fetch_mode" in sig.parameters:
                kwargs["fetch_mode"] = "common"
            if "max_stops" in sig.parameters and route.max_stops is not None:
                kwargs["max_stops"] = route.max_stops
            raw_result = ff.get_flights(**kwargs)

        return self._convert_legacy_result(
            raw_result, outbound_date, return_date, settings.currency, booking_url
        )

    def _convert_legacy_result(
        self,
        raw_result: Any,
        outbound_date: str,
        return_date: str | None,
        currency: str,
        booking_url: str,
    ) -> ProviderQueryResult:
        flights_iter = getattr(raw_result, "flights", raw_result) or []
        offers: list[FlightOffer] = []
        for item in flights_iter:
            price = parse_price_int(getattr(item, "price", None))
            if price is None:
                continue

            airline_raw = getattr(item, "airlines", None) or getattr(item, "name", None)
            if isinstance(airline_raw, (list, tuple)):
                airline = " / ".join(str(a).strip() for a in airline_raw if a)
            else:
                airline = str(airline_raw or "未知航空").strip()

            carrier_code = str(getattr(item, "type", "") or "").strip().upper()
            sub_legs = getattr(item, "flights", None)

            if isinstance(sub_legs, (list, tuple)) and sub_legs:
                first_leg = sub_legs[0]
                last_leg = sub_legs[-1]
                dep_time = _format_simple_time(getattr(first_leg, "departure", None))
                arr_time = _format_simple_time(getattr(last_leg, "arrival", None))
                total_mins = sum(
                    int(getattr(leg, "duration", 0) or 0) for leg in sub_legs
                )
                duration = format_minutes_zh(total_mins)
                stops = max(0, len(sub_legs) - 1)
            else:
                dep_time = str(getattr(item, "departure", "") or "").strip()
                arr_time = str(getattr(item, "arrival", "") or "").strip()
                duration = str(getattr(item, "duration", "") or "未知時長").strip()
                stops = _parse_stops(getattr(item, "stops", 0))

            offers.append(
                FlightOffer(
                    price=price,
                    currency=currency,
                    airline=airline,
                    outbound_date=outbound_date,
                    return_date=return_date,
                    departure_time=dep_time,
                    arrival_time=arr_time,
                    duration_text=duration,
                    stops=stops,
                    provider=self.name,
                    booking_url=booking_url,
                    is_lcc=is_lcc_airline(airline, carrier_code),
                    flight_number=carrier_code,
                )
            )

        current_price_level = getattr(raw_result, "current_price", None)
        insights = (
            PriceInsights(price_level=str(current_price_level))
            if current_price_level
            else None
        )
        return ProviderQueryResult(offers=offers, price_insights=insights)
