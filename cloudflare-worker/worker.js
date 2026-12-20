/**
 * 便宜機票監測雷達｜Cloudflare Workers LINE Webhook 指令機器人
 *
 * 特色：
 * 1. 零外部相依，可直接貼到 Cloudflare Dashboard 建立 Worker（免費版每日 10 萬次請求）
 * 2. 使用 LINE Reply API 回覆指令，完全不消耗每月 200 則免費主動推播（Push）額度
 * 3. 支援中文城市名（台北、東京、大阪、首爾等）、固定日期區間、彈性月份、人數、指定航空與排除廉航
 * 4. 新增航線後自動觸發 GitHub Actions 立即掃描該航線！
 *
 * 需在 Cloudflare Worker Settings -> Variables and Secrets 設定以下變數：
 * - LINE_CHANNEL_SECRET       (Secret) LINE Messaging API Channel Secret
 * - LINE_CHANNEL_ACCESS_TOKEN (Secret) LINE Messaging API Channel Access Token
 * - GITHUB_TOKEN              (Secret) GitHub Personal Access Token（repo + workflow）
 * - GITHUB_OWNER              (Text)   GitHub 帳號名稱（例如 ZavierLu）
 * - GITHUB_REPO               (Text)   GitHub 專案名稱（line-flight-radar）
 * - GITHUB_BRANCH             (Text)   分支名稱（main）
 * - ALLOWED_LINE_USER_IDS     (Text)   選填，允許操作指令的 LINE User ID（逗號分隔，留空不限制）
 */

const CITY_TO_IATA = {
  // 台灣
  台北: "TPE",
  臺北: "TPE",
  桃園: "TPE",
  松山: "TSA",
  高雄: "KHH",
  小港: "KHH",
  台中: "RMQ",
  臺中: "RMQ",
  // 日本
  日本: "NRT",
  東京: "NRT",
  成田: "NRT",
  羽田: "HND",
  大阪: "KIX",
  關西: "KIX",
  京都: "KIX",
  神戶: "UKB",
  福岡: "FUK",
  九州: "FUK",
  熊本: "KMJ",
  鹿兒島: "KOJ",
  宮崎: "KMI",
  佐賀: "HSG",
  長崎: "NGS",
  札幌: "CTS",
  北海道: "CTS",
  新千歲: "CTS",
  函館: "HKD",
  旭川: "AKJ",
  沖繩: "OKA",
  那霸: "OKA",
  石垣島: "ISG",
  宮古島: "MMY",
  名古屋: "NGO",
  中部: "NGO",
  小松: "KMQ",
  金澤: "KMQ",
  仙台: "SDJ",
  東北: "SDJ",
  花卷: "HNA",
  秋田: "AXT",
  青森: "AOJ",
  新潟: "KIJ",
  岡山: "OKJ",
  廣島: "HIJ",
  高松: "TAK",
  四國: "TAK",
  松山日本: "MYJ",
  // 韓國
  韓國: "ICN",
  首爾: "ICN",
  仁川: "ICN",
  金浦: "GMP",
  釜山: "PUS",
  濟州: "CJU",
  濟州島: "CJU",
  大邱: "TAE",
  清州: "CJJ",
  // 馬來西亞・新加坡・東南亞
  馬來西亞: "KUL",
  吉隆坡: "KUL",
  檳城: "PEN",
  亞庇: "BKI",
  沙巴: "BKI",
  蘭卡威: "LGK",
  古晉: "KCH",
  新山: "JHB",
  新加坡: "SIN",
  泰國: "BKK",
  曼谷: "BKK",
  廊曼: "DMK",
  清邁: "CNX",
  普吉島: "HKT",
  普吉: "HKT",
  香港: "HKG",
  澳門: "MFM",
  越南: "SGN",
  胡志明: "SGN",
  胡志明市: "SGN",
  河內: "HAN",
  峴港: "DAD",
  富國島: "PQC",
  芽莊: "CXR",
  菲律賓: "MNL",
  馬尼拉: "MNL",
  宿霧: "CEB",
  克拉克: "CRK",
  長灘島: "MPH",
  印尼: "CGK",
  雅加達: "CGK",
  峇里島: "DPS",
  巴里島: "DPS",
  柬埔寨: "PNH",
  金邊: "PNH",
  吳哥窟: "SAI",
  // 紐澳・歐美
  澳洲: "SYD",
  雪梨: "SYD",
  墨爾本: "MEL",
  布里斯本: "BNE",
  伯斯: "PER",
  紐西蘭: "AKL",
  奧克蘭: "AKL",
  基督城: "CHC",
  英國: "LHR",
  倫敦: "LHR",
  法國: "CDG",
  巴黎: "CDG",
  荷蘭: "AMS",
  阿姆斯特丹: "AMS",
  德國: "FRA",
  法蘭克福: "FRA",
  慕尼黑: "MUC",
  義大利: "FCO",
  羅馬: "FCO",
  米蘭: "MXP",
  奧地利: "VIE",
  維也納: "VIE",
  捷克: "PRG",
  布拉格: "PRG",
  瑞士: "ZRH",
  蘇黎世: "ZRH",
  土耳其: "IST",
  伊斯坦堡: "IST",
  杜拜: "DXB",
  美國: "LAX",
  洛杉磯: "LAX",
  舊金山: "SFO",
  紐約: "JFK",
  西雅圖: "SEA",
  芝加哥: "ORD",
  休士頓: "IAH",
  安大略: "ONT",
  加拿大: "YVR",
  溫哥華: "YVR",
  多倫多: "YYZ",
};

