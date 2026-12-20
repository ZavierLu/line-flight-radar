"""免安裝 Git！純 Python 一鍵部署至 GitHub（建倉、上傳檔案、加密寫入 Secrets、開啟 Pages 與觸發測試）。"""

from __future__ import annotations

import base64
from pathlib import Path
import sys
import time
from typing import Any

from nacl import encoding, public
import requests

from src.config_loader import load_secrets

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# 絕對不可上傳到公開 Repo 的檔案或資料夾名稱
EXCLUDED_NAMES: set[str] = {
    ".env",
    ".venv",
    "venv",
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".vscode",
    ".idea",
    "Thumbs.db",
    ".DS_Store",
}

EXCLUDED_SUFFIXES: set[str] = {
    ".pyc",
    ".pyo",
    ".bat",  # Windows 本機雙擊檔保留於本機即可（也可選上傳，這裡排除保持雲端清爽）
}


CODE_ONLY_EXCLUDED_PREFIXES: tuple[str, ...] = (
    "config/",
    "data/",
    "docs/data/",
)


def collect_project_files(root: Path, *, code_only: bool = False) -> list[Path]:
    """收集所有要上傳至 GitHub 的乾淨專案檔案（嚴格排除 .env 與 .venv）。"""
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if path.is_dir():
            continue
        rel = path.relative_to(root)
        if any(part in EXCLUDED_NAMES for part in rel.parts):
            continue
        if path.suffix.lower() in EXCLUDED_SUFFIXES:
            continue
        if code_only and rel.as_posix().startswith(CODE_ONLY_EXCLUDED_PREFIXES):
            continue
        files.append(rel)
    return files


def encrypt_github_secret(public_key_b64: str, secret_value: str) -> str:
    """使用 GitHub 官方規定的 libsodium SealedBox 加密 Secret。"""
    pub_key = public.PublicKey(public_key_b64.encode("utf-8"), encoding.Base64Encoder())
    sealed_box = public.SealedBox(pub_key)
    encrypted = sealed_box.encrypt(secret_value.encode("utf-8"))
    return base64.b64encode(encrypted).decode("utf-8")


