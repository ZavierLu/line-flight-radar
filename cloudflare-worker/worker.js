/**
 * 便宜機票監測雷達｜Cloudflare Workers LINE Webhook 指令機器人
 *
 * 特色：
 * 1. 零外部相依，可直接貼到 Cloudflare Dashboard 建立 Worker（免費版每日 10 萬次請求）
 * 2. 使用 LINE Reply API 回覆指令，完全不消耗每月 200 則免費主動推播（Push）額度
 * 3. 直接透過 GitHub REST API 讀寫 config/routes.json 與觸發 GitHub Actions 掃描
 *
 * 需在 Cloudflare Worker Settings -> Variables and Secrets 設定以下變數：
 * - LINE_CHANNEL_SECRET      (Secret) LINE Messaging API Channel Secret
 * - LINE_CHANNEL_ACCESS_TOKEN (Secret) LINE Messaging API Channel Access Token
 * - GITHUB_TOKEN             (Secret) 具 Repo Contents(RW) & Actions(RW) 權限的 GitHub PAT
 * - GITHUB_OWNER             (Text)   GitHub 帳號名稱
 * - GITHUB_REPO              (Text)   GitHub 專案名稱（例如 line-flight-radar）
 * - GITHUB_BRANCH            (Text)   分支名稱（預設 main）
 * - ALLOWED_LINE_USER_IDS    (Text)   選填，允許操作指令的 LINE User ID（逗號分隔，留空不限制）
 */

const HELP_TEXT = [
  "✈️ 便宜機票監測雷達｜LINE 指令說明",
  "",
  "📋 查看所有監測航線與歷史低價：",
  "  /list 或 清單",
  "",
  "➕ 新增【彈性整月掃描】航線：",
  "  /add 出發 抵達 YYYY-MM 天數 目標價 [不含廉航]",
  "  範例：/add TPE NRT 2027-04 5 11000",
  "  範例：/add TPE KIX 2027-05 5 12500 不含廉航",
  "",
  "➕ 新增【固定日期來回】航線：",
  "  /add 出發 抵達 出發日 回程日 目標價 [不含廉航]",
  "  範例：/add TPE NRT 2027-04-02 2027-04-07 11000",
  "",
  "💰 修改目標價：/price 編號 價格（例：/price 1 9800）",
  "⏯ 啟用或停用：/toggle 編號（例：/toggle 1）",
  "🗑 刪除航線：/del 編號（例：/del 1）",
  "🚀 立即執行掃描：/scan 或 立即掃描",
  "🆔 查詢推播用 ID：/id",
].join("\n");

function utf8ToBase64(str) {
  const bytes = new TextEncoder().encode(str);
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin);
}

