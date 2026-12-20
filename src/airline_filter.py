"""航空公司篩選與台灣常見廉價航空（LCC）辨識模組。"""

from __future__ import annotations

from src.models import FlightOffer, RouteConfig

# 常見飛航台灣與亞洲區間的廉價航空中英文關鍵字與 IATA 代碼
LCC_KEYWORDS: tuple[str, ...] = (
    "tigerair",
    "台灣虎航",
    "虎航",
    "peach",
    "樂桃",
    "scoot",
    "酷航",
    "jetstar",
    "捷星",
    "airasia",
    "亞洲航空",
    "亞航x",
    "泰亞航",
    "菲亞航",
    "jeju air",
    "濟州航空",
    "t'way",
    "tway",
    "德威",
    "jin air",
    "真航空",
    "air busan",
    "釜山航空",
    "eastar",
    "易斯達",
    "vietjet",
    "越捷",
    "hk express",
    "香港快運",
    "cebu pacific",
    "宿霧太平洋",
    "zipair",
    "spring airlines",
    "春秋航空",
    "batik air",
    "峇迪航空",
    "air seoul",
    "首爾航空",
    "aero k",
    "可依航空",
)

LCC_CODES: set[str] = {
    "IT",  # 台灣虎航
    "MM",  # 樂桃
    "TR",  # 酷航
    "GK",  # 捷星日本
    "3K",  # 捷星亞洲
    "JQ",  # 捷星
    "AK",  # 亞航
    "D7",  # 亞航 X
    "FD",  # 泰亞航
    "Z2",  # 菲亞航
    "7C",  # 濟州航空
    "TW",  # 德威航空
    "LJ",  # 真航空
    "BX",  # 釜山航空
    "ZE",  # 易斯達
    "VJ",  # 越捷航空
    "UO",  # 香港快運
    "5J",  # 宿霧太平洋
    "ZG",  # ZIPAIR
    "9C",  # 春秋航空
    "RS",  # 首爾航空
    "RF",  # Aero K
}


def is_lcc_airline(airline_name: str, flight_number: str = "") -> bool:
    """判斷航空公司是否屬於常見廉價航空（LCC）。"""
    lowered = airline_name.strip().lower()
    if any(keyword in lowered for keyword in LCC_KEYWORDS):
        return True

    upper_name = airline_name.strip().upper()
    if upper_name in LCC_CODES:
        return True

    code_prefix = flight_number.strip().upper().split(" ")[0][:2]
    if code_prefix in LCC_CODES:
        return True

    return False


def matches_airline_filter(offer: FlightOffer, route: RouteConfig) -> bool:
    """檢查單筆航班報價是否符合航線的轉機、廉航與航空公司篩選條件。"""
    if route.max_stops is not None and offer.stops > route.max_stops:
        return False

    lcc_flag = offer.is_lcc or is_lcc_airline(offer.airline, offer.flight_number)
    if route.exclude_lcc and lcc_flag:
        return False

    airline_lower = offer.airline.lower()
    flight_lower = offer.flight_number.lower()

    if route.include_airlines:
        matched_include = any(
            kw.lower() in airline_lower or kw.lower() in flight_lower
            for kw in route.include_airlines
        )
        if not matched_include:
            return False

    if route.exclude_airlines:
        matched_exclude = any(
            kw.lower() in airline_lower or kw.lower() in flight_lower
            for kw in route.exclude_airlines
        )
        if matched_exclude:
            return False

    return True


def filter_offers(offers: list[FlightOffer], route: RouteConfig) -> list[FlightOffer]:
    """套用篩選條件並依價格由低到高排序。"""
    filtered = [offer for offer in offers if matches_airline_filter(offer, route)]
    filtered.sort(key=lambda item: (item.price, item.stops, item.outbound_date))
    return filtered