class GitHubDeployer:
    def __init__(self, token: str) -> None:
        self.token = token.strip()
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "line-flight-radar-deployer",
            }
        )

    def _req(
        self, method: str, url: str, *, allow_status: set[int] | None = None, **kwargs: Any
    ) -> requests.Response:
        resp = self.session.request(method, url, timeout=30, **kwargs)
        allowed = allow_status or set()
        if not resp.ok and resp.status_code not in allowed:
            raise RuntimeError(f"GitHub API 錯誤（{resp.status_code}）：{resp.text[:300]}")
        return resp

    def get_username(self) -> str:
        resp = self._req("GET", "https://api.github.com/user")
        return str(resp.json()["login"])

    def ensure_repo(self, owner: str, repo_name: str, *, private: bool = False) -> dict[str, Any]:
        check = self._req(
            "GET",
            f"https://api.github.com/repos/{owner}/{repo_name}",
            allow_status={404},
        )
        if check.status_code == 200:
            print(f"ℹ️  偵測到專案 {owner}/{repo_name} 已存在，將直接同步更新檔案。")
            return check.json()

        print(f"📦 正在建立{'私人' if private else '公開'}專案 {owner}/{repo_name} ...")
        resp = self._req(
            "POST",
            "https://api.github.com/user/repos",
            json={
                "name": repo_name,
                "description": "✈️ LINE 便宜機票即時監測雷達（彈性月掃描・免API Key・GitHub Actions・網頁後台）",
                "private": private,
                "auto_init": True,
            },
        )
        # 等待 GitHub 完成初始 main 分支建立
        time.sleep(2.5)
        return resp.json()

    def upload_files_single_commit(
        self, owner: str, repo: str, branch: str, files: list[Path]
    ) -> None:
        """透過 Git Data API 將所有檔案打包成單一乾淨 Commit 推送至 GitHub！"""
        ref_resp = self._req(
            "GET",
            f"https://api.github.com/repos/{owner}/{repo}/git/ref/heads/{branch}",
        )
        parent_sha = ref_resp.json()["object"]["sha"]
        commit_resp = self._req(
            "GET",
            f"https://api.github.com/repos/{owner}/{repo}/git/commits/{parent_sha}",
        )
        base_tree_sha = commit_resp.json()["tree"]["sha"]

        tree_items: list[dict[str, Any]] = []
        total = len(files)
        for idx, rel in enumerate(files, start=1):
            full_path = PROJECT_ROOT / rel
            raw_bytes = full_path.read_bytes()
            blob_resp = self._req(
                "POST",
                f"https://api.github.com/repos/{owner}/{repo}/git/blobs",
                json={
                    "content": base64.b64encode(raw_bytes).decode("ascii"),
                    "encoding": "base64",
                },
            )
            blob_sha = blob_resp.json()["sha"]
            tree_items.append(
                {
                    "path": rel.as_posix(),
                    "mode": "100644",
                    "type": "blob",
                    "sha": blob_sha,
                }
            )
            print(f"   [{idx:02d}/{total:02d}] 上傳 {rel.as_posix()}")

        new_tree = self._req(
            "POST",
            f"https://api.github.com/repos/{owner}/{repo}/git/trees",
            json={"base_tree": base_tree_sha, "tree": tree_items},
        ).json()

        new_commit = self._req(
            "POST",
            f"https://api.github.com/repos/{owner}/{repo}/git/commits",
            json={
                "message": "feat: 部署 LINE 便宜機票即時監測雷達",
                "tree": new_tree["sha"],
                "parents": [parent_sha],
            },
        ).json()

        self._req(
            "PATCH",
            f"https://api.github.com/repos/{owner}/{repo}/git/refs/heads/{branch}",
            json={"sha": new_commit["sha"], "force": False},
        )
        print(f"✅ 已將全部 {total} 個專案檔案成功推送至 {owner}/{repo} ({branch})！")

    def set_actions_secret(
        self, owner: str, repo: str, secret_name: str, secret_value: str
    ) -> None:
        key_resp = self._req(
            "GET",
            f"https://api.github.com/repos/{owner}/{repo}/actions/secrets/public-key",
        ).json()
        encrypted_val = encrypt_github_secret(key_resp["key"], secret_value)
        self._req(
            "PUT",
            f"https://api.github.com/repos/{owner}/{repo}/actions/secrets/{secret_name}",
            json={
                "encrypted_value": encrypted_val,
                "key_id": key_resp["key_id"],
            },
        )
        print(f"🔐 已加密寫入 GitHub Secret：{secret_name}")

    def enable_github_pages(self, owner: str, repo: str, branch: str = "main") -> str:
        resp = self._req(
            "POST",
            f"https://api.github.com/repos/{owner}/{repo}/pages",
            allow_status={409, 422},
            json={"source": {"branch": branch, "path": "/docs"}},
        )
        if resp.status_code in (200, 201):
            print("🌐 已自動開啟 GitHub Pages（來源：main /docs）！")
        else:
            print("ℹ️  GitHub Pages 已啟用或稍後生效。")
        return f"https://{owner}.github.io/{repo}/"

    def trigger_test_workflow(
        self, owner: str, repo: str, branch: str = "main", *, real_scan: bool = False
    ) -> None:
        # 稍等 GitHub 索引剛推送的 workflow 檔案
        time.sleep(3)
        inputs = {} if real_scan else {"test_line": True}
        resp = self._req(
            "POST",
            f"https://api.github.com/repos/{owner}/{repo}/actions/workflows/flight-monitor.yml/dispatches",
            allow_status={404, 422},
            json={"ref": branch, "inputs": inputs},
        )
        if resp.status_code == 204:
            if real_scan:
                print("🚀 已自動觸發一次正式雲端掃描！約 1 分鐘後最新票價就會更新至 LINE /list 與網頁後台！")
            else:
                print("🚀 已觸發 GitHub Actions 發送 LINE 雲端測試卡片！約 30~60 秒手機就會收到！")
        else:
            print(
                f"ℹ️  GitHub 正在索引工作流程，請等 10 秒後前往 "
                f"https://github.com/{owner}/{repo}/actions 手動點一次 Run workflow 測試。"
            )


