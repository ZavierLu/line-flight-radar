"""固定日期與「彈性月份整月掃描」引擎模組。"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone
import logging
import time

from src.airline_filter import filter_offers
from src.models import (
    FlightOffer,
    GlobalSettings,
    PriceInsights,
    RouteConfig,
    RouteScanResult,
)
from src.providers.router import ProviderRouter

logger = logging.getLogger("flight-radar")
TAIPEI_TZ = timezone(timedelta(hours=8))


def build_date_pairs(
    route: RouteConfig, *, today: date | None = None
) -> list[tuple[str, str | None]]:
    """依據航線模式產生要掃描的（出發日, 回程日）清單，並自動排除過期日期。"""
    current_date = today or datetime.now(TAIPEI_TZ).date()

    if route.mode == "fixed":
        out_dt = date.fromisoformat(route.outbound_date)
        if out_dt < current_date:
            return []
        ret_str = route.return_date if route.trip_type == "round_trip" else None
        return [(route.outbound_date, ret_str)]

    # flexible_month 模式：掃描指定月份中尚未過期的出發日期
    year_str, month_str = route.month.split("-")
    year, month = int(year_str), int(month_str)
    _, days_in_month = calendar.monthrange(year, month)

    pairs: list[tuple[str, str | None]] = []
    # 至少從明天起算，避免當天已起飛
    earliest_allowed = current_date + timedelta(days=1)

    day = 1
    while day <= days_in_month:
        out_dt = date(year, month, day)
        if out_dt >= earliest_allowed:
            if route.trip_type == "round_trip":
                ret_dt = out_dt + timedelta(days=route.trip_days)
                pairs.append((out_dt.isoformat(), ret_dt.isoformat()))
            else:
                pairs.append((out_dt.isoformat(), None))
        day += route.scan_step_days

    return pairs


def scan_route(
    route: RouteConfig,
    settings: GlobalSettings,
    router: ProviderRouter,
    *,
    today: date | None = None,
) -> RouteScanResult:
    """掃描單一航線（固定日期或整個彈性月份），套用篩選並回傳最便宜排序結果。"""
    date_pairs = build_date_pairs(route, today=today)
    if not date_pairs:
        return RouteScanResult(
            route=route,
            offers=[],
            provider_used="none",
            scanned_date_pairs=0,
            warnings=[f"航線 '{route.name}' 的日期皆已過期，已自動略過。"],
        )

    collected: list[FlightOffer] = []
    warnings: list[str] = []
    providers_used: list[str] = []
    best_insights: PriceInsights | None = None

    for idx, (out_date, ret_date) in enumerate(date_pairs):
        if idx > 0 and settings.request_delay_seconds > 0:
            # 模擬模式不需要等待延遲
            candidates = router.resolve_order(route)
            if candidates != ["mock"]:
                time.sleep(settings.request_delay_seconds)

        try:
            query_res, provider_name = router.search_date_pair(
                route, out_date, ret_date, settings
            )
            if provider_name not in providers_used:
                providers_used.append(provider_name)

            filtered_day = filter_offers(query_res.offers, route)
            if route.mode == "flexible_month":
                # 彈性月份模式：每個出發日期保留最便宜的那 1 筆，方便選出最便宜的多組日期！
                if filtered_day:
                    collected.append(filtered_day[0])
            else:
                collected.extend(filtered_day)

            if query_res.price_insights and best_insights is None:
                best_insights = query_res.price_insights

        except Exception as exc:  # noqa: BLE001
            warn_msg = f"{out_date} 查詢失敗：{exc}"
            warnings.append(warn_msg)
            logger.warning("[%s] %s", route.id, warn_msg)

    collected.sort(key=lambda item: (item.price, item.stops, item.outbound_date))

    return RouteScanResult(
        route=route,
        offers=collected,
        provider_used="+".join(providers_used) if providers_used else "failed",
        scanned_date_pairs=len(date_pairs),
        price_insights=best_insights,
        warnings=warnings,
    )
