"""本機網頁管理後台伺服器（免 GitHub Token，直接在瀏覽器管理航線、設定 LINE 與即時掃描）。"""

from __future__ import annotations

from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import threading
import time
import webbrowser

from src.config_loader import load_config, load_secrets
from src.history_store import HistoryAndStateStore
from src.line_notifier import LineNotifier
from src.main import run_radar, sync_docs_snapshot
from src.providers.router import ProviderRouter

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOCS_DIR = PROJECT_ROOT / "docs"
CONFIG_PATH = PROJECT_ROOT / "config" / "routes.json"
STATE_PATH = PROJECT_ROOT / "data" / "state.json"
HISTORY_PATH = PROJECT_ROOT / "data" / "history.json"
ENV_PATH = PROJECT_ROOT / ".env"

logger = logging.getLogger("flight-radar-local")
_scan_lock = threading.Lock()


def _read_json(path: Path, default: dict) -> dict:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def _save_env_values(updates: dict[str, str]) -> None:
    existing_lines: list[str] = []
    if ENV_PATH.exists():
        existing_lines = ENV_PATH.read_text(encoding="utf-8").splitlines()

    remaining = dict(updates)
    new_lines: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                new_lines.append(f"{key}={remaining.pop(key)}")
                continue
        new_lines.append(line)

    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")

    ENV_PATH.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    for key, val in updates.items():
        os.environ[key] = val


class LocalRadarHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DOCS_DIR), **kwargs)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        # 僅記錄非靜態資源的 API 請求，保持終端機清爽
        if args and str(args[0]).startswith(("GET /api/", "POST /api/", "PUT /api/")):
            logger.info("HTTP %s", format % args)

    def _send_json(self, payload: dict, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_body_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/data":
            cfg = _read_json(CONFIG_PATH, {"settings": {}, "routes": []})
            hist = _read_json(HISTORY_PATH, {"routes": {}, "updated_at": None})
            secrets = load_secrets(require_line=False)
            self._send_json(
                {
                    "mode": "local",
                    "config": cfg,
                    "history": hist,
                    "line_configured": bool(
                        secrets.line_channel_access_token and secrets.line_target_ids
                    ),
                    "scanning": _scan_lock.locked(),
                }
            )
            return
        super().do_GET()

    def do_PUT(self) -> None:  # noqa: N802
        if self.path == "/api/routes":
            try:
                body = self._read_body_json()
                _write_json(CONFIG_PATH, body)
                # 立即驗證格式是否合法
                load_config(CONFIG_PATH)
                sync_docs_snapshot(CONFIG_PATH, HISTORY_PATH, DOCS_DIR / "data")
                self._send_json({"ok": True, "message": "已儲存至本機 config/routes.json！"})
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return

        if self.path == "/api/env":
            try:
                body = self._read_body_json()
                updates: dict[str, str] = {}
                for key in (
                    "LINE_CHANNEL_ACCESS_TOKEN",
                    "LINE_TARGET_ID",
                    "AMADEUS_CLIENT_ID",
                    "AMADEUS_CLIENT_SECRET",
                    "SERPAPI_API_KEY",
                ):
                    if key in body and body[key] is not None:
                        val = str(body[key]).strip()
                        if val:
                            updates[key] = val
                if updates:
                    _save_env_values(updates)
                self._send_json({"ok": True, "message": "已安全儲存至本機 .env 檔案！"})
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return

        self._send_json({"ok": False, "error": "未知端點"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        if self.path == "/api/test-line":
            try:
                secrets = load_secrets(require_line=True)
                notifier = LineNotifier(
                    secrets.line_channel_access_token, secrets.line_target_ids
                )
                notifier.send_test_card()
                self._send_json({"ok": True, "message": "✅ LINE Flex 測試卡片已發送到你的手機！"})
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return

        if self.path == "/api/scan":
            if not _scan_lock.acquire(blocking=False):
                self._send_json(
                    {"ok": False, "error": "目前已有掃描正在執行中，請稍候片刻再試。"},
                    HTTPStatus.CONFLICT,
                )
                return
            try:
                body = self._read_body_json()
                use_mock = bool(body.get("mock", False))
                dry_run = bool(body.get("dry_run", False))

                cfg = load_config(CONFIG_PATH)
                secrets = load_secrets(require_line=False)
                has_line = bool(
                    secrets.line_channel_access_token and secrets.line_target_ids
                )
                effective_dry_run = dry_run or (not has_line)

                router = ProviderRouter.from_secrets(
                    secrets, cfg.settings, force_mock=use_mock
                )
                notifier = (
                    LineNotifier(
                        secrets.line_channel_access_token, secrets.line_target_ids
                    )
                    if (has_line and not dry_run)
                    else None
                )
                store = HistoryAndStateStore(STATE_PATH, HISTORY_PATH)

                errors = run_radar(
                    cfg,
                    router=router,
                    store=store,
                    notifier=notifier,
                    dry_run=dry_run or use_mock,
                    skip_push=not has_line,
                )

                sync_docs_snapshot(CONFIG_PATH, HISTORY_PATH, DOCS_DIR / "data")
                hist = _read_json(HISTORY_PATH, {"routes": {}, "updated_at": None})
                note = (
                    "（目前尚未填 LINE 金鑰，已更新最新票價與圖表但未推播）"
                    if (not has_line and not use_mock)
                    else ""
                )
                self._send_json(
                    {
                        "ok": True,
                        "errors": errors,
                        "history": hist,
                        "message": f"✅ 掃描完成！{note}",
                    }
                )
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            finally:
                _scan_lock.release()
            return

        self._send_json({"ok": False, "error": "未知端點"}, HTTPStatus.NOT_FOUND)


def run_server(host: str = "127.0.0.1", port: int = 8787, *, open_browser: bool = True) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    server = ThreadingHTTPServer((host, port), LocalRadarHandler)
    url = f"http://{host}:{port}"
    print("=" * 56)
    print("  ✈️  便宜機票即時監測雷達｜本機網頁管理後台已啟動")
    print(f"  🌐  請在瀏覽器開啟：{url}")
    print("  🛑  按下 Ctrl + C 或關閉此視窗即可停止服務")
    print("=" * 56)

    if open_browser:
        def _open() -> None:
            time.sleep(0.8)
            webbrowser.open(url)

        threading.Thread(target=_open, daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止本機網頁後台。")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
