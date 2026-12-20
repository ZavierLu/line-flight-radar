# ✈️ LINE 便宜機票即時監測雷達（Line Flight Radar）

一套 **100% 免費架構**、**24 小時免開電腦雲端運作** 的機票監測系統，整合：
- **彈性月份整月掃描** ＋ **固定日期監測**
- **多資料來源自動備援**：預設免 API Key（`fast-flights` 直查 Google Flights），可無縫切換或備援 `Amadeus` 官方 API 與 `SerpApi`
- **航空公司與廉航（LCC）一鍵篩選**
- **LINE Flex Message 合併輪播卡片推播**（多筆特價一次合併只扣 **1 則**，輕鬆守住 LINE 每月 200 則免費推播額度！）
- **GitHub Pages 網頁管理後台**（含 Chart.js 歷史價格走勢圖表、新增修改航線、一鍵觸發掃描）
- **Cloudflare Workers LINE 聊天指令機器人**（在 LINE 直接用 `/add`、`/list`、`/price`、`/scan` 管理航線，使用 Reply API 完全不扣推播額度）

---

## 🏗️ 系統架構一覽

```mermaid
flowchart LR
    U["手機 LINE / 網頁瀏覽器"] -->|"聊天指令 /add /list /scan"| CF["Cloudflare Worker (免費 Webhook)"]
    U -->|"管理航線 & 查看走勢圖"| GP["GitHub Pages 網頁後台 (docs/)"]
    CF -->|"GitHub API 更新設定 / 觸發掃描"| GH["GitHub Repo (config/routes.json & data/history.json)"]
    GP -->|"GitHub API 讀寫設定 / 觸發掃描"| GH
    GH -->|"每 6 小時排程或手動觸發"| GA["GitHub Actions (Python 掃描引擎)"]
    GA -->|"主來源 fast-flights → 備援 Amadeus / SerpApi"| API["機票即時票價來源"]
    GA -->|"合併成 1 則 Flex 輪播卡片"| LINE["LINE Messaging API 推播通知"]
    LINE --> U
```

---

## 🚀 完整部署步驟（照著做約 10 分鐘完成）

### 步驟一：建立 LINE Messaging API 頻道

