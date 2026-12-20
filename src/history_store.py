"""歷史最低價、價格趨勢紀錄（history.json）與防洗版狀態管理（state.json）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

from src.models import (
    AlertDecision,
    FlightOffer,
    GlobalSettings,
    RouteConfig,
)


class HistoryAndStateStore:
    """同時管理防重複推播狀態（state.json）與價格走勢時間序列（history.json）。"""

    def __init__(
        self,
        state_path: str | Path,
        history_path: str | Path,
    ) -> None:
        self.state_path = Path(state_path)
        self.history_path = Path(history_path)
        self.state_data: dict[str, Any] = {"routes": {}, "updated_at": None}
        self.history_data: dict[str, Any] = {"routes": {}, "updated_at": None}
        self._load()

    def _load(self) -> None:
        if self.state_path.exists():
            with self.state_path.open("r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict) and isinstance(loaded.get("routes"), dict):
                self.state_data = loaded

        if self.history_path.exists():
            with self.history_path.open("r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict) and isinstance(loaded.get("routes"), dict):
                self.history_data = loaded

    def save(self, now: datetime | None = None) -> None:
        now_iso = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        self.state_data["updated_at"] = now_iso
        self.history_data["updated_at"] = now_iso

        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        with self.state_path.open("w", encoding="utf-8") as f:
            json.dump(self.state_data, f, ensure_ascii=False, indent=2)
            f.write("\n")

        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        with self.history_path.open("w", encoding="utf-8") as f:
            json.dump(self.history_data, f, ensure_ascii=False, indent=2)
            f.write("\n")

    def get_average_price(self, route_id: str) -> int | None:
        route_hist = (self.history_data.get("routes") or {}).get(route_id) or {}
        points = route_hist.get("points") or []
        prices = [int(p["price"]) for p in points if p.get("price") is not None]
        if not prices:
            return None
        return int(round(sum(prices) / len(prices)))

    def evaluate(
        self,
        route: RouteConfig,
        current_price: int,
        settings: GlobalSettings,
        now: datetime | None = None,
    ) -> AlertDecision:
        """判斷本次查到的最低價是否應納入推播。"""
        now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        record = dict((self.state_data.get("routes") or {}).get(route.state_key) or {})

        prev_lowest = record.get("lowest_price")
        last_notified_price = record.get("last_notified_price")
        last_notified_at_raw = record.get("last_notified_at")
        avg_price = self.get_average_price(route.id)

        within_cooldown = False
        if last_notified_at_raw:
            try:
                last_dt = datetime.fromisoformat(last_notified_at_raw)
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                within_cooldown = (now_utc - last_dt) < timedelta(
                    hours=settings.cooldown_hours
                )
            except ValueError:
                within_cooldown = False

        is_below_target = current_price <= route.target_price
        is_new_low = prev_lowest is not None and current_price < int(prev_lowest)

        if not is_below_target:
            if (
                not settings.notify_only_below_target
                and settings.notify_on_new_low
                and is_new_low
                and not within_cooldown
            ):
                return AlertDecision(
                    should_notify=True,
                    reason=f"創下監測以來歷史新低（原最低 {int(prev_lowest):,}）",
                    previous_lowest_price=int(prev_lowest),
                    average_price=avg_price,
                    last_notified_price=last_notified_price,
                )
            return AlertDecision(
                should_notify=False,
                reason=f"目前最低價 {current_price:,} 高於目標價 {route.target_price:,}",
                previous_lowest_price=prev_lowest,
                average_price=avg_price,
                last_notified_price=last_notified_price,
            )

        if last_notified_price is None:
            return AlertDecision(
                should_notify=True,
                reason=f"首次低於目標價 {route.target_price:,}",
                previous_lowest_price=prev_lowest,
                average_price=avg_price,
                last_notified_price=None,
            )

        drop_from_last = int(last_notified_price) - current_price
        if drop_from_last >= settings.min_price_drop:
            return AlertDecision(
                should_notify=True,
                reason=f"比上次推播價 ({int(last_notified_price):,}) 再降 {drop_from_last:,}",
                previous_lowest_price=prev_lowest,
                average_price=avg_price,
                last_notified_price=int(last_notified_price),
            )

        if not within_cooldown:
            return AlertDecision(
                should_notify=True,
                reason=f"冷卻期已過且仍低於目標價 {route.target_price:,}",
                previous_lowest_price=prev_lowest,
                average_price=avg_price,
                last_notified_price=int(last_notified_price),
            )

        return AlertDecision(
            should_notify=False,
            reason=(
                f"冷卻時間（{settings.cooldown_hours:g} 小時）內已推播過 "
                f"{int(last_notified_price):,}，降幅未達 {settings.min_price_drop:,}"
            ),
            previous_lowest_price=prev_lowest,
            average_price=avg_price,
            last_notified_price=int(last_notified_price),
        )

    def record_scan(
        self,
        route: RouteConfig,
        cheapest: FlightOffer,
        settings: GlobalSettings,
        *,
        notified: bool,
        now: datetime | None = None,
    ) -> None:
        """記錄最新掃描結果至 state.json 與 history.json。"""
        now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        now_iso = now_utc.isoformat()

        # 1. 更新 state.json
        state_routes = self.state_data.setdefault("routes", {})
        rec = dict(state_routes.get(route.state_key) or {})
        prev_lowest = rec.get("lowest_price")
        if prev_lowest is None or cheapest.price < int(prev_lowest):
            rec["lowest_price"] = cheapest.price
            rec["lowest_price_at"] = now_iso
            rec["lowest_outbound_date"] = cheapest.outbound_date
            rec["lowest_return_date"] = cheapest.return_date
            rec["lowest_airline"] = cheapest.airline

        rec["route_id"] = route.id
        rec["route_name"] = route.name
        rec["last_checked_at"] = now_iso
        rec["last_checked_price"] = cheapest.price
        rec["last_checked_airline"] = cheapest.airline
        rec["last_provider"] = cheapest.provider

        if notified:
            rec["last_notified_at"] = now_iso
            rec["last_notified_price"] = cheapest.price

        state_routes[route.state_key] = rec

        # 2. 更新 history.json（供網頁圖表與平均價計算使用）
        hist_routes = self.history_data.setdefault("routes", {})
        hist_entry = dict(hist_routes.get(route.id) or {})
        # 若成人人數改變（例如 3 人改成 1 人），自動重置歷史點位避免不同人數總價混在一起
        prev_adults = hist_entry.get("adults")
        if prev_adults is not None and int(prev_adults) != route.adults:
            points: list[dict[str, Any]] = []
        else:
            points = list(hist_entry.get("points") or [])
        # 若先前沒記錄過 adults 且最新價比歷史點位差距過大（例如從 3 人降為 1 人），也僅保留人數一致的資料
        if prev_adults is None and points and route.adults == 1:
            last_p = int(points[-1].get("price") or 0)
            if last_p > cheapest.price * 2.2:
                points = []
        points.append(
            {
                "ts": now_iso,
                "price": cheapest.price,
                "airline": cheapest.airline,
                "outbound_date": cheapest.outbound_date,
                "return_date": cheapest.return_date,
                "stops": cheapest.stops,
                "provider": cheapest.provider,
                "is_lcc": cheapest.is_lcc,
                "booking_url": cheapest.booking_url,
            }
        )
        if len(points) > settings.history_retention_points:
            points = points[-settings.history_retention_points :]

        prices = [int(p["price"]) for p in points]
        hist_entry.update(
            {
                "id": route.id,
                "name": route.name,
                "departure_id": route.departure_id,
                "arrival_id": route.arrival_id,
                "mode": route.mode,
                "adults": route.adults,
                "target_price": route.target_price,
                "currency": settings.currency,
                "latest_price": cheapest.price,
                "lowest_price": min(prices),
                "highest_price": max(prices),
                "average_price": int(round(sum(prices) / len(prices))),
                "last_checked_at": now_iso,
                "points": points,
            }
        )
        hist_routes[route.id] = hist_entry
