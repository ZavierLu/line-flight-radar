"""設定檔（config/routes.json）與環境變數載入模組。"""

from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from src.models import (
    AppConfig,
    GlobalSettings,
    RouteConfig,
    STOPS_MAX_COUNT,
    Secrets,
    TRAVEL_CLASS_SERPAPI,
    TRIP_TYPE_SERPAPI,
)

VALID_MODES = {"fixed", "flexible_month"}
VALID_PROVIDERS = {"auto", "fast_flights", "serpapi", "travelpayouts", "amadeus", "mock"}


def _validate_iso_date(value: str, field_name: str, route_id: str) -> str:
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(
            f"航線 '{route_id}' 的 {field_name} 格式錯誤（須為 YYYY-MM-DD）：{value}"
        ) from exc
    return value


def _validate_month(value: str, route_id: str) -> str:
    parts = value.split("-")
    if len(parts) != 2 or len(parts[0]) != 4 or len(parts[1]) != 2:
        raise ValueError(f"航線 '{route_id}' 的 month 格式錯誤（須為 YYYY-MM）：{value}")
    year, month = int(parts[0]), int(parts[1])
    if not (2020 <= year <= 2100 and 1 <= month <= 12):
        raise ValueError(f"航線 '{route_id}' 的 month 超出合法範圍：{value}")
    return f"{year:04d}-{month:02d}"


def _clean_str_tuple(raw: Any) -> tuple[str, ...]:
    if not raw:
        return ()
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",")]
    else:
        items = [str(part).strip() for part in raw]
    return tuple(item for item in items if item)


def _parse_route(raw: dict[str, Any]) -> RouteConfig:
    route_id = str(raw.get("id", "")).strip()
    if not route_id:
        raise ValueError("航線設定缺少 id")

    mode = str(raw.get("mode", "fixed")).strip().lower()
    if mode not in VALID_MODES:
        raise ValueError(f"航線 '{route_id}' 的 mode 無效：{mode}（僅支援 {sorted(VALID_MODES)}）")

    trip_type = str(raw.get("trip_type", "round_trip")).strip().lower()
    if trip_type not in TRIP_TYPE_SERPAPI:
        raise ValueError(f"航線 '{route_id}' 的 trip_type 無效：{trip_type}")

    stops = str(raw.get("stops", "any")).strip().lower()
    if stops not in STOPS_MAX_COUNT:
        raise ValueError(f"航線 '{route_id}' 的 stops 無效：{stops}")

    travel_class = str(raw.get("travel_class", "economy")).strip().lower()
    if travel_class not in TRAVEL_CLASS_SERPAPI:
        raise ValueError(f"航線 '{route_id}' 的 travel_class 無效：{travel_class}")

    provider = str(raw.get("provider", "auto")).strip().lower()
    if provider not in VALID_PROVIDERS:
        raise ValueError(f"航線 '{route_id}' 的 provider 無效：{provider}")

    departure_id = str(raw.get("departure_id", "")).strip().upper()
    arrival_id = str(raw.get("arrival_id", "")).strip().upper()
    if len(departure_id) != 3 or len(arrival_id) != 3:
        raise ValueError(
            f"航線 '{route_id}' 的出發／抵達機場代碼須為 3 碼 IATA 代碼（例如 TPE、NRT）"
        )

    target_price = int(raw.get("target_price", 0))
    if target_price <= 0:
        raise ValueError(f"航線 '{route_id}' 的 target_price 必須大於 0")

    adults = max(1, int(raw.get("adults", 1)))
    outbound_date = str(raw.get("outbound_date") or "").strip()
    return_date = str(raw.get("return_date") or "").strip()
    month = str(raw.get("month") or "").strip()
    trip_days = max(1, int(raw.get("trip_days", 5)))
    scan_step_days = max(1, min(7, int(raw.get("scan_step_days", 2))))

    if mode == "fixed":
        outbound_date = _validate_iso_date(outbound_date, "outbound_date", route_id)
        if trip_type == "round_trip":
            return_date = _validate_iso_date(return_date, "return_date", route_id)
            if date.fromisoformat(return_date) < date.fromisoformat(outbound_date):
                raise ValueError(
                    f"航線 '{route_id}' 的回程日期不可早於出發日期（{outbound_date} ～ {return_date}）"
                )
        else:
            return_date = ""
    else:
        month = _validate_month(month, route_id)

    return RouteConfig(
        id=route_id,
        name=str(raw.get("name") or f"{departure_id} → {arrival_id}").strip(),
        enabled=bool(raw.get("enabled", True)),
        mode=mode,
        departure_id=departure_id,
        arrival_id=arrival_id,
        trip_type=trip_type,
        target_price=target_price,
        outbound_date=outbound_date,
        return_date=return_date,
        month=month,
        trip_days=trip_days,
        scan_step_days=scan_step_days,
        stops=stops,
        adults=adults,
        travel_class=travel_class,
        exclude_lcc=bool(raw.get("exclude_lcc", False)),
        include_airlines=_clean_str_tuple(raw.get("include_airlines")),
        exclude_airlines=_clean_str_tuple(raw.get("exclude_airlines")),
        provider=provider,
    )


