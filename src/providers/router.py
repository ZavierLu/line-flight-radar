"""多機票資料來源自動切換與備援路由器。"""

from __future__ import annotations

import logging

from src.models import GlobalSettings, RouteConfig, Secrets
from src.providers.amadeus_provider import AmadeusProvider
from src.providers.base import BaseFlightProvider, ProviderQueryResult
from src.providers.fast_flights_provider import FastFlightsProvider
from src.providers.mock_provider import MockProvider
from src.providers.serpapi_provider import SerpApiProvider

logger = logging.getLogger("flight-radar")


class ProviderRouter:
    """依優先順序嘗試查詢，若主來源失敗或限流則自動降級至下一個可用來源。"""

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
            "amadeus": AmadeusProvider(
                secrets.amadeus_client_id,
                secrets.amadeus_client_secret,
                env=secrets.amadeus_env,
            ),
            "serpapi": SerpApiProvider(secrets.serpapi_api_key),
            "mock": MockProvider(),
        }
        return cls(providers, settings.provider_order)

    def resolve_order(self, route: RouteConfig) -> list[str]:
        if route.provider != "auto":
            ordered = [route.provider] + [
                p for p in self.default_order if p != route.provider
            ]
        else:
            ordered = list(self.default_order)

        available: list[str] = []
        for name in ordered:
            provider = self.providers.get(name)
            if provider and provider.is_available():
                available.append(name)
        return available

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
                "沒有任何可用的機票資料來源！請確認已安裝 fast-flights，或已設定 AMADEUS / SERPAPI 金鑰。"
            )

        errors: list[str] = []
        for provider_name in candidates:
            provider = self.providers[provider_name]
            try:
                result = provider.search_date_pair(
                    route, outbound_date, return_date, settings
                )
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

        raise RuntimeError(
            f"所有資料來源皆查詢失敗（{outbound_date}）：" + " | ".join(errors)
        )
