"""LINE 便宜機票即時監測系統完整單元測試。"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from src.airline_filter import filter_offers, is_lcc_airline
from src.config_loader import load_config
from src.history_store import HistoryAndStateStore
from src.line_notifier import build_combined_flex_message
from src.main import run_radar
from src.models import (
    AlertDecision,
    FlightOffer,
    GlobalSettings,
    RouteConfig,
    RouteScanResult,
)
from src.providers.amadeus_provider import AmadeusProvider
from src.providers.base import BaseFlightProvider, ProviderQueryResult, parse_price_int
from src.providers.mock_provider import MockProvider
from src.providers.router import ProviderRouter
from src.providers.serpapi_provider import SerpApiProvider
from src.providers.travelpayouts_provider import TravelpayoutsProvider
from src.scanner import build_date_pairs, scan_route


class FailingProvider(BaseFlightProvider):
    name = "failing"

    def is_available(self) -> bool:
        return True

    def search_date_pair(self, route, outbound_date, return_date, settings):
        raise RuntimeError("模擬來源暫時限流")


class EmptyProvider(BaseFlightProvider):
    name = "fast_flights"

    def is_available(self) -> bool:
        return True

    def search_date_pair(self, route, outbound_date, return_date, settings):
        return ProviderQueryResult(offers=[], price_insights=None)


def _route(
    *,
    route_id: str = "r1",
    mode: str = "fixed",
    outbound_date: str = "2027-04-02",
    return_date: str = "2027-04-07",
    month: str = "2027-04",
    trip_days: int = 5,
    scan_step_days: int = 5,
    target_price: int = 11000,
    exclude_lcc: bool = False,
    include_airlines: tuple[str, ...] = (),
    exclude_airlines: tuple[str, ...] = (),
) -> RouteConfig:
    return RouteConfig(
        id=route_id,
        name="台北桃園 → 東京成田",
        enabled=True,
        mode=mode,
        departure_id="TPE",
        arrival_id="NRT",
        trip_type="round_trip",
        target_price=target_price,
        outbound_date=outbound_date,
        return_date=return_date,
        month=month,
        trip_days=trip_days,
        scan_step_days=scan_step_days,
        stops="nonstop",
        adults=1,
        travel_class="economy",
        exclude_lcc=exclude_lcc,
        include_airlines=include_airlines,
        exclude_airlines=exclude_airlines,
        provider="auto",
    )


class TestConfigAndFilters(unittest.TestCase):
    def test_load_default_routes_json(self) -> None:
        cfg_path = Path(__file__).resolve().parents[1] / "config" / "routes.json"
        cfg = load_config(cfg_path)
        self.assertEqual(cfg.settings.currency, "TWD")
        self.assertIsInstance(cfg.routes, list)

    def test_price_parsing(self) -> None:
        self.assertEqual(parse_price_int("NT$11,250"), 11250)
        self.assertEqual(parse_price_int("TWD 9,800.00"), 9800)
        self.assertEqual(parse_price_int(8750), 8750)
        self.assertIsNone(parse_price_int("unavailable"))

    def test_lcc_and_airline_filtering(self) -> None:
        self.assertTrue(is_lcc_airline("台灣虎航"))
        self.assertTrue(is_lcc_airline("Peach Aviation"))
        self.assertTrue(is_lcc_airline("Unknown", "IT 200"))
        self.assertFalse(is_lcc_airline("星宇航空", "JX 800"))

        offers = [
            FlightOffer(8500, "TWD", "台灣虎航", "2027-04-02", "2027-04-07", "06:30", "10:40", "3h10m", 0, "mock", "https://example.com", True, "IT 200"),
            FlightOffer(10500, "TWD", "星宇航空", "2027-04-02", "2027-04-07", "08:30", "12:40", "3h10m", 0, "mock", "https://example.com", False, "JX 800"),
            FlightOffer(9900, "TWD", "長榮航空", "2027-04-02", "2027-04-07", "09:00", "16:00", "6h00m", 1, "mock", "https://example.com", False, "BR 198"),
        ]

        # 排除廉航且僅直飛：應只剩星宇航空
        r = _route(exclude_lcc=True)
        res = filter_offers(offers, r)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0].airline, "星宇航空")

        # 白名單限定虎航
        r_inc = _route(include_airlines=("虎航",))
        res_inc = filter_offers(offers, r_inc)
        self.assertEqual([o.airline for o in res_inc], ["台灣虎航"])


class TestScannerAndProviders(unittest.TestCase):
    def test_flexible_month_date_generation(self) -> None:
        r = _route(mode="flexible_month", month="2027-04", trip_days=5, scan_step_days=10)
        pairs = build_date_pairs(r, today=date(2026, 12, 20))
        self.assertEqual(
            pairs,
            [
                ("2027-04-01", "2027-04-06"),
                ("2027-04-11", "2027-04-16"),
                ("2027-04-21", "2027-04-26"),
            ],
        )

        # 過期日期自動略過
        expired = _route(mode="fixed", outbound_date="2026-01-01", return_date="2026-01-05")
        self.assertEqual(build_date_pairs(expired, today=date(2026, 12, 20)), [])

    def test_provider_router_fallback(self) -> None:
        router = ProviderRouter(
            {"failing": FailingProvider(), "mock": MockProvider()},
            ("failing", "mock"),
        )
        r = _route()
        res, used = router.search_date_pair(
            r, "2027-04-02", "2027-04-07", GlobalSettings()
        )
        self.assertEqual(used, "mock")
        self.assertGreaterEqual(len(res.offers), 2)

    def test_amadeus_and_serpapi_parsers(self) -> None:
        r = _route()
        s = GlobalSettings()

        amadeus = AmadeusProvider("id", "secret")
        amadeus_payload = {
            "dictionaries": {"carriers": {"JX": "STARLUX AIRLINES"}},
            "data": [
                {
                    "price": {"currency": "TWD", "grandTotal": "10890.00"},
                    "itineraries": [
                        {
                            "duration": "PT3H20M",
                            "segments": [
                                {
                                    "carrierCode": "JX",
                                    "number": "800",
                                    "departure": {"at": "2027-04-02T08:30:00"},
                                    "arrival": {"at": "2027-04-02T12:50:00"},
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        a_res = amadeus.parse_response(amadeus_payload, r, "2027-04-02", "2027-04-07", s)
        self.assertEqual(a_res.offers[0].price, 10890)
        self.assertEqual(a_res.offers[0].duration_text, "3 小時 20 分")

        serp = SerpApiProvider("key")
        serp_payload = {
            "search_metadata": {"google_flights_url": "https://www.google.com/travel/flights?x=1"},
            "price_insights": {"price_level": "low", "typical_price_range": [12000, 15000]},
            "best_flights": [
                {
                    "price": 9500,
                    "total_duration": 195,
                    "flights": [
                        {
                            "airline": "星宇航空",
                            "flight_number": "JX 800",
                            "departure_airport": {"time": "2027-04-02 08:30"},
                            "arrival_airport": {"time": "2027-04-02 12:45"},
                            "duration": 195,
                        }
                    ],
                }
            ],
        }
        s_res = serp.parse_response(serp_payload, r, "2027-04-02", "2027-04-07", s)
        self.assertEqual(s_res.offers[0].price, 9500)
        self.assertEqual(s_res.price_insights.level_zh, "偏低（划算）")

    def test_travelpayouts_parser_and_smart_routing(self) -> None:
        s = GlobalSettings()
        tp = TravelpayoutsProvider("dummy-token")
        r_flex = _route(
            route_id="tpe-kul",
            mode="flexible_month",
            month="2027-07",
            trip_days=7,
            target_price=17000,
            exclude_lcc=True,
        )
        tp_payload = {
            "success": True,
            "data": [
                {
                    "airline": "MH",
                    "flight_number": "367",
                    "price": 12800,
                    "departure_at": "2027-07-05T15:10:00+08:00",
                    "return_at": "2027-07-12T09:15:00+08:00",
                    "transfers": 0,
                    "duration_to": 285,
                },
                {
                    "airline": "AK",
                    "flight_number": "1511",
                    "price": 7500,
                    "departure_at": "2027-07-06T10:00:00+08:00",
                    "return_at": "2027-07-13T15:00:00+08:00",
                    "transfers": 0,
                    "duration_to": 280,
                },
                {
                    "airline": "MH",
                    "flight_number": "367",
                    "price": 9999,
                    "departure_at": "2027-07-01T15:10:00+08:00",
                    "return_at": "2027-07-20T09:15:00+08:00",  # 19 天，超出 7±1 範圍應略過
                    "transfers": 0,
                    "duration_to": 285,
                },
            ],
        }
        parsed = tp.parse_response(tp_payload, r_flex, s, expected_trip_days=7)
        self.assertEqual(len(parsed.offers), 2)
        filtered = filter_offers(parsed.offers, r_flex)
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0].airline, "馬來西亞航空")
        self.assertEqual(filtered[0].price, 12800)

        # 驗證智慧分流：彈性月份優先 travelpayouts，serpapi 排最後備援（並搭配 3 組抽樣額度保護）
        router = ProviderRouter(
            {
                "fast_flights": EmptyProvider(),
                "serpapi": SerpApiProvider("serp-key"),
                "travelpayouts": TravelpayoutsProvider("tp-token"),
            },
            ("fast_flights", "serpapi", "travelpayouts"),
        )
        flex_order = router.resolve_order(r_flex)
        self.assertEqual(flex_order, ["travelpayouts", "fast_flights", "serpapi"])

        r_fixed = _route(mode="fixed")
        fixed_order = router.resolve_order(r_fixed)
        self.assertEqual(fixed_order, ["fast_flights", "serpapi", "travelpayouts"])


class TestHistoryAndLineFlex(unittest.TestCase):
    def test_history_cooldown_and_combined_flex(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = HistoryAndStateStore(Path(tmp) / "state.json", Path(tmp) / "history.json")
            settings = GlobalSettings(cooldown_hours=24, min_price_drop=300)
            r1 = _route(route_id="r1", target_price=11000)
            r2 = _route(route_id="r2", mode="flexible_month", scan_step_days=10, target_price=12000)
            router = ProviderRouter({"mock": MockProvider()}, ("mock",))

            scan1 = scan_route(r1, settings, router, today=date(2026, 12, 20))
            scan2 = scan_route(r2, settings, router, today=date(2026, 12, 20))
            self.assertIsNotNone(scan1.cheapest)
            self.assertIsNotNone(scan2.cheapest)

            t0 = datetime(2026, 12, 20, 1, 0, tzinfo=timezone.utc)
            dec1 = store.evaluate(r1, 9500, settings, now=t0)
            self.assertTrue(dec1.should_notify)
            store.record_scan(r1, scan1.cheapest, settings, notified=True, now=t0)

            # 冷卻期內未再降 300 不推播
            t1 = t0 + timedelta(hours=4)
            dec_cool = store.evaluate(r1, scan1.cheapest.price - 100, settings, now=t1)
            self.assertFalse(dec_cool.should_notify)

            # 再降 400 立即推播
            dec_drop = store.evaluate(r1, scan1.cheapest.price - 400, settings, now=t1)
            self.assertTrue(dec_drop.should_notify)

            store.save(now=t0)
            self.assertTrue((Path(tmp) / "history.json").exists())

            # 驗證 2 條達標航線合併成單一則 Flex Carousel（只耗 1 則免費額度）
            flex = build_combined_flex_message(
                [
                    (scan1, AlertDecision(True, "低於目標價", None, 10800, None)),
                    (scan2, AlertDecision(True, "低於目標價", None, 11900, None)),
                ],
                settings,
            )
            self.assertEqual(flex["type"], "flex")
            self.assertEqual(flex["contents"]["type"], "carousel")
            self.assertEqual(len(flex["contents"]["contents"]), 2)

    def test_end_to_end_mock_dry_run(self) -> None:
        cfg_path = Path(__file__).resolve().parents[1] / "config" / "routes.json"
        cfg = load_config(cfg_path)
        with tempfile.TemporaryDirectory() as tmp:
            store = HistoryAndStateStore(Path(tmp) / "state.json", Path(tmp) / "history.json")
            router = ProviderRouter({"mock": MockProvider()}, ("mock",))
            errors = run_radar(cfg, router=router, store=store, notifier=None, dry_run=True)
            self.assertEqual(errors, 0)


if __name__ == "__main__":
    unittest.main()