def load_config(config_path: str | Path) -> AppConfig:
    """從 JSON 設定檔載入並驗證航線與全域設定。"""
    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"找不到設定檔：{path}")

    with path.open("r", encoding="utf-8") as f:
        data = json.load(f) or {}

    raw_settings = data.get("settings") or {}
    provider_order = _clean_str_tuple(
        raw_settings.get("provider_order") or ["fast_flights", "serpapi", "travelpayouts"]
    )
    valid_order = tuple(p.lower() for p in provider_order if p.lower() in VALID_PROVIDERS)
    if not valid_order:
        valid_order = ("fast_flights", "serpapi", "travelpayouts")

    settings = GlobalSettings(
        currency=str(raw_settings.get("currency", "TWD")).strip().upper(),
        language=str(raw_settings.get("language", "zh-tw")).strip(),
        country=str(raw_settings.get("country", "tw")).strip().lower(),
        provider_order=valid_order,
        cooldown_hours=float(raw_settings.get("cooldown_hours", 24.0)),
        min_price_drop=int(raw_settings.get("min_price_drop", 300)),
        notify_only_below_target=bool(
            raw_settings.get("notify_only_below_target", True)
        ),
        notify_on_new_low=bool(raw_settings.get("notify_on_new_low", True)),
        max_results_per_route=max(1, int(raw_settings.get("max_results_per_route", 3))),
        request_delay_seconds=max(
            0.0, float(raw_settings.get("request_delay_seconds", 1.2))
        ),
        history_retention_points=max(
            10, int(raw_settings.get("history_retention_points", 180))
        ),
    )

    routes = [_parse_route(item) for item in (data.get("routes") or [])]
    seen_ids: set[str] = set()
    for route in routes:
        if route.id in seen_ids:
            raise ValueError(f"設定檔中出現重複的航線 id：{route.id}")
        seen_ids.add(route.id)

    return AppConfig(settings=settings, routes=routes)


def load_secrets(*, require_line: bool = True) -> Secrets:
    """從 .env 與系統環境變數讀取敏感金鑰。"""
    load_dotenv()

    line_token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    raw_targets = os.getenv("LINE_TARGET_ID", "").strip()
    target_ids = tuple(t.strip() for t in raw_targets.split(",") if t.strip())

    if require_line:
        missing: list[str] = []
        if not line_token:
            missing.append("LINE_CHANNEL_ACCESS_TOKEN")
        if not target_ids:
            missing.append("LINE_TARGET_ID")
        if missing:
            raise EnvironmentError(
                "缺少必要的 LINE 環境變數："
                + ", ".join(missing)
                + "。請檢查 .env 或 GitHub Secrets 設定。"
            )

    amadeus_env = os.getenv("AMADEUS_ENV", "test").strip().lower()
    if amadeus_env not in {"test", "production"}:
        amadeus_env = "test"

    return Secrets(
        line_channel_access_token=line_token,
        line_target_ids=target_ids,
        serpapi_api_key=os.getenv("SERPAPI_API_KEY", "").strip(),
        travelpayouts_api_token=os.getenv("TRAVELPAYOUTS_API_TOKEN", "").strip(),
        amadeus_client_id=os.getenv("AMADEUS_CLIENT_ID", "").strip(),
        amadeus_client_secret=os.getenv("AMADEUS_CLIENT_SECRET", "").strip(),
        amadeus_env=amadeus_env,
    )