def main() -> int:
    code_only = "--code-only" in sys.argv[1:]
    print("=" * 62)
    if code_only:
        print("  🔄  LINE 便宜機票即時監測雷達｜更新雲端程式碼（保留既有航線）")
    else:
        print("  🚀  LINE 便宜機票即時監測雷達｜免 Git 一鍵部署到 GitHub")
    print("=" * 62)
    print("\n【步驟 1】請先開啟以下網址產生一把一次性部署用的 GitHub Token：")
    print("  https://github.com/settings/tokens/new?scopes=repo,workflow&description=line-flight-radar")
    print("  （頁面已自動幫您勾好 repo 與 workflow，拉到最下面點 Generate token 並複製！）\n")
    print("🔐 即將彈出加密密碼輸入視窗（支援 Ctrl+V 貼上，畫面會自動隱藏成 ●●●●●●）...")

    import tkinter as tk
    from tkinter import simpledialog

    token = ""
    while True:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        raw = simpledialog.askstring(
            "安全輸入 GitHub Token",
            "請按 Ctrl+V 貼上剛剛複製的 GitHub Token（ghp_ 開頭）：\n（輸入內容會全程隱藏保護）",
            show="●",
            parent=root,
        )
        root.destroy()

        if raw is None:
            print("❌ 已取消部署。")
            return 1
        cleaned = raw.strip().strip('"').strip("'")
        if not cleaned.startswith(("ghp_", "github_pat_", "gho_")):
            print("⚠️  格式看起來不對（開頭不是 ghp_ 或 github_pat_），請重新複製完整 Token 再貼一次！")
            continue
        token = cleaned
        print(f"✅ 已安全讀取隱藏 Token（{token[:4]}****，共 {len(token)} 碼）")
        break

    repo_name = input("請輸入 GitHub 專案名稱（直接按 Enter 使用預設 line-flight-radar）：").strip()
    if not repo_name:
        repo_name = "line-flight-radar"

    try:
        deployer = GitHubDeployer(token)
        owner = deployer.get_username()
        print(f"\n✅ GitHub 登入驗證成功！帳號：{owner}")

        repo_info = deployer.ensure_repo(owner, repo_name, private=False)
        branch = str(repo_info.get("default_branch") or "main")

        files = collect_project_files(PROJECT_ROOT, code_only=code_only)
        mode_note = "（保留雲端航線與歷史紀錄）" if code_only else "（已排除 .env 與 .venv）"
        print(f"\n📤 準備上傳 {len(files)} 個程式檔案{mode_note}...")
        deployer.upload_files_single_commit(owner, repo_name, branch, files)

        secrets = load_secrets(require_line=False)
        if not code_only:
            print("\n🔑 正在同步本機 .env 的金鑰至 GitHub Actions Secrets...")
            if secrets.line_channel_access_token:
                deployer.set_actions_secret(
                    owner, repo_name, "LINE_CHANNEL_ACCESS_TOKEN", secrets.line_channel_access_token
                )
            if secrets.line_target_ids:
                deployer.set_actions_secret(
                    owner, repo_name, "LINE_TARGET_ID", ",".join(secrets.line_target_ids)
                )
            if secrets.amadeus_client_id:
                deployer.set_actions_secret(
                    owner, repo_name, "AMADEUS_CLIENT_ID", secrets.amadeus_client_id
                )
            if secrets.amadeus_client_secret:
                deployer.set_actions_secret(
                    owner, repo_name, "AMADEUS_CLIENT_SECRET", secrets.amadeus_client_secret
                )
            if secrets.serpapi_api_key:
                deployer.set_actions_secret(
                    owner, repo_name, "SERPAPI_API_KEY", secrets.serpapi_api_key
                )

        pages_url = (
            f"https://{owner}.github.io/{repo_name}/"
            if code_only
            else deployer.enable_github_pages(owner, repo_name, branch)
        )
        if code_only or (secrets.line_channel_access_token and secrets.line_target_ids):
            deployer.trigger_test_workflow(owner, repo_name, branch, real_scan=code_only)

        print("\n" + "=" * 62)
        print("  🎉  部署全部完成！您的 24 小時機票監測系統已上線！")
        print("=" * 62)
        print(f"  📁 GitHub 專案網址：  https://github.com/{owner}/{repo_name}")
        print(f"  ⚙️  Actions 排程頁面： https://github.com/{owner}/{repo_name}/actions")
        print(f"  🌐 手機網頁管理後台：  {pages_url}")
        print("     （GitHub Pages 首次發佈約需等待 1～2 分鐘即可開啟）")
        print("=" * 62)
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"\n❌ 部署發生錯誤：{exc}")
        return 1


if __name__ == "__main__":
    code = main()
    input("\n按 Enter 鍵關閉視窗...")
    sys.exit(code)
