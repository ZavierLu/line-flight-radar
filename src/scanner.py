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


def _sample_evenly(
    pairs: list[tuple[str, str | None]], max_count: int
) -> list[tuple[str, str | None]]:
    """從整月日期清單中均勻挑選最多 max_count 組（月初、月中、月底），節省付費/限量 API 額度。"""
    if len(pairs) <= max_count:
        return pairs
    if max_count <= 1:
        return [pairs[len(pairs) // 2]]
    step = (len(pairs) - 1) / (max_count - 1)
    indices = sorted({round(i * step) for i in range(max_count)})
    return [pairs[i] for i in indices]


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

    # 彈性整月模式：優先使用 Travelpayouts 1 次查完整月（不消耗 SerpApi 250 次免費額度）
    if route.mode == "flexible_month":
        direct_res = router.search_flexible_month_direct(route, settings)
        if direct_res is not None:
            query_res, provider_name = direct_res
            current_date = today or datetime.now(TAIPEI_TZ).date()
            valid_future = [
                o
                for o in query_res.offers
                if date.fromisoformat(o.outbound_date) > current_date
            ]
            filtered_month = filter_offers(valid_future, route)
            if filtered_month:
                # 每個出發日保留最便宜的那 1 筆，再取整月最便宜排序
                best_per_day: dict[str, FlightOffer] = {}
                for offer in filtered_month:
                    key = f"{offer.outbound_date}|{offer.return_date or ''}"
                    if key not in best_per_day or offer.price < best_per_day[key].price:
                        best_per_day[key] = offer
                ranked = sorted(
                    best_per_day.values(),
                    key=lambda item: (item.price, item.stops, item.outbound_date),
                )
                return RouteScanResult(
                    route=route,
                    offers=ranked,
                    provider_used=provider_name,
                    scanned_date_pairs=len(best_per_day),
                    price_insights=query_res.price_insights,
                    warnings=[],
                )

    collected: list[FlightOffer] = []
    warnings: list[str] = []
    providers_used: list[str] = []
    best_insights: PriceInsights | None = None

    serpapi_quota_capped = False
    active_pairs = list(date_pairs)
    idx = 0
    while idx < len(active_pairs):
        out_date, ret_date = active_pairs[idx]
        if idx > 0 and settings.request_delay_seconds > 0:
            candidates = router.resolve_order(route)
            if candidates != ["mock"]:
                time.sleep(settings.request_delay_seconds)

        try:
            query_res, provider_name = router.search_date_pair(
                route, out_date, ret_date, settings
            )
            if provider_name not in providers_used:
                providers_used.append(provider_name)

            # 保護 SerpApi 免費額度（250次/月）：彈性整月模式若降級成 SerpApi，
            # 自動縮減為全月均勻抽樣 3 組代表日期（月初、月中、月底），避免單次狂燒 15 次額度！
            if (
                route.mode == "flexible_month"
                and provider_name == "serpapi"
                and not serpapi_quota_capped
                and len(active_pairs) > 3
            ):
                serpapi_quota_capped = True
                remaining_sampled = _sample_evenly(active_pairs[idx + 1 :], 2)
                active_pairs = active_pairs[: idx + 1] + remaining_sampled
                logger.info(
                    "[%s] 彈性月份啟用 SerpApi 免費額度保護：本月改均勻抽樣 %d 組代表日期。",
                    route.id,
                    len(active_pairs),
                )

            filtered_day = filter_offers(query_res.offers, route)
            if route.mode == "flexible_month":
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

        idx += 1

    collected.sort(key=lambda item: (item.price, item.stops, item.outbound_date))

    return RouteScanResult(
        route=route,
        offers=collected,
        provider_used="+".join(providers_used) if providers_used else "failed",
        scanned_date_pairs=len(active_pairs),
        price_insights=best_insights,
        warnings=warnings,
    )
