"""Windows 雙擊啟動用的繁體中文互動式機票監測選單。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import time

from src.config_loader import load_config, load_secrets
from src.history_store import HistoryAndStateStore
from src.line_notifier import LineNotifier
from src.local_server import (
    CONFIG_PATH,
    DOCS_DIR,
    HISTORY_PATH,
    STATE_PATH,
    _save_env_values,
    run_server,
)
from src.main import run_radar, sync_docs_snapshot
from src.providers.router import ProviderRouter


def _run_once(*, dry_run: bool, mock: bool) -> None:
    cfg = load_config(CONFIG_PATH)
    secrets = load_secrets(require_line=not dry_run)
    router = ProviderRouter.from_secrets(secrets, cfg.settings, force_mock=mock)
    notifier = (
        None
        if dry_run
        else LineNotifier(secrets.line_channel_access_token, secrets.line_target_ids)
    )
    store = HistoryAndStateStore(STATE_PATH, HISTORY_PATH)
    run_radar(cfg, router=router, store=store, notifier=notifier, dry_run=dry_run)
    if not dry_run and not mock:
        sync_docs_snapshot(CONFIG_PATH, HISTORY_PATH, DOCS_DIR / "data")


def _configure_line_env() -> None:
    print("\n--- 設定 LINE Messaging API 金鑰（將儲存在本機 .env）---")
    token = input("請貼上 LINE_CHANNEL_ACCESS_TOKEN（留空取消）：").strip()
    if not token:
        print("已取消設定。")
        return
    target = input("請貼上 LINE_TARGET_ID（個人 U 開頭或群組 C 開頭）：").strip()
    if not target:
        print("已取消設定。")
        return
    _save_env_values(
        {
            "LINE_CHANNEL_ACCESS_TOKEN": token,
            "LINE_TARGET_ID": target,
        }
    )
    print("✅ 已儲存至本機 .env 檔案！建議接著選 [4] 發送測試卡片確認連線。")


def _run_daemon_loop() -> None:
    raw = input("\n請輸入自動監測間隔小時數（預設 4 小時，直接按 Enter 套用）：").strip()
    hours = float(raw) if raw else 4.0
    if hours < 0.25:
        hours = 0.25
    secrets = load_secrets(require_line=False)
    has_line = bool(secrets.line_channel_access_token and secrets.line_target_ids)
    if not has_line:
        print("⚠️ 尚未設定 LINE 金鑰，常駐模式將只掃描並更新價格走勢，不會推播到 LINE。")
    print(f"\n🚀 已啟動本機定時常駐監測（每 {hours:g} 小時執行一次），按 Ctrl + C 可停止。\n")
    try:
        while True:
            print(f"\n[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] 開始新一輪機票掃描...")
            cfg = load_config(CONFIG_PATH)
            secrets = load_secrets(require_line=False)
            has_line = bool(
                secrets.line_channel_access_token and secrets.line_target_ids
            )
            router = ProviderRouter.from_secrets(secrets, cfg.settings)
            notifier = (
                LineNotifier(
                    secrets.line_channel_access_token, secrets.line_target_ids
                )
                if has_line
                else None
            )
            store = HistoryAndStateStore(STATE_PATH, HISTORY_PATH)
            run_radar(
                cfg,
                router=router,
                store=store,
                notifier=notifier,
                dry_run=False,
                skip_push=not has_line,
            )
            sync_docs_snapshot(CONFIG_PATH, HISTORY_PATH, DOCS_DIR / "data")
            print(f"💤 本輪完成，等待 {hours:g} 小時後進行下一輪掃描...")
            time.sleep(hours * 3600)
    except KeyboardInterrupt:
        print("\n已停止本機常駐監測。")


def main() -> None:
    while True:
        print("\n" + "=" * 54)
        print("  ✈️  便宜機票即時監測雷達｜Windows 快速啟動選單")
        print("=" * 54)
        print("  [1] 開啟網頁管理後台（瀏覽器管理航線、看走勢圖、一鍵掃描）")
        print("  [2] 立即掃描真實即時票價（預覽模式，不需 LINE 金鑰）")
        print("  [3] 立即掃描並推播到 LINE（寫入歷史價格走勢）")
        print("  [4] 發送 LINE Flex 測試卡片到手機")
        print("  [5] 設定本機 LINE 金鑰（寫入 .env）")
        print("  [6] 啟動本機定時常駐監測（背景循環掃描）")
        print("  [7] 模擬資料快速試跑（不連網）")
        print("  [0] 離開")
        print("=" * 54)
        choice = input("請輸入選項編號並按 Enter：").strip()

        try:
            if choice == "1":
                run_server(open_browser=True)
            elif choice == "2":
                _run_once(dry_run=True, mock=False)
            elif choice == "3":
                _run_once(dry_run=False, mock=False)
            elif choice == "4":
                secrets = load_secrets(require_line=True)
                LineNotifier(
                    secrets.line_channel_access_token, secrets.line_target_ids
                ).send_test_card()
                print("✅ LINE Flex 測試卡片已成功發送到你的手機！")
            elif choice == "5":
                _configure_line_env()
            elif choice == "6":
                _run_daemon_loop()
            elif choice == "7":
                _run_once(dry_run=True, mock=True)
            elif choice == "0":
                print("再見！祝你搶到超便宜機票 ✈️")
                break
            else:
                print("無效選項，請輸入 0～7。")
        except Exception as exc:  # noqa: BLE001
            print(f"\n⚠️ 執行發生錯誤：{exc}")

        input("\n按 Enter 鍵返回主選單...")


if __name__ == "__main__":
    main()