1. 前往 [LINE Developers Console](https://developers.line.biz/console/) 登入並建立一個 **Provider**。
2. 點選 **Create a Messaging API channel** 建立官方帳號（LINE Notify 已停用，此為官方正式推播管道）。
3. 進入剛建好的 Channel：
   - **Basic settings（基本設定）** → 複製 **Channel secret**（給 Cloudflare Worker 驗證簽章用）。
   - **Messaging API** 分頁 → 往下找到 **Channel access token (long-lived)** 點選 **Issue** 並複製（給 GitHub Actions 與 Cloudflare Worker 用）。
   - 掃描頁面上的 QR Code 把機器人加為好友。
   - **LINE Official Account Manager** → 回應設定：關閉「自動回應訊息」、開啟「Webhook」。

> 💡 **怎麼快速取得自己的 `LINE_TARGET_ID`？**
> 完成「步驟四（Cloudflare Worker）」後，直接對機器人（或把機器人拉進群組後）傳送 **`/id`**，機器人會立刻把正確的 `U...` 或 `C...` ID 回傳給你！

---

### 步驟二：推送專案到 GitHub 並設定 Secrets（開啟 24 小時雲端排程）

1. 在 GitHub 建立新 Repository（建議名稱 `line-flight-radar`）。
2. 將本專案資料夾內容推送到 GitHub `main` 分支。
3. 進入 GitHub 專案 → **Settings（設定）** → **Secrets and variables** → **Actions** → 新增以下 Secrets：

| Secret 名稱 | 是否必填 | 說明 |
| :--- | :---: | :--- |
| `LINE_CHANNEL_ACCESS_TOKEN` | **必填** | 步驟一取得的 LINE Channel Access Token |
| `LINE_TARGET_ID` | **必填** | 接收推播的 User ID（`U...`）或群組 ID（`C...`），多人可用逗號分隔 |
| `AMADEUS_CLIENT_ID` | 選填（備援） | 至 [Amadeus for Developers](https://developers.amadeus.com/) 免費申請 |
| `AMADEUS_CLIENT_SECRET` | 選填（備援） | Amadeus Client Secret |
| `AMADEUS_ENV` | 選填 | `test`（預設免費測試環境）或 `production` |
| `SERPAPI_API_KEY` | 選填（備援） | 至 [SerpApi](https://serpapi.com/) 免費申請（每月 250 次免費額度） |

4. 確認排程權限：進入 **Settings** → **Actions** → **General** → **Workflow permissions** 選擇 **Read and write permissions**。
5. 驗證 LINE 推播：進入 **Actions** 分頁 → 選擇 **便宜機票定時監測與 LINE 推播** → 點選 **Run workflow** → 勾選「僅發送 LINE Flex 測試卡片」執行，手機立即收到測試卡片即完成！

---

### 步驟三：啟用 GitHub Pages 網頁管理後台（含走勢圖表）

1. 進入 GitHub 專案 → **Settings** → **Pages**：
   - **Source** 選擇 **Deploy from a branch**
   - **Branch** 選擇 **`main`**、資料夾選擇 **`/docs`**，按 **Save**。
2. 等待約 1 分鐘，打開 `https://<你的帳號>.github.io/line-flight-radar/` 即可看到管理後台！（若為 Private 私有專案，也可直接於本機雙擊開啟 `docs/index.html` 使用！）
3. 若想直接在網頁上**儲存航線**與**一鍵觸發掃描**：
   - 至 GitHub 右上角頭像 → **Settings** → **Developer settings** → **Personal access tokens** → **Fine-grained tokens** → 建立一把僅限此 Repo、權限為 **Contents (Read and write)** 與 **Actions (Read and write)** 的 Token。
   - 在網頁後台點右上角 **⚙️ GitHub 連線** 貼上 Token 即可（Token 僅存於你的瀏覽器 `localStorage`，不會上傳任何地方）。

---

### 步驟四：部署免費 Cloudflare Worker（開啟 LINE 聊天指令）

> Cloudflare Workers 免費方案免綁信用卡，每日提供 100,000 次請求，24 小時在線無冷啟動！

1. 登入 [Cloudflare Dashboard](https://dash.cloudflare.com/) → 左側點選 **Workers & Pages** → **Create** → **Create Worker**。
2. 建立完成後點 **Edit code**，把專案中 `cloudflare-worker/worker.js` 的全部內容完整貼上並點 **Deploy**。
3. 進入該 Worker 的 **Settings（設定）** → **Variables and Secrets** 新增：
   - **Secrets（加密）**：`LINE_CHANNEL_SECRET`、`LINE_CHANNEL_ACCESS_TOKEN`、`GITHUB_TOKEN`（同步驟三那把 Fine-grained PAT）
   - **Text（文字）**：`GITHUB_OWNER`、`GITHUB_REPO`、`GITHUB_BRANCH`（填 `main`）、`ALLOWED_LINE_USER_IDS`（選填，建議先留空用 `/id` 查出自己 ID 後再填入鎖定權限）
4. 複製 Worker 網址（例如 `https://line-flight-radar-bot.你的名稱.workers.dev`），貼回 LINE Developers Console → **Messaging API** → **Webhook URL**，點 **Verify** 並開啟 **Use webhook**！

#### 💬 支援的 LINE 聊天指令一覽（完全不扣每月 200 則推播額度）

| 指令 | 說明與範例 |
| :--- | :--- |
| `/help` 或 `說明` | 查看完整指令表 |
| `/id` 或 `我的ID` | 取得目前個人或群組 ID（供填 `LINE_TARGET_ID`） |
| `/list` 或 `清單` | 列出所有監測航線、目標價與歷史最低價 |
| `/add 出發 抵達 YYYY-MM 天數 目標價 [不含廉航]` | 新增彈性整月掃描（例：`/add TPE NRT 2027-04 5 11000 不含廉航`） |
| `/add 出發 抵達 出發日 回程日 目標價 [不含廉航]` | 新增固定日期來回（例：`/add TPE KIX 2027-05-14 2027-05-19 12000`） |
| `/price 編號 價格` | 修改目標價（例：`/price 1 9800`） |
| `/toggle 編號` | 快速啟用或停用該航線 |
| `/del 編號` | 刪除該航線 |
| `/scan` 或 `立即掃描` | 立即觸發 GitHub Actions 雲端掃描 |

---

## 💻 本機測試指令

```powershell
# 安裝套件
pip install -r requirements.txt

# 1. 零金鑰模擬完整掃描與 LINE 推播預覽（不連網）
python -m src.main --mock --dry-run

# 2. 用真實免 API Key（fast-flights）試跑查價（不推播）
python -m src.main --dry-run

# 3. 執行完整單元測試
python -m unittest discover -s tests -v

# 4. 測試發送 LINE Flex 卡片（需先建立 .env）
python -m src.main --test-line
```

---

## 💡 LINE 免費額度與掃描小提醒

- **LINE Messaging API 免費方案每月有 200 則主動推播（Push）額度**：本系統預設將單次掃描所有達標航線合併成 **1 則 Flex 輪播卡片**，搭配 `cooldown_hours: 24`（24 小時冷卻）與 `min_price_drop: 300`（再降 300 元才突破冷卻），正常個人使用一個月約只消耗 10～30 則！
- **彈性月份掃描步長（`scan_step_days`）**：預設為 `2`（每 2 天抽樣一次，整月約查 15 組日期），兼顧速度與避免免費抓取遭 Google 暫時限流；若要整月天天掃可於網頁後台或 `config/routes.json` 改為 `1`。
- **廉價航空提醒**：Google Flights 顯示的廉航票價多為未含託運行李基本票，系統會於推播卡片自動加上 `[廉航]` 標註與提醒；若只搭傳統航空，直接勾選「一鍵排除常見廉價航空（`exclude_lcc: true`）」即可！
