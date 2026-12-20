"""LINE 便宜機票監測系統主程式入口。"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import shutil
import sys

from src.config_loader import load_config, load_secrets
from src.history_store import HistoryAndStateStore
from src.line_notifier import LineNotifier, format_plain_summary
from src.models import AlertDecision, AppConfig, RouteScanResult
from src.providers.router import ProviderRouter
from src.scanner import scan_route

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("flight-radar")


def sync_docs_snapshot(
    config_path: Path, history_path: Path, docs_data_dir: Path
) -> None:
    """將最新 routes.json 與 history.json 同步至 docs/data/，供 GitHub Pages 免登入檢視。"""
    docs_data_dir.mkdir(parents=True, exist_ok=True)
    if config_path.exists():
        shutil.copy2(config_path, docs_data_dir / "routes.json")
    if history_path.exists():
        shutil.copy2(history_path, docs_data_dir / "history.json")


def run_radar(
    config: AppConfig,
    *,
    router: ProviderRouter,
    store: HistoryAndStateStore,
    notifier: LineNotifier | None,
    dry_run: bool = False,
    skip_push: bool = False,
    only_route_id: str = "",
) -> int:
    """執行完整掃描與合併推播，回傳發生錯誤的航線數量。"""
    target_routes = [
        r
        for r in config.routes
        if r.enabled and (not only_route_id or r.id == only_route_id)
    ]
    if not target_routes:
        logger.warning("沒有符合條件的啟用航線可掃描。")
        return 0

    logger.info("開始掃描便宜機票，共 %d 條啟用航線。", len(target_routes))
    errors = 0
    pending_alerts: list[tuple[RouteScanResult, AlertDecision]] = []
    scanned_results: list[tuple[RouteScanResult, bool]] = []

    for route in target_routes:
        mode_desc = (
            f"彈性月 {route.month}（玩 {route.trip_days} 天，步長 {route.scan_step_days} 天）"
            if route.mode == "flexible_month"
            else f"固定日 {route.outbound_date}～{route.return_date or '單程'}"
        )
        logger.info(
            "掃描 [%s] %s（%s → %s｜%s｜目標 %s %s）",
            route.id,
            route.name,
            route.departure_id,
            route.arrival_id,
            mode_desc,
            config.settings.currency,
            f"{route.target_price:,}",
        )

        result = scan_route(route, config.settings, router)
        if result.scanned_date_pairs == 0:
            for warn in result.warnings:
                logger.warning(warn)
            continue

        cheapest = result.cheapest
        if cheapest is None:
            logger.warning(
                "航線 [%s] 掃描 %d 組日期後查無符合篩選條件的航班。",
                route.id,
                result.scanned_date_pairs,
            )
            if result.warnings:
                errors += 1
            continue

        decision = store.evaluate(route, cheapest.price, config.settings)
        logger.info(
            "航線 [%s] 最低價：%s %s（%s｜%s｜來源：%s）→ %s（%s）",
            route.id,
            config.settings.currency,
            f"{cheapest.price:,}",
            cheapest.date_label,
            cheapest.airline,
            result.provider_used,
            "納入推播" if decision.should_notify else "不推播",
            decision.reason,
        )

        if decision.should_notify:
            pending_alerts.append((result, decision))
        scanned_results.append((result, decision.should_notify))

    push_succeeded = False
    if pending_alerts:
        if dry_run or skip_push or notifier is None:
            logger.info("\n%s", format_plain_summary(pending_alerts, config.settings))
            push_succeeded = False if (skip_push or notifier is None) else True
        else:
            try:
                sent_count = notifier.send_alerts(pending_alerts, config.settings)
                logger.info(
                    "已將 %d 條達標航線合併為 1 則 LINE Flex 卡片發送（共推播給 %d 個對象）。",
                    len(pending_alerts),
                    sent_count,
                )
                push_succeeded = True
            except Exception as exc:  # noqa: BLE001
                logger.error("LINE 推播發送失敗：%s", exc)
                errors += 1

    if not dry_run:
        for result, wanted_notify in scanned_results:
            if result.cheapest is not None:
                store.record_scan(
                    result.route,
                    result.cheapest,
                    config.settings,
                    notified=bool(wanted_notify and push_succeeded),
                )
        store.save()
        logger.info(
            "已更新狀態與歷史價格檔案：%s / %s",
            store.state_path,
            store.history_path,
        )

    logger.info(
        "本次監測結束：達標推播 %d 條、錯誤 %d 筆。",
        len(pending_alerts) if push_succeeded else 0,
        errors,
    )
    return errors


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="LINE 便宜機票即時監測與彈性月份掃描系統"
    )
    parser.add_argument(
        "--config",
        default="config/routes.json",
        help="航線設定檔路徑（預設：config/routes.json）",
    )
    parser.add_argument(
        "--state",
        default="data/state.json",
        help="防洗版狀態檔路徑（預設：data/state.json）",
    )
    parser.add_argument(
        "--history",
        default="data/history.json",
        help="歷史價格趨勢檔路徑（預設：data/history.json）",
    )
    parser.add_argument(
        "--docs-data-dir",
        default="docs/data",
        help="同步給 GitHub Pages 靜態讀取的資料夾（預設：docs/data）",
    )
    parser.add_argument(
        "--route",
        default="",
        help="僅掃描指定 id 的單一航線",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="試跑模式：不發送 LINE 推播，也不寫入狀態與歷史檔",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="使用模擬票價資料（不連網查票）",
    )
    parser.add_argument(
        "--test-line",
        action="store_true",
        help="發送一則 LINE Flex 連線測試卡片驗證 Token 與 Target ID",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.test_line:
        secrets = load_secrets(require_line=True)
        notifier = LineNotifier(
            secrets.line_channel_access_token, secrets.line_target_ids
        )
        notifier.send_test_card()
        logger.info("LINE Flex 測試卡片發送成功！")
        return 0

    config_path = Path(args.config)
    config = load_config(config_path)
    secrets = load_secrets(require_line=not args.dry_run)

    router = ProviderRouter.from_secrets(
        secrets, config.settings, force_mock=args.mock
    )
    notifier = (
        None
        if args.dry_run
        else LineNotifier(secrets.line_channel_access_token, secrets.line_target_ids)
    )
    store = HistoryAndStateStore(args.state, args.history)

    errors = run_radar(
        config,
        router=router,
        store=store,
        notifier=notifier,
        dry_run=args.dry_run,
        only_route_id=args.route.strip(),
    )

    if not args.dry_run and not args.mock:
        sync_docs_snapshot(config_path, Path(args.history), Path(args.docs_data_dir))

    return 1 if errors > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
