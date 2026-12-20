/* 便宜機票監測雷達｜GitHub Pages 網頁後台邏輯 */

const STORAGE_KEY = "flight_radar_gh_conn_v1";

const state = {
  isLocalServer: false,
  lineConfigured: false,
  config: null,
  configSha: null,
  history: { routes: {}, updated_at: null },
  chart: null,
};

const $ = (id) => document.getElementById(id);

function showToast(msg, isError = false) {
  const el = $("toast");
  el.textContent = msg;
  el.className = `toast ${isError ? "err" : "ok"}`;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), 5500);
}

function getConn() {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
  } catch {
    return {};
  }
}

function saveConn(conn) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(conn));
}

function autoDetectGitHubRepo() {
  const host = window.location.hostname;
  if (host.endsWith(".github.io")) {
    const owner = host.replace(".github.io", "");
    const parts = window.location.pathname.split("/").filter(Boolean);
    const repo = parts[0] || "";
    return { owner, repo, branch: "main" };
  }
  return { owner: "", repo: "", branch: "main" };
}

function utf8ToBase64(str) {
  const bytes = new TextEncoder().encode(str);
  let binary = "";
  bytes.forEach((b) => (binary += String.fromCharCode(b)));
  return btoa(binary);
}

function base64ToUtf8(b64) {
  const binary = atob(b64.replace(/\n/g, ""));
  const bytes = Uint8Array.from(binary, (c) => c.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

async function ghApiFetch(path, options = {}) {
  const conn = getConn();
  if (!conn.owner || !conn.repo || !conn.token) {
    throw new Error("請先點擊右上角「⚙️ GitHub 連線」填入專案與 Token");
  }
  const url = `https://api.github.com/repos/${conn.owner}/${conn.repo}${path}`;
  const resp = await fetch(url, {
    ...options,
    headers: {
      Authorization: `Bearer ${conn.token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      ...(options.headers || {}),
    },
  });
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`GitHub API 錯誤 (${resp.status})：${text.slice(0, 180)}`);
  }
  return resp.status === 204 ? null : resp.json();
}

async function loadInitialData() {
  // 優先偵測是否運行在本機後台伺服器（開啟網頁後台.bat）
  try {
    const localResp = await fetch("/api/data");
    if (localResp.ok) {
      const payload = await localResp.json();
      if (payload.mode === "local") {
        state.isLocalServer = true;
        state.lineConfigured = Boolean(payload.line_configured);
        state.config = payload.config;
        state.history = payload.history || { routes: {}, updated_at: null };
        activateLocalModeUI();
        renderAll();
        showToast("✅ 已連線本機後台！修改航線直接點「儲存設定」，點「立即掃描」即刻查價。");
        return;
      }
    }
  } catch {
    // 非本機伺服器模式，改走 GitHub 或靜態模式
  }

  const conn = getConn();
  if (conn.owner && conn.repo && conn.token) {
    try {
      await loadFromGitHub();
      return;
    } catch (err) {
      showToast(`從 GitHub 載入失敗，改讀靜態快照：${err.message}`, true);
    }
  }

  // 免 Token 靜態模式（讀取 docs/data/ 快照）
  try {
    const [cfgResp, histResp] = await Promise.all([
      fetch("./data/routes.json"),
      fetch("./data/history.json"),
    ]);
    if (cfgResp.ok) {
      state.config = await cfgResp.json();
    }
    if (histResp.ok) {
      state.history = await histResp.json();
    }
  } catch {
    // 檔案直接本機 file:// 開啟時的預設結構
    state.config = {
      settings: {
        currency: "TWD",
        provider_order: ["fast_flights", "amadeus", "serpapi"],
        cooldown_hours: 24,
        min_price_drop: 300,
        notify_only_below_target: true,
        request_delay_seconds: 1.2,
      },
      routes: [],
    };
  }
  renderAll();
}

async function loadFromGitHub() {
  const conn = getConn();
  const branch = conn.branch || "main";
  const cfgFile = await ghApiFetch(`/contents/config/routes.json?ref=${encodeURIComponent(branch)}`);
  state.configSha = cfgFile.sha;
  state.config = JSON.parse(base64ToUtf8(cfgFile.content));

  try {
    const histFile = await ghApiFetch(`/contents/data/history.json?ref=${encodeURIComponent(branch)}`);
    state.history = JSON.parse(base64ToUtf8(histFile.content));
  } catch {
    state.history = { routes: {}, updated_at: null };
  }

  renderAll();
  showToast(`已成功從 ${conn.owner}/${conn.repo} 同步最新設定與價格歷史！`);
}

function collectGlobalSettings() {
  const s = state.config.settings;
  s.currency = ($("set-currency").value || "TWD").trim().toUpperCase();
  s.cooldown_hours = Number($("set-cooldown").value) || 24;
  s.min_price_drop = Number($("set-min-drop").value) || 300;
  s.request_delay_seconds = Number($("set-delay").value) || 1.2;
  s.notify_only_below_target = $("set-only-below").checked;
  s.provider_order = $("set-providers")
    .value.split(",")
    .map((x) => x.trim().toLowerCase())
    .filter(Boolean);
}

function activateLocalModeUI() {
  $("btn-toggle-local-env").classList.remove("hidden");
  $("btn-toggle-gh").classList.add("hidden");
  $("btn-save-gh").textContent = "💾 儲存設定（本機）";
  $("btn-trigger-scan").textContent = "🚀 立即掃描（本機）";
  const badge = $("local-line-badge");
  if (state.lineConfigured) {
    badge.textContent = "LINE 已設定";
    badge.className = "badge badge-on";
  } else {
    badge.textContent = "LINE 尚未設定（可免金鑰試跑）";
    badge.className = "badge badge-off";
  }
}

async function saveConfigToGitHub() {
  collectGlobalSettings();
  if (state.isLocalServer) {
    try {
      const resp = await fetch("/api/routes", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(state.config),
      });
      const res = await resp.json();
      if (!resp.ok || !res.ok) throw new Error(res.error || "儲存失敗");
      renderStats();
      showToast(`✅ ${res.message}`);
    } catch (err) {
      showToast(err.message, true);
    }
    return;
  }

  const conn = getConn();
  const branch = conn.branch || "main";
  try {
    // 取得最新 sha 避免衝突
    const latest = await ghApiFetch(`/contents/config/routes.json?ref=${encodeURIComponent(branch)}`);
    state.configSha = latest.sha;

    const jsonStr = JSON.stringify(state.config, null, 2) + "\n";
    const result = await ghApiFetch("/contents/config/routes.json", {
      method: "PUT",
      body: JSON.stringify({
        message: "chore(dashboard): 透過網頁後台更新監測航線設定",
        content: utf8ToBase64(jsonStr),
        sha: state.configSha,
        branch,
      }),
    });
    state.configSha = result.content.sha;
    renderStats();
    showToast("✅ 已成功儲存 config/routes.json 到 GitHub！");
  } catch (err) {
    showToast(err.message, true);
  }
}

async function triggerCloudScan() {
  if (state.isLocalServer) {
    const btn = $("btn-trigger-scan");
    btn.disabled = true;
    btn.textContent = "⏳ 掃描機票中（約 20~40 秒）...";
    showToast("✈️ 正在抓取即時機票票價，請稍候片刻...");
    try {
      const resp = await fetch("/api/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mock: false, dry_run: false }),
      });
      const res = await resp.json();
      if (!resp.ok || !res.ok) throw new Error(res.error || "掃描失敗");
      if (res.history) state.history = res.history;
      renderAll();
      showToast(res.message || "✅ 本機掃描完成！");
    } catch (err) {
      showToast(`掃描失敗：${err.message}`, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "🚀 立即掃描（本機）";
    }
    return;
  }

  const conn = getConn();
  const branch = conn.branch || "main";
  try {
    await ghApiFetch("/actions/workflows/flight-monitor.yml/dispatches", {
      method: "POST",
      body: JSON.stringify({ ref: branch }),
    });
    showToast("🚀 已成功觸發 GitHub Actions 立即掃描！約 1~3 分鐘後完成並視條件推播 LINE。");
  } catch (err) {
    showToast(err.message, true);
  }
}

async function saveLocalEnv() {
  try {
    const resp = await fetch("/api/env", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        LINE_CHANNEL_ACCESS_TOKEN: $("env-line-token").value,
        LINE_TARGET_ID: $("env-line-target").value,
        AMADEUS_CLIENT_ID: $("env-amadeus-id").value,
        AMADEUS_CLIENT_SECRET: $("env-amadeus-secret").value,
        SERPAPI_API_KEY: $("env-serpapi-key").value,
      }),
    });
    const res = await resp.json();
    if (!resp.ok || !res.ok) throw new Error(res.error || "儲存失敗");
    if ($("env-line-token").value.trim() && $("env-line-target").value.trim()) {
      state.lineConfigured = true;
      activateLocalModeUI();
    }
    showToast(`✅ ${res.message}`);
  } catch (err) {
    showToast(err.message, true);
  }
}

async function testLocalLine() {
  try {
    const resp = await fetch("/api/test-line", { method: "POST" });
    const res = await resp.json();
    if (!resp.ok || !res.ok) throw new Error(res.error || "發送失敗");
    showToast(res.message);
  } catch (err) {
    showToast(`LINE 測試失敗：${err.message}`, true);
  }
}

function formatMoney(num, currency = "TWD") {
  if (num === null || num === undefined || Number.isNaN(Number(num))) return "—";
  const prefix = currency === "TWD" ? "NT$" : `${currency} `;
  return `${prefix}${Number(num).toLocaleString("zh-TW")}`;
}

function renderAll() {
  if (!state.config) return;
  renderStats();
  renderGlobalSettings();
  renderRoutes();
  renderChartSelector();
  renderChart();
}

function renderStats() {
  const routes = state.config.routes || [];
  const enabledCount = routes.filter((r) => r.enabled).length;
  $("stat-active").textContent = `${enabledCount} / ${routes.length}`;

  const currency = state.config.settings?.currency || "TWD";
  const histRoutes = Object.values(state.history.routes || {});
  const lowestPrices = histRoutes
    .map((h) => Number(h.lowest_price))
    .filter((n) => Number.isFinite(n) && n > 0);
  $("stat-lowest").textContent = lowestPrices.length
    ? formatMoney(Math.min(...lowestPrices), currency)
    : "等待首次掃描";

  const order = state.config.settings?.provider_order || ["fast_flights"];
  $("stat-providers").textContent = order.join(" → ");

  if (state.history.updated_at) {
    const dt = new Date(state.history.updated_at);
    $("stat-updated").textContent = dt.toLocaleString("zh-TW", { hour12: false });
  } else {
    $("stat-updated").textContent = "尚未掃描";
  }
}

function renderGlobalSettings() {
  const s = state.config.settings || {};
  $("set-currency").value = s.currency || "TWD";
  $("set-cooldown").value = s.cooldown_hours ?? 24;
  $("set-min-drop").value = s.min_price_drop ?? 300;
  $("set-delay").value = s.request_delay_seconds ?? 1.2;
  $("set-providers").value = (s.provider_order || ["fast_flights", "amadeus", "serpapi"]).join(", ");
  $("set-only-below").checked = s.notify_only_below_target !== false;
}

function renderRoutes() {
  const container = $("routes-list");
  const routes = state.config.routes || [];
  const currency = state.config.settings?.currency || "TWD";

  if (!routes.length) {
    container.innerHTML = `<p class="hint">目前尚未設定任何航線，請點擊右上角「＋ 新增監測航線」。</p>`;
    return;
  }

  container.innerHTML = "";
  routes.forEach((route, idx) => {
    const hist = (state.history.routes || {})[route.id];
    const modeDesc =
      route.mode === "flexible_month"
        ? `彈性月份 ${route.month}（玩 ${route.trip_days} 天，每 ${route.scan_step_days || 2} 天掃描）`
        : `固定日期 ${route.outbound_date}${route.return_date ? " ～ " + route.return_date : "（單程）"}`;

    const stopsMap = {
      nonstop: "僅直飛",
      any: "不限轉機",
      "1_stop": "最多轉機1次",
      "2_stops": "最多轉機2次",
    };

    const filterTags = [];
    if (route.exclude_lcc) filterTags.push("排除廉航");
    if (route.include_airlines?.length) filterTags.push(`限定：${route.include_airlines.join("/")}`);
    if (route.exclude_airlines?.length) filterTags.push(`排除：${route.exclude_airlines.join("/")}`);

    const div = document.createElement("div");
    div.className = `route-item ${route.enabled ? "" : "disabled"}`;
    div.innerHTML = `
      <div>
        <div class="route-title-row">
          <span class="badge ${route.enabled ? "badge-on" : "badge-off"}">${route.enabled ? "監測中" : "已停用"}</span>
          <span class="route-title">${escapeHtml(route.name)}</span>
          <span class="badge badge-info">${escapeHtml(route.departure_id)} → ${escapeHtml(route.arrival_id)}</span>
          ${route.exclude_lcc ? '<span class="badge badge-warn">不含廉航</span>' : ""}
        </div>
        <div class="route-meta">
          ${escapeHtml(modeDesc)}｜${stopsMap[route.stops] || route.stops}｜目標價 <b>${formatMoney(route.target_price, currency)}</b>
          ${hist ? `｜最新 <b>${formatMoney(hist.latest_price, currency)}</b>（歷史最低 ${formatMoney(hist.lowest_price, currency)}）` : ""}
          ${filterTags.length ? `｜${escapeHtml(filterTags.join("・"))}` : ""}
        </div>
      </div>
      <div class="route-actions">
        <button class="btn btn-ghost btn-sm" data-act="toggle" data-idx="${idx}">${route.enabled ? "停用" : "啟用"}</button>
        <button class="btn btn-ghost btn-sm" data-act="edit" data-idx="${idx}">編輯</button>
        <button class="btn btn-danger btn-sm" data-act="delete" data-idx="${idx}">刪除</button>
      </div>
    `;
    container.appendChild(div);
  });
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function renderChartSelector() {
  const select = $("chart-route-select");
  const prev = select.value;
  select.innerHTML = "";
  const routes = state.config.routes || [];
  routes.forEach((r) => {
    const opt = document.createElement("option");
    opt.value = r.id;
    opt.textContent = `${r.name} (${r.departure_id}→${r.arrival_id})`;
    select.appendChild(opt);
  });
  if (prev && routes.some((r) => r.id === prev)) {
    select.value = prev;
  }
}

function renderChart() {
  const routeId = $("chart-route-select").value;
  const route = (state.config.routes || []).find((r) => r.id === routeId);
  const hist = (state.history.routes || {})[routeId];
  const currency = state.config.settings?.currency || "TWD";

  const summary = $("chart-summary");
  if (!route || !hist || !hist.points?.length) {
    summary.classList.add("hidden");
    if (state.chart) {
      state.chart.destroy();
      state.chart = null;
    }
    return;
  }

  summary.classList.remove("hidden");
  $("sum-latest").textContent = formatMoney(hist.latest_price, currency);
  $("sum-lowest").textContent = formatMoney(hist.lowest_price, currency);
  $("sum-avg").textContent = formatMoney(hist.average_price, currency);
  $("sum-target").textContent = formatMoney(route.target_price, currency);

  const labels = hist.points.map((p) => {
    const dt = new Date(p.ts);
    return `${dt.getMonth() + 1}/${dt.getDate()} ${String(dt.getHours()).padStart(2, "0")}:00`;
  });
  const prices = hist.points.map((p) => p.price);
  const targetLine = hist.points.map(() => route.target_price);

  if (state.chart) state.chart.destroy();
  const ctx = $("priceChart").getContext("2d");
  state.chart = new Chart(ctx, {
    type: "line",
    data: {
      labels,
      datasets: [
        {
          label: `掃描最低票價 (${currency})`,
          data: prices,
          borderColor: "#0f766e",
          backgroundColor: "rgba(15, 118, 110, 0.14)",
          fill: true,
          tension: 0.28,
          pointRadius: 4,
        },
        {
          label: `目標推播門檻 (${currency})`,
          data: targetLine,
          borderColor: "#dc2626",
          borderDash: [6, 6],
          pointRadius: 0,
          fill: false,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        tooltip: {
          callbacks: {
            afterLabel: (context) => {
              if (context.datasetIndex !== 0) return "";
              const p = hist.points[context.dataIndex];
              if (!p) return "";
              return `${p.airline || ""}｜${p.outbound_date || ""}${p.return_date ? "～" + p.return_date : ""}`;
            },
          },
        },
      },
      scales: {
        y: {
          ticks: {
            callback: (val) => formatMoney(val, currency),
          },
        },
      },
    },
  });
}

function loadDemoChart() {
  const routeId = $("chart-route-select").value || state.config?.routes?.[0]?.id;
  if (!routeId) {
    showToast("請先新增至少一條航線", true);
    return;
  }
  const route = state.config.routes.find((r) => r.id === routeId);
  const base = route.target_price;
  const now = Date.now();
  const demoOffsets = [1800, 1400, 1650, 900, 400, -350, -800, -150, -1200, -600];
  const points = demoOffsets.map((off, idx) => ({
    ts: new Date(now - (demoOffsets.length - idx) * 6 * 3600 * 1000).toISOString(),
    price: base + off,
    airline: idx % 2 === 0 ? "星宇航空（範例）" : "台灣虎航（範例）",
    outbound_date: route.outbound_date || `${route.month || "2027-04"}-12`,
    return_date: route.return_date || `${route.month || "2027-04"}-17`,
  }));
  const prices = points.map((p) => p.price);
  state.history.routes[routeId] = {
    id: routeId,
    latest_price: prices[prices.length - 1],
    lowest_price: Math.min(...prices),
    average_price: Math.round(prices.reduce((a, b) => a + b, 0) / prices.length),
    points,
  };
  renderStats();
  renderRoutes();
  renderChart();
  showToast("已載入範例價格走勢預覽（僅前端預覽，不會覆寫真實資料）。");
}

function toggleModalModeFields() {
  const isFlex = $("f-mode").value === "flexible_month";
  $("mode-flex-fields").classList.toggle("hidden", !isFlex);
  $("mode-fixed-fields").classList.toggle("hidden", isFlex);
}

function openModal(editIdx = -1) {
  $("f-edit-index").value = String(editIdx);
  if (editIdx >= 0) {
    const r = state.config.routes[editIdx];
    $("modal-title").textContent = "編輯監測航線";
    $("f-id").value = r.id;
    $("f-name").value = r.name;
    $("f-dep").value = r.departure_id;
    $("f-arr").value = r.arrival_id;
    $("f-target").value = r.target_price;
    $("f-trip-type").value = r.trip_type || "round_trip";
    $("f-mode").value = r.mode || "flexible_month";
    $("f-stops").value = r.stops || "nonstop";
    $("f-month").value = r.month || "";
    $("f-trip-days").value = r.trip_days || 5;
    $("f-step-days").value = String(r.scan_step_days || 2);
    $("f-outbound").value = r.outbound_date || "";
    $("f-return").value = r.return_date || "";
    $("f-class").value = r.travel_class || "economy";
    $("f-adults").value = r.adults || 1;
    $("f-provider").value = r.provider || "auto";
    $("f-include-airlines").value = (r.include_airlines || []).join(", ");
    $("f-exclude-airlines").value = (r.exclude_airlines || []).join(", ");
    $("f-exclude-lcc").checked = Boolean(r.exclude_lcc);
    $("f-enabled").checked = r.enabled !== false;
  } else {
    $("modal-title").textContent = "新增監測航線";
    $("route-form").reset();
    $("f-mode").value = "flexible_month";
    $("f-stops").value = "nonstop";
    $("f-trip-days").value = 5;
    $("f-step-days").value = "2";
    $("f-adults").value = 1;
    $("f-enabled").checked = true;
  }
  toggleModalModeFields();
  $("route-modal").classList.remove("hidden");
}

function closeModal() {
  $("route-modal").classList.add("hidden");
}

function handleFormSubmit(evt) {
  evt.preventDefault();
  const editIdx = Number($("f-edit-index").value);
  const mode = $("f-mode").value;
  const tripType = $("f-trip-type").value;
  const routeObj = {
    id: $("f-id").value.trim(),
    name: $("f-name").value.trim(),
    enabled: $("f-enabled").checked,
    mode,
    departure_id: $("f-dep").value.trim().toUpperCase(),
    arrival_id: $("f-arr").value.trim().toUpperCase(),
    month: mode === "flexible_month" ? $("f-month").value.trim() : "",
    trip_days: Number($("f-trip-days").value) || 5,
    scan_step_days: Number($("f-step-days").value) || 2,
    outbound_date: mode === "fixed" ? $("f-outbound").value.trim() : "",
    return_date: mode === "fixed" && tripType === "round_trip" ? $("f-return").value.trim() : "",
    trip_type: tripType,
    target_price: Number($("f-target").value),
    stops: $("f-stops").value,
    adults: Number($("f-adults").value) || 1,
    travel_class: $("f-class").value,
    exclude_lcc: $("f-exclude-lcc").checked,
    include_airlines: $("f-include-airlines").value.split(",").map((s) => s.trim()).filter(Boolean),
    exclude_airlines: $("f-exclude-airlines").value.split(",").map((s) => s.trim()).filter(Boolean),
    provider: $("f-provider").value,
  };

  if (mode === "flexible_month" && !routeObj.month) {
    showToast("彈性月份模式請選擇目標月份（YYYY-MM）", true);
    return;
  }
  if (mode === "fixed" && !routeObj.outbound_date) {
    showToast("固定日期模式請選擇出發日期", true);
    return;
  }

  if (editIdx >= 0) {
    state.config.routes[editIdx] = routeObj;
  } else {
    if (state.config.routes.some((r) => r.id === routeObj.id)) {
      showToast(`航線 ID '${routeObj.id}' 已存在，請改用不同名稱`, true);
      return;
    }
    state.config.routes.push(routeObj);
  }

  closeModal();
  renderAll();
  showToast("已套用變更！別忘了點擊右上角「💾 儲存設定到 GitHub」。");
}

function bindEvents() {
  const detected = autoDetectGitHubRepo();
  const saved = getConn();
  $("gh-owner").value = saved.owner || detected.owner || "";
  $("gh-repo").value = saved.repo || detected.repo || "";
  $("gh-branch").value = saved.branch || detected.branch || "main";
  $("gh-token").value = saved.token || "";

  $("btn-toggle-local-env").addEventListener("click", () => {
    $("local-env-panel").classList.toggle("hidden");
  });
  $("btn-save-env").addEventListener("click", saveLocalEnv);
  $("btn-test-line").addEventListener("click", testLocalLine);

  $("btn-toggle-gh").addEventListener("click", () => {
    $("gh-panel").classList.toggle("hidden");
  });

  $("btn-connect-gh").addEventListener("click", async () => {
    saveConn({
      owner: $("gh-owner").value.trim(),
      repo: $("gh-repo").value.trim(),
      branch: $("gh-branch").value.trim() || "main",
      token: $("gh-token").value.trim(),
    });
    await loadFromGitHub();
    $("gh-panel").classList.add("hidden");
  });

  $("btn-clear-gh").addEventListener("click", () => {
    localStorage.removeItem(STORAGE_KEY);
    $("gh-token").value = "";
    showToast("已清除本機儲存的 GitHub Token。");
  });

  $("btn-save-gh").addEventListener("click", saveConfigToGitHub);
  $("btn-trigger-scan").addEventListener("click", triggerCloudScan);
  $("btn-add-route").addEventListener("click", () => openModal(-1));
  $("btn-close-modal").addEventListener("click", closeModal);
  $("btn-cancel-modal").addEventListener("click", closeModal);
  $("f-mode").addEventListener("change", toggleModalModeFields);
  $("route-form").addEventListener("submit", handleFormSubmit);
  $("chart-route-select").addEventListener("change", renderChart);
  $("btn-demo-chart").addEventListener("click", loadDemoChart);

  $("routes-list").addEventListener("click", (evt) => {
    const btn = evt.target.closest("button[data-act]");
    if (!btn) return;
    const idx = Number(btn.dataset.idx);
    const act = btn.dataset.act;
    if (act === "toggle") {
      state.config.routes[idx].enabled = !state.config.routes[idx].enabled;
      renderAll();
    } else if (act === "edit") {
      openModal(idx);
    } else if (act === "delete") {
      const target = state.config.routes[idx];
      if (confirm(`確定要刪除航線「${target.name}」嗎？`)) {
        state.config.routes.splice(idx, 1);
        renderAll();
      }
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  bindEvents();
  loadInitialData();
});
