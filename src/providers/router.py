"""多機票資料來源智慧分流與自動備援路由器。"""

from __future__ import annotations

import logging

from src.models import GlobalSettings, RouteConfig, Secrets
from src.providers.amadeus_provider import AmadeusProvider
from src.providers.base import BaseFlightProvider, ProviderQueryResult
from src.providers.fast_flights_provider import FastFlightsProvider
from src.providers.mock_provider import MockProvider
from src.providers.serpapi_provider import SerpApiProvider
from src.providers.travelpayouts_provider import TravelpayoutsProvider

logger = logging.getLogger("flight-radar")


class ProviderRouter:
    """依航線模式智慧分流，並在來源失敗或回傳 0 筆時自動降級至備援來源。

    智慧分流規則（provider == "auto"）：
    - 固定日期（fixed）：優先 fast_flights（本機免額度）→ SerpApi（即時最精準）→ Travelpayouts（免費備援）
    - 彈性月份（flexible_month）：優先 Travelpayouts（1 次查整月、免費無上限）→ fast_flights
      （自動保護 SerpApi 每月 250 次免費額度，不讓整月 15 次迴圈誤燒 SerpApi！）
    """

    def __init__(
        self,
        providers: dict[str, BaseFlightProvider],
        default_order: tuple[str, ...],
    ) -> None:
        self.providers = providers
        self.default_order = default_order

    @classmethod
    def from_secrets(
        cls,
        secrets: Secrets,
        settings: GlobalSettings,
        *,
        force_mock: bool = False,
    ) -> "ProviderRouter":
        if force_mock:
            return cls({"mock": MockProvider()}, ("mock",))

        providers: dict[str, BaseFlightProvider] = {
            "fast_flights": FastFlightsProvider(),
            "serpapi": SerpApiProvider(secrets.serpapi_api_key),
            "travelpayouts": TravelpayoutsProvider(secrets.travelpayouts_api_token),
            "amadeus": AmadeusProvider(
                secrets.amadeus_client_id,
                secrets.amadeus_client_secret,
                env=secrets.amadeus_env,
            ),
            "mock": MockProvider(),
        }
        return cls(providers, settings.provider_order)

    def resolve_order(self, route: RouteConfig) -> list[str]:
        if route.provider != "auto":
            ordered = [route.provider] + [
                p for p in self.default_order if p != route.provider
            ]
        elif route.mode == "flexible_month":
            # 彈性整月模式：優先用免費的 travelpayouts 與 fast_flights，最後才以 serpapi 抽樣備援
            ordered = [p for p in self.default_order if p not in ("travelpayouts", "serpapi")]
            ordered.insert(0, "travelpayouts")
            ordered.append("serpapi")
        else:
            # 固定日期模式：確保 serpapi 與 travelpayouts 都在自動備援鏈中
            ordered = list(self.default_order)
            for fallback in ("serpapi", "travelpayouts"):
                if fallback not in ordered:
                    ordered.append(fallback)

        available: list[str] = []
        for name in ordered:
            provider = self.providers.get(name)
            if provider and provider.is_available() and name not in available:
                available.append(name)
        return available

    def search_flexible_month_direct(
        self, route: RouteConfig, settings: GlobalSettings
    ) -> tuple[ProviderQueryResult, str] | None:
        """若可用 Travelpayouts，用 1 次 API 呼叫直接掃完整個月，省下 15 倍時間與額度。"""
        if route.mode != "flexible_month":
            return None
        if route.provider not in ("auto", "travelpayouts"):
            return None

        tp = self.providers.get("travelpayouts")
        if not isinstance(tp, TravelpayoutsProvider) or not tp.is_available():
            return None

        try:
            logger.info(
                "彈性月份模式啟用 Travelpayouts 整月快查（1 次查詢掃描 %s 全月，零消耗 SerpApi 額度）",
                route.month,
            )
            result = tp.search_flexible_month(route, settings)
            if result.offers:
                return result, tp.name
            logger.warning(
                "Travelpayouts 查無 %s (%s) 快取票價，將自動改試逐日掃描來源...",
                route.id,
                route.month,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Travelpayouts 整月查詢 %s 失敗：%s，將自動改試逐日掃描來源...",
                route.id,
                exc,
            )
        return None

    def search_date_pair(
        self,
        route: RouteConfig,
        outbound_date: str,
        return_date: str | None,
        settings: GlobalSettings,
    ) -> tuple[ProviderQueryResult, str]:
        candidates = self.resolve_order(route)
        if not candidates:
            raise RuntimeError(
                "沒有任何可用的機票資料來源！請確認已安裝 fast-flights，或已設定 SERPAPI_API_KEY / TRAVELPAYOUTS_API_TOKEN。"
            )

        errors: list[str] = []
        last_empty_result: tuple[ProviderQueryResult, str] | None = None

        for idx, provider_name in enumerate(candidates):
            provider = self.providers[provider_name]
            try:
                result = provider.search_date_pair(
                    route, outbound_date, return_date, settings
                )
                if result.offers:
                    return result, provider_name
                last_empty_result = (result, provider_name)
                if idx < len(candidates) - 1:
                    logger.warning(
                        "資料來源 '%s' 查詢 %s (%s) 回傳 0 筆航班（雲端 IP 可能受限），自動切換備援來源...",
                        provider_name,
                        route.id,
                        outbound_date,
                    )
                    continue
                return result, provider_name
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "資料來源 '%s' 查詢 %s (%s) 失敗：%s，嘗試備援來源...",
                    provider_name,
                    route.id,
                    outbound_date,
                    exc,
                )
                errors.append(f"{provider_name}: {exc}")

        if last_empty_result is not None:
            return last_empty_result

        raise RuntimeError(
            f"所有資料來源皆查詢失敗（{outbound_date}）：" + " | ".join(errors)
        )