function base64ToUtf8(b64) {
  const bin = atob(b64.replace(/\n/g, ""));
  const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

async function verifyLineSignature(rawBody, signature, channelSecret) {
  if (!signature || !channelSecret) return false;
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(channelSecret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const mac = await crypto.subtle.sign(
    "HMAC",
    key,
    new TextEncoder().encode(rawBody)
  );
  const expected = btoa(String.fromCharCode(...new Uint8Array(mac)));
  return expected === signature;
}

async function replyLine(replyToken, text, accessToken) {
  await fetch("https://api.line.me/v2/bot/message/reply", {
    method: "POST",
    headers: {
      Authorization: `Bearer ${accessToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      replyToken,
      messages: [{ type: "text", text: text.slice(0, 4800) }],
    }),
  });
}

async function ghFetch(env, path, options = {}) {
  const url = `https://api.github.com/repos/${env.GITHUB_OWNER}/${env.GITHUB_REPO}${path}`;
  const resp = await fetch(url, {
    ...options,
    headers: {
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      Accept: "application/vnd.github+json",
      "User-Agent": "line-flight-radar-worker",
      "X-GitHub-Api-Version": "2022-11-28",
      ...(options.headers || {}),
    },
  });
  if (!resp.ok) {
    const body = await resp.text();
    throw new Error(`GitHub API ${resp.status}: ${body.slice(0, 140)}`);
  }
  return resp.status === 204 ? null : resp.json();
}

async function readRoutesConfig(env) {
  const branch = env.GITHUB_BRANCH || "main";
  const file = await ghFetch(
    env,
    `/contents/config/routes.json?ref=${encodeURIComponent(branch)}`
  );
  return {
    sha: file.sha,
    config: JSON.parse(base64ToUtf8(file.content)),
  };
}

async function readHistorySafe(env) {
  const branch = env.GITHUB_BRANCH || "main";
  try {
    const file = await ghFetch(
      env,
      `/contents/data/history.json?ref=${encodeURIComponent(branch)}`
    );
    return JSON.parse(base64ToUtf8(file.content));
  } catch {
    return { routes: {} };
  }
}

async function saveRoutesConfig(env, config, sha, commitMessage) {
  const branch = env.GITHUB_BRANCH || "main";
  const content = JSON.stringify(config, null, 2) + "\n";
  await ghFetch(env, "/contents/config/routes.json", {
    method: "PUT",
    body: JSON.stringify({
      message: commitMessage,
      content: utf8ToBase64(content),
      sha,
      branch,
    }),
  });
}

function findRouteIndex(routes, selector) {
  if (/^\d+$/.test(selector)) {
    const idx = Number(selector) - 1;
    if (idx >= 0 && idx < routes.length) return idx;
  }
  return routes.findIndex((r) => r.id.toLowerCase() === selector.toLowerCase());
}

function parseAddCommand(tokens) {
  // 彈性月份：/add TPE NRT 2027-04 5 11000 [不含廉航] [轉機]
  // 固定日期：/add TPE NRT 2027-04-02 2027-04-07 11000 [不含廉航] [轉機]
  if (tokens.length < 6) {
    throw new Error(
      "格式不足！\n彈性月份：/add TPE NRT 2027-04 5 11000\n固定日期：/add TPE NRT 2027-04-02 2027-04-07 11000"
    );
  }
  const dep = tokens[1].toUpperCase();
  const arr = tokens[2].toUpperCase();
  if (!/^[A-Z]{3}$/.test(dep) || !/^[A-Z]{3}$/.test(arr)) {
    throw new Error("出發與抵達機場請輸入 3 碼 IATA 代碼（例如 TPE、NRT、KIX）");
  }

  const extraFlags = tokens.slice(6).join(" ");
  const excludeLcc = /不含廉航|nolcc|exclude_lcc/i.test(extraFlags);
  const allowStops = /轉機|any/i.test(extraFlags);
  const stops = allowStops ? "any" : "nonstop";

  const arg3 = tokens[3];
  const arg4 = tokens[4];
  const targetPrice = Number(tokens[5]);
  if (!Number.isFinite(targetPrice) || targetPrice <= 0) {
    throw new Error("目標價格必須為大於 0 的數字（例如 11000）");
  }

  const stamp = Date.now().toString(36).slice(-4);
  if (/^\d{4}-\d{2}$/.test(arg3)) {
    const tripDays = Number(arg4);
    if (!Number.isFinite(tripDays) || tripDays < 1 || tripDays > 30) {
      throw new Error("遊玩天數請填入 1～30 之間的整數");
    }
    return {
      id: `${dep.toLowerCase()}-${arr.toLowerCase()}-${arg3.replace("-", "")}-${stamp}`,
      name: `${dep} → ${arr}（${arg3} 彈性 ${tripDays} 天）`,
      enabled: true,
      mode: "flexible_month",
      departure_id: dep,
      arrival_id: arr,
      month: arg3,
      trip_days: tripDays,
      scan_step_days: 2,
      outbound_date: "",
      return_date: "",
      trip_type: "round_trip",
      target_price: targetPrice,
      stops,
      adults: 1,
      travel_class: "economy",
      exclude_lcc: excludeLcc,
      include_airlines: [],
      exclude_airlines: [],
      provider: "auto",
    };
  }

  if (/^\d{4}-\d{2}-\d{2}$/.test(arg3) && /^\d{4}-\d{2}-\d{2}$/.test(arg4)) {
    return {
      id: `${dep.toLowerCase()}-${arr.toLowerCase()}-${arg3.slice(5).replace("-", "")}-${stamp}`,
      name: `${dep} → ${arr}（${arg3.slice(5)}～${arg4.slice(5)}）`,
      enabled: true,
      mode: "fixed",
      departure_id: dep,
      arrival_id: arr,
      month: "",
      trip_days: 5,
      scan_step_days: 2,
      outbound_date: arg3,
      return_date: arg4,
      trip_type: "round_trip",
      target_price: targetPrice,
      stops,
      adults: 1,
      travel_class: "economy",
      exclude_lcc: excludeLcc,
      include_airlines: [],
      exclude_airlines: [],
      provider: "auto",
    };
  }

  throw new Error(
    "日期格式無法辨識！請使用 YYYY-MM（彈性月份）或 YYYY-MM-DD（固定日期）。"
  );
}

async function handleTextCommand(text, source, env) {
  const trimmed = text.trim();
  const tokens = trimmed.split(/\s+/);
  const cmd = tokens[0].toLowerCase();

  if (cmd === "/id" || cmd === "我的id") {
    const targetId = source.groupId || source.roomId || source.userId || "未知";
    const kind = source.groupId
      ? "群組 Group ID"
      : source.roomId
      ? "聊天室 Room ID"
      : "個人 User ID";
    return `🆔 此對話的 ${kind}：\n${targetId}\n\n（可直接複製填入 GitHub Secrets 的 LINE_TARGET_ID）`;
  }

  if (cmd === "/help" || cmd === "help" || cmd === "說明" || cmd === "指令") {
    return HELP_TEXT;
  }

  // 若設定了白名單，檢查操作權限
  if (env.ALLOWED_LINE_USER_IDS) {
    const allowed = env.ALLOWED_LINE_USER_IDS.split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    if (allowed.length && !allowed.includes(source.userId)) {
      return "⛔ 你沒有操作此機票監測機器人的權限。";
    }
  }

  if (cmd === "/list" || cmd === "清單") {
    const [{ config }, history] = await Promise.all([
      readRoutesConfig(env),
      readHistorySafe(env),
    ]);
    const routes = config.routes || [];
    if (!routes.length) {
      return "目前沒有任何監測航線。輸入 /help 查看新增方式！";
    }
    const lines = [`📋 目前共 ${routes.length} 條航線：`];
    routes.forEach((r, idx) => {
      const status = r.enabled ? "🟢" : "⚪";
      const period =
        r.mode === "flexible_month"
          ? `${r.month} 玩${r.trip_days}天`
          : `${r.outbound_date}～${r.return_date || "單程"}`;
      const hist = (history.routes || {})[r.id];
      const histText = hist
        ? `｜最低 NT$${Number(hist.lowest_price).toLocaleString("zh-TW")}`
        : "";
      const lccText = r.exclude_lcc ? " [不含廉航]" : "";
      lines.push(
        `${idx + 1}. ${status} ${r.departure_id}→${r.arrival_id}｜${period}\n   目標 NT$${Number(r.target_price).toLocaleString("zh-TW")}${histText}${lccText}`
      );
    });
    return lines.join("\n");
  }

  if (cmd === "/add" || cmd === "新增") {
    const newRoute = parseAddCommand(tokens);
    const { sha, config } = await readRoutesConfig(env);
    config.routes = config.routes || [];
    config.routes.push(newRoute);
    await saveRoutesConfig(
      env,
      config,
      sha,
      `chore(line-bot): 新增航線 ${newRoute.id}`
    );
    return (
      `✅ 已新增監測航線（編號 #${config.routes.length}）：\n` +
      `${newRoute.name}\n` +
      `目標價：NT$${newRoute.target_price.toLocaleString("zh-TW")}` +
      (newRoute.exclude_lcc ? "\n篩選：排除廉價航空" : "") +
      "\n\n輸入 /scan 可立刻開始雲端掃描！"
    );
  }

  if (cmd === "/price" || cmd === "改價") {
    if (tokens.length < 3) {
      return "請輸入：/price <編號或ID> <新目標價>\n範例：/price 1 9800";
    }
    const newPrice = Number(tokens[2]);
    if (!Number.isFinite(newPrice) || newPrice <= 0) {
      return "目標價必須為大於 0 的數字。";
    }
    const { sha, config } = await readRoutesConfig(env);
    const idx = findRouteIndex(config.routes || [], tokens[1]);
    if (idx < 0) return `找不到編號或 ID 為「${tokens[1]}」的航線。`;
    const target = config.routes[idx];
    const oldPrice = target.target_price;
    target.target_price = newPrice;
    await saveRoutesConfig(
      env,
      config,
      sha,
      `chore(line-bot): 更新 ${target.id} 目標價為 ${newPrice}`
    );
    return `💰 已更新「${target.name}」目標價：\nNT$${oldPrice.toLocaleString("zh-TW")} → NT$${newPrice.toLocaleString("zh-TW")}`;
  }

  if (cmd === "/toggle" || cmd === "切換") {
    if (tokens.length < 2) return "請輸入：/toggle <編號或ID>";
    const { sha, config } = await readRoutesConfig(env);
    const idx = findRouteIndex(config.routes || [], tokens[1]);
    if (idx < 0) return `找不到編號或 ID 為「${tokens[1]}」的航線。`;
    const target = config.routes[idx];
    target.enabled = !target.enabled;
    await saveRoutesConfig(
      env,
      config,
      sha,
      `chore(line-bot): ${target.enabled ? "啟用" : "停用"} ${target.id}`
    );
    return `${target.enabled ? "🟢 已啟用" : "⚪ 已停用"}監測：「${target.name}」`;
  }

  if (cmd === "/del" || cmd === "/delete" || cmd === "刪除") {
    if (tokens.length < 2) return "請輸入：/del <編號或ID>";
    const { sha, config } = await readRoutesConfig(env);
    const idx = findRouteIndex(config.routes || [], tokens[1]);
    if (idx < 0) return `找不到編號或 ID 為「${tokens[1]}」的航線。`;
    const [removed] = config.routes.splice(idx, 1);
    await saveRoutesConfig(
      env,
      config,
      sha,
      `chore(line-bot): 刪除航線 ${removed.id}`
    );
    return `🗑 已刪除監測航線：「${removed.name}」`;
  }

  if (cmd === "/scan" || cmd === "立即掃描") {
    const branch = env.GITHUB_BRANCH || "main";
    await ghFetch(env, "/actions/workflows/flight-monitor.yml/dispatches", {
      method: "POST",
      body: JSON.stringify({ ref: branch }),
    });
    return "🚀 已觸發 GitHub Actions 雲端立即掃描！約 1～3 分鐘完成，若有達標便宜機票將自動推播卡片給你。";
  }

  return null; // 非指令一般對話不打擾
}

export default {
  async fetch(request, env, ctx) {
    if (request.method === "GET") {
      return new Response("LINE Flight Radar Webhook is running.", {
        status: 200,
      });
    }
    if (request.method !== "POST") {
      return new Response("Method Not Allowed", { status: 405 });
    }

    const rawBody = await request.text();
    const signature = request.headers.get("x-line-signature") || "";
    const isValid = await verifyLineSignature(
      rawBody,
      signature,
      env.LINE_CHANNEL_SECRET
    );
    if (!isValid) {
      return new Response("Invalid signature", { status: 401 });
    }

    const body = JSON.parse(rawBody);
    const events = body.events || [];

    const tasks = events.map(async (event) => {
      if (event.type !== "message" || event.message?.type !== "text") return;
      try {
        const replyText = await handleTextCommand(
          event.message.text,
          event.source || {},
          env
        );
        if (replyText) {
          await replyLine(
            event.replyToken,
            replyText,
            env.LINE_CHANNEL_ACCESS_TOKEN
          );
        }
      } catch (err) {
        await replyLine(
          event.replyToken,
          `⚠️ 指令處理失敗：${err.message}`,
          env.LINE_CHANNEL_ACCESS_TOKEN
        );
      }
    });

    ctx.waitUntil(Promise.all(tasks));
    return new Response("OK", { status: 200 });
  },
};