const HELP_TEXT = [
  "✈️ 便宜機票監測雷達｜LINE 指令說明",
  "",
  "➕ 新增【固定日期區間】監測（新增完自動立刻掃描！）：",
  "  /add 出發 抵達 出發日 回程日 目標價 [條件...]",
  "  範例：/add 台北 大阪 2027-04-30 2027-05-04 37500 3人 不含廉航",
  "  範例：/add 台北 東京 2027-05-14 2027-05-19 13000 星宇,長榮",
  "",
  "➕ 新增【彈性整月掃描】監測：",
  "  /add 出發 抵達 YYYY-MM 天數 目標價 [條件...]",
  "  範例：/add 台北 東京 2027-04 5天 11000",
  "  範例：/add TPE KIX 2027-05 5 12500 不含廉航",
  "",
  "✨ 可選條件（空白隔開、順序不限）：",
  "  • 人數：2人 / 3人（目標價請填總預算）",
  "  • 不含廉航：一鍵排除虎航、樂桃、酷航、捷星等",
  "  • 轉機：放寬為允許轉機（預設僅直飛）",
  "  • 指定航空：例如 星宇 或 長榮,華航",
  "",
  "📋 查看清單與歷史低價：/list 或 清單",
  "💰 修改目標價：/price 編號 價格（例：/price 1 9800）",
  "⏯ 啟用或停用：/toggle 編號（例：/toggle 1）",
  "🗑 刪除航線：/del 編號（例：/del 1）",
  "🚀 立即掃描全部：/scan 或 立即掃描",
  "🆔 查詢推播 ID：/id",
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

function resolveAirportCode(raw) {
  const cleaned = raw.trim();
  if (CITY_TO_IATA[cleaned]) return CITY_TO_IATA[cleaned];
  const upper = cleaned.toUpperCase();
  if (/^[A-Z]{3}$/.test(upper)) return upper;
  throw new Error(
    `無法辨識機場或城市「${cleaned}」，請改輸入 3 碼代碼（如 TPE、NRT、KIX）或常用中文城市名（如 台北、東京、大阪）。`
  );
}

function normalizeDateToken(raw) {
  const s = raw.trim().replaceAll("/", "-");
  if (/^\d{4}-\d{1,2}-\d{1,2}$/.test(s)) {
    const [y, m, d] = s.split("-");
    return `${y}-${m.padStart(2, "0")}-${d.padStart(2, "0")}`;
  }
  if (/^\d{4}-\d{1,2}$/.test(s)) {
    const [y, m] = s.split("-");
    return `${y}-${m.padStart(2, "0")}`;
  }
  return s;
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

async function triggerWorkflow(env, routeId = "") {
  const branch = env.GITHUB_BRANCH || "main";
  const inputs = routeId ? { route_id: routeId } : {};
  await ghFetch(env, "/actions/workflows/flight-monitor.yml/dispatches", {
    method: "POST",
    body: JSON.stringify({ ref: branch, inputs }),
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
  // 過濾口語贅字（例如「目標價」「預算」「低於」），讓「目標價 17000」或「目標價17000」都能辨識
  const cleanedTokens = [tokens[0]];
  for (const t of tokens.slice(1)) {
    const trimmed = t.trim();
    if (/^(目標價|目標|預算|低於|價格|票價|金額|約|大約|以下)[:：]?$/.test(trimmed)) {
      continue;
    }
    const strippedPrefix = trimmed.replace(/^(目標價|目標|預算|低於|價格|票價|金額)[:：]?/, "");
    cleanedTokens.push(strippedPrefix || trimmed);
  }

  // 固定日期：/add 台北 大阪 2027-04-30 2027-05-04 37500 [3人] [不含廉航] [轉機] [星宇,長榮]
  // 彈性月份：/add 台北 檳城 2027-07 7天 17000 [2人] [不含廉航] [轉機] [長榮]
  if (cleanedTokens.length < 6) {
    throw new Error(
      "參數不足！範例：\n固定日期：/add 台北 大阪 2027-04-30 2027-05-04 12500\n彈性月份：/add 台北 檳城 2027-07 7天 17000 不含廉航"
    );
  }
  const depRaw = cleanedTokens[1];
  const arrRaw = cleanedTokens[2];
  const dep = resolveAirportCode(depRaw);
  const arr = resolveAirportCode(arrRaw);

  const arg3 = normalizeDateToken(cleanedTokens[3]);
  const arg4 = normalizeDateToken(cleanedTokens[4]);
  const targetPrice = Number(cleanedTokens[5].replace(/[,元$NTnt以下]/g, ""));
  if (!Number.isFinite(targetPrice) || targetPrice <= 0) {
    throw new Error("目標價格必須為大於 0 的數字（例如 17000）");
  }

  let excludeLcc = false;
  let stops = "nonstop";
  let adults = 1;
  let autoScan = true;
  const includeAirlines = [];

  for (const extra of cleanedTokens.slice(6)) {
    const flag = extra.trim();
    if (!flag) continue;
    if (/^(不含廉航|排除廉航|傳統航空|nolcc|exclude_lcc)$/i.test(flag)) {
      excludeLcc = true;
    } else if (/^(轉機|含轉機|any)$/i.test(flag)) {
      stops = "any";
    } else if (/^(直飛|僅直飛|nonstop)$/i.test(flag)) {
      stops = "nonstop";
    } else if (/^(不掃描|noscan)$/i.test(flag)) {
      autoScan = false;
    } else if (/^(\d+)[人位]$/.test(flag)) {
      adults = Math.max(1, Math.min(9, Number(flag.match(/^(\d+)/)[1])));
    } else {
      // 其餘文字視為指定航空公司（支援逗號或頓號分隔）
      flag
        .split(/[,，、/]/)
        .map((s) => s.trim())
        .filter(Boolean)
        .forEach((a) => includeAirlines.push(a));
    }
  }

  const labelFrom = CITY_TO_IATA[depRaw] ? depRaw : dep;
  const labelTo = CITY_TO_IATA[arrRaw] ? arrRaw : arr;
  const stamp = Date.now().toString(36).slice(-4);

  let routeObj;
  if (/^\d{4}-\d{2}$/.test(arg3)) {
    const tripDays = Number(arg4.replace(/天$/, ""));
    if (!Number.isFinite(tripDays) || tripDays < 1 || tripDays > 30) {
      throw new Error("遊玩天數請填入 1～30（例如 5 或 5天）");
    }
    routeObj = {
      id: `${dep.toLowerCase()}-${arr.toLowerCase()}-${arg3.replace("-", "")}-${stamp}`,
      name: `${labelFrom} → ${labelTo}（${arg3} 彈性 ${tripDays} 天）`,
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
      adults,
      travel_class: "economy",
      exclude_lcc: excludeLcc,
      include_airlines: includeAirlines,
      exclude_airlines: [],
      provider: "auto",
    };
  } else if (/^\d{4}-\d{2}-\d{2}$/.test(arg3) && /^\d{4}-\d{2}-\d{2}$/.test(arg4)) {
    routeObj = {
      id: `${dep.toLowerCase()}-${arr.toLowerCase()}-${arg3.slice(5).replace("-", "")}-${stamp}`,
      name: `${labelFrom} → ${labelTo}（${arg3.slice(5)}～${arg4.slice(5)}）`,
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
      adults,
      travel_class: "economy",
      exclude_lcc: excludeLcc,
      include_airlines: includeAirlines,
      exclude_airlines: [],
      provider: "auto",
    };
  } else {
    throw new Error(
      "日期格式無法辨識！請使用 YYYY-MM（彈性月份）或 YYYY-MM-DD（固定日期）。"
    );
  }

  return { routeObj, autoScan };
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
    return `🆔 此對話的 ${kind}：\n${targetId}`;
  }

  if (cmd === "/help" || cmd === "help" || cmd === "說明" || cmd === "指令") {
    return HELP_TEXT;
  }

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
    const lines = [`📋 目前共 ${routes.length} 條監測航線：`];
    routes.forEach((r, idx) => {
      const status = r.enabled ? "🟢" : "⚪";
      const period =
        r.mode === "flexible_month"
          ? `${r.month} 玩${r.trip_days}天`
          : `${r.outbound_date}～${r.return_date || "單程"}`;
      const hist = (history.routes || {})[r.id];
      const histText = hist
        ? `｜最新 NT$${Number(hist.latest_price ?? hist.lowest_price).toLocaleString("zh-TW")}（最低 NT$${Number(hist.lowest_price).toLocaleString("zh-TW")}）`
        : "｜尚未掃描";
      const tags = [];
      if ((r.adults || 1) > 1) tags.push(`${r.adults}人`);
      if (r.exclude_lcc) tags.push("不含廉航");
      if (r.include_airlines?.length) tags.push(`限${r.include_airlines.join("/")}`);
      const tagStr = tags.length ? ` [${tags.join("・")}]` : "";
      lines.push(
        `${idx + 1}. ${status} ${r.departure_id}→${r.arrival_id}｜${period}\n   目標 NT$${Number(r.target_price).toLocaleString("zh-TW")}${histText}${tagStr}`
      );
    });
    return lines.join("\n");
  }

  if (cmd === "/add" || cmd === "新增") {
    const { routeObj, autoScan } = parseAddCommand(tokens);
    const { sha, config } = await readRoutesConfig(env);
    config.routes = config.routes || [];
    config.routes.push(routeObj);
    await saveRoutesConfig(
      env,
      config,
      sha,
      `chore(line-bot): 新增航線 ${routeObj.id}`
    );

    let scanNote = "\n\n輸入 /scan 可隨時手動掃描。";
    if (autoScan) {
      try {
        await triggerWorkflow(env, routeObj.id);
        scanNote = "\n\n🚀 已自動啟動首次雲端查價！若有低於目標價會立刻推播卡片給你。";
      } catch {
        scanNote = "\n\n⏰ 已加入排程清單，下次排程自動監測（或輸入 /scan 立即掃描）。";
      }
    }

    const details = [
      `✅ 已新增監測（編號 #${config.routes.length}）：`,
      `✈️ ${routeObj.name}（${routeObj.departure_id} → ${routeObj.arrival_id}）`,
      `💰 目標價：NT$${routeObj.target_price.toLocaleString("zh-TW")}（${routeObj.adults} 位成人｜${routeObj.stops === "nonstop" ? "僅直飛" : "含轉機"}）`,
    ];
    if (routeObj.exclude_lcc) details.push("🚫 篩選：已排除廉價航空");
    if (routeObj.include_airlines.length) {
      details.push(`🎯 限定航空：${routeObj.include_airlines.join("、")}`);
    }
    return details.join("\n") + scanNote;
  }

  if (cmd === "/price" || cmd === "改價") {
    if (tokens.length < 3) {
      return "請輸入：/price <編號或ID> <新目標價>\n範例：/price 1 9800";
    }
    const newPrice = Number(tokens[2].replace(/[,元$NTnt]/g, ""));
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
    await triggerWorkflow(env);
    return "🚀 已觸發 GitHub Actions 雲端立即掃描！約 1～2 分鐘完成，若有達標便宜機票將自動推播卡片給你。";
  }

  return null;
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
