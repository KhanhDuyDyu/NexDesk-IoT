/* NexDesk IoT Pro Web App PWA Client (Laptop + iPhone) */

const state = {
  data: null,
  history: [],
  activeTab: "dashboard",
  browserVoice: false,
  lastPlaySeq: 0,
  ws: null,
  token: localStorage.getItem("nexdesk-token") || "",
  btnEditorInitialized: false,
};

const TAB_TITLES = {
  dashboard: "Tổng quan hệ thống",
  hardware: "Phần cứng, Pin & Tiến trình",
  remote: "Điều khiển từ xa, Touchpad & Slide",
  mcu: "Thiết bị bàn Dual-MCU (ESP32 ↔ STM32)",
  files: "Trao đổi File & Clipboard (iPhone ↔ Laptop)",
  focus: "Quản lý tập trung (Pomodoro)",
  automation: "Tự động hóa thông minh",
  ai: "Trợ lý thông minh NexDesk AI",
  stats: "Thống kê báo cáo & Trung tâm bảo mật",
  iot: "IoT COM, USB Serial & Thông báo",
};

const BUTTON_ACTION_OPTIONS = [
  { value: "launch_app:vscode", label: "Mở VS Code" },
  { value: "launch_app:stm32cubeide", label: "Mở STM32CubeIDE" },
  { value: "launch_app:arduino", label: "Mở Arduino IDE" },
  { value: "lenovo_cycle:", label: "Đổi vòng 3 chế độ Lenovo" },
  { value: "focus_toggle:", label: "Bật / Tạm dừng Pomodoro" },
  { value: "speak_status:", label: "Đọc nhiệt độ & Pin ra loa" },
  { value: "screenshot:", label: "Chụp ảnh màn hình" },
  { value: "volume_mute:", label: "Bật / Tắt tiếng (Mute)" },
  { value: "media_play_pause:", label: "Phát / Tạm dừng Media" },
  { value: "lock:", label: "Khóa màn hình Windows" },
  { value: "workspace:coding", label: "Chuyển Coding Mode" },
  { value: "workspace:study", label: "Chuyển Study Mode" },
  { value: "workspace:gaming", label: "Chuyển Gaming Mode" },
  { value: "workspace:silent", label: "Chuyển Silent Mode" },
];

document.addEventListener("DOMContentLoaded", async () => {
  consumePairTokenFromUrl();
  initNavigation();
  initTheme();
  initVoiceToggle();
  initTouchpad();
  registerServiceWorker();
  await checkAuthAndBoot();
});

function consumePairTokenFromUrl() {
  const params = new URLSearchParams(location.search);
  const pairTok = params.get("pair");
  if (pairTok) {
    state.token = pairTok;
    localStorage.setItem("nexdesk-token", pairTok);
    history.replaceState({}, "", location.pathname);
    showToast("Đã ghép nối thiết bị thành công qua QR!");
  }
}

function registerServiceWorker() {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
}

function initNavigation() {
  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
}

function switchTab(tab) {
  state.activeTab = tab;
  document.querySelectorAll(".tab-panel").forEach((el) => el.classList.remove("active"));
  const panel = document.getElementById(`tab-${tab}`);
  if (panel) panel.classList.add("active");

  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tab);
  });
  document.getElementById("pageTitle").textContent = TAB_TITLES[tab] || "NexDesk IoT";

  if (tab === "hardware") {
    loadHardware(false);
    loadProcesses();
  } else if (tab === "files") {
    loadFiles();
    loadClipboard();
  } else if (tab === "automation") {
    loadRules();
  } else if (tab === "ai") {
    loadAiConfig();
  } else if (tab === "stats") {
    loadStats();
    loadSecurity();
  } else if (tab === "iot") {
    loadComPorts();
    loadAlerts();
    loadLogs();
  }
}

function initTheme() {
  const saved = localStorage.getItem("nexdesk-theme") || "dark";
  document.documentElement.setAttribute("data-theme", saved);
  const btn = document.getElementById("themeToggleBtn");
  btn.textContent = saved === "dark" ? "🌙" : "☀️";
  btn.addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("nexdesk-theme", next);
    btn.textContent = next === "dark" ? "🌙" : "☀️";
    drawChart();
  });
}

function initVoiceToggle() {
  const btn = document.getElementById("voiceToggleBtn");
  const update = () => {
    btn.textContent = state.browserVoice ? "🗣️" : "🔇";
  };
  update();
  btn.addEventListener("click", () => {
    state.browserVoice = !state.browserVoice;
    update();
    showToast(state.browserVoice ? "Đã bật đọc thử giọng tiếng Việt trên trình duyệt" : "Đã tắt giọng đọc trình duyệt");
  });
}

function speakVietnamese(text) {
  if (!state.browserVoice || !("speechSynthesis" in window) || !text) return;
  try {
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = "vi-VN";
    utter.rate = 1.02;
    window.speechSynthesis.speak(utter);
  } catch (_) {}
}

async function api(url, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (!(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  if (state.token) {
    headers["X-NexDesk-Token"] = state.token;
  }
  const res = await fetch(url, { ...options, headers });
  if (res.status === 401) {
    showPinOverlay(true);
  }
  return res.json();
}

function authQuerySuffix() {
  return state.token ? `&token=${encodeURIComponent(state.token)}` : "";
}

async function checkAuthAndBoot() {
  try {
    const sec = await api("/api/security/status");
    if (sec.pin_enabled && !sec.authenticated) {
      showPinOverlay(true);
      return;
    }
    showPinOverlay(false);
    await fetchInitialData();
    connectWebSocket();
  } catch (err) {
    console.error("Boot error:", err);
  }
}

function showPinOverlay(show) {
  document.getElementById("pinOverlay").classList.toggle("hidden", !show);
}

async function submitPinLogin(ev) {
  ev.preventDefault();
  const pin = document.getElementById("pinLoginInput").value;
  const errEl = document.getElementById("pinLoginErr");
  const res = await api("/api/security/login", {
    method: "POST",
    body: JSON.stringify({ pin, device: isMobile() ? "iPhone PWA" : "Laptop Browser" }),
  });
  if (res.ok && res.token) {
    state.token = res.token;
    localStorage.setItem("nexdesk-token", res.token);
    errEl.classList.add("hidden");
    showPinOverlay(false);
    await fetchInitialData();
    connectWebSocket();
    showToast("Đã mở khóa NexDesk!");
  } else {
    errEl.textContent = res.detail || "Sai mã PIN";
    errEl.classList.remove("hidden");
  }
}

async function fetchInitialData() {
  try {
    const [health, hist, stateData] = await Promise.all([
      api("/api/health"),
      api("/api/telemetry/history?limit=45"),
      api("/api/telemetry"),
    ]);
    if (health.iphone_url) {
      document.getElementById("lanUrlText").textContent = health.iphone_url;
    }
    const csvBtn = document.getElementById("exportCsvBtn");
    const htmlBtn = document.getElementById("exportHtmlBtn");
    if (csvBtn) csvBtn.href = `/api/stats/export?format=csv${authQuerySuffix()}`;
    if (htmlBtn) htmlBtn.href = `/api/stats/export?format=html${authQuerySuffix()}`;
    state.history = hist.items || [];
    if (stateData && stateData.telemetry) {
      handleStateUpdate(stateData);
    }
  } catch (err) {
    console.error("Init error:", err);
  }
}

function connectWebSocket() {
  if (state.ws && state.ws.readyState === WebSocket.OPEN) return;
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const tokQ = state.token ? `?token=${encodeURIComponent(state.token)}` : "";
  const ws = new WebSocket(`${proto}//${location.host}/ws${tokQ}`);
  state.ws = ws;

  ws.onopen = () => setConnectionStatus(true);
  ws.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "state_update") handleStateUpdate(msg);
    } catch (_) {}
  };
  ws.onclose = () => {
    setConnectionStatus(false);
    setTimeout(connectWebSocket, 2500);
  };
  ws.onerror = () => ws.close();
}

function setConnectionStatus(online) {
  const pill = document.getElementById("connPill");
  const txt = document.getElementById("connText");
  pill.classList.toggle("online", online);
  pill.classList.toggle("offline", !online);
  txt.textContent = online ? "Đã kết nối Agent" : "Mất kết nối — Đang thử lại...";
}

function handleStateUpdate(payload) {
  state.data = payload;
  const t = payload.telemetry;

  state.history.push({
    ts: t.timestamp,
    cpu_percent: t.cpu.percent,
    ram_percent: t.ram.percent,
    gpu_temp: t.gpu.temp_c,
  });
  if (state.history.length > 60) state.history.shift();

  const playSeq = payload.mcu.audio.play_seq || 0;
  if (state.lastPlaySeq > 0 && playSeq > state.lastPlaySeq) {
    speakVietnamese(payload.mcu.audio.last_text);
  }
  state.lastPlaySeq = playSeq;

  renderTopbar(payload);
  renderDashboard(payload);
  renderLenovo(payload.lenovo);
  renderWorkspaces(payload.workspace);
  renderMcu(payload);
  renderFocus(payload.focus);
  renderAlertBadge(payload.alerts_unread);
}

function renderTopbar(p) {
  const t = p.telemetry;
  const wsObj = (p.workspace.all || []).find((w) => w.id === p.workspace.current);
  document.getElementById("workspaceChip").textContent = wsObj ? `${wsObj.icon} ${wsObj.name}` : p.workspace.current;
  document.getElementById("topbarMeta").textContent =
    `${t.gpu.available ? t.gpu.name : "Windows 11"} · IP LAN: ${t.network.lan_ip}`;

  const cd = document.getElementById("shutdownCountdown");
  const rem = p.control.scheduled_shutdown_sec;
  if (rem && rem > 0) {
    cd.classList.remove("hidden");
    cd.textContent = `⏳ Tắt máy sau ${formatClock(rem)}`;
  } else {
    cd.classList.add("hidden");
  }
}

function renderDashboard(p) {
  const t = p.telemetry;
  document.getElementById("cpuPct").textContent = `${t.cpu.percent.toFixed(1)}%`;
  document.getElementById("cpuTempTag").textContent =
    t.cpu.temp_c != null ? `${t.cpu.temp_c}°C · ${t.cpu.cores_logical}T` : `${t.cpu.cores_logical} luồng`;
  document.getElementById("cpuBar").style.width = `${Math.min(100, t.cpu.percent)}%`;
  document.getElementById("cpuFoot").textContent =
    t.cpu.temp_c != null ? `Nhiệt độ CPU: ${t.cpu.temp_c}°C (Lenovo WMI)` : (t.cpu.percent > 85 ? "CPU đang tải cao" : "Hoạt động ổn định");

  if (t.gpu.available) {
    document.getElementById("gpuUtil").textContent = `${t.gpu.util_percent ?? 0}%`;
    document.getElementById("gpuTemp").textContent = `${t.gpu.temp_c ?? "--"}°C`;
    document.getElementById("gpuBar").style.width = `${Math.min(100, t.gpu.util_percent || 0)}%`;
    document.getElementById("gpuFoot").textContent =
      `VRAM ${Math.round(t.gpu.vram_used_mb || 0)}/${Math.round(t.gpu.vram_total_mb || 0)} MB · ${t.gpu.power_w ?? "--"} W`;
  } else {
    document.getElementById("gpuUtil").textContent = "N/A";
    document.getElementById("gpuTemp").textContent = "--°C";
    document.getElementById("gpuFoot").textContent = t.gpu.name;
  }

  document.getElementById("ramPct").textContent = `${t.ram.percent.toFixed(1)}%`;
  document.getElementById("ramTotal").textContent = `${t.ram.total_gb} GB`;
  document.getElementById("ramBar").style.width = `${Math.min(100, t.ram.percent)}%`;
  document.getElementById("ramFoot").textContent = `Đã dùng ${t.ram.used_gb} GB · Trống ${t.ram.available_gb} GB`;

  if (t.battery.available) {
    document.getElementById("batPct").textContent = `${t.battery.percent}%`;
    document.getElementById("batState").textContent = t.battery.ac_plugged ? "⚡ Cắm sạc" : "🔋 Pin";
    document.getElementById("batBar").style.width = `${t.battery.percent}%`;
    const wearTxt = t.battery.wear_percent != null ? ` · Chai ${t.battery.wear_percent}%` : "";
    document.getElementById("batFoot").textContent = `${t.battery.status_text}${wearTxt}`;
  } else {
    document.getElementById("batPct").textContent = "AC";
    document.getElementById("batState").textContent = "Nguồn trực tiếp";
    document.getElementById("batBar").style.width = "100%";
    document.getElementById("batFoot").textContent = t.battery.status_text;
  }

  document.getElementById("netSpeed").textContent = `${formatSpeed(t.network.down_kbps)} / ${formatSpeed(t.network.up_kbps)}`;
  document.getElementById("uptimeVal").textContent = formatUptime(t.uptime_sec);
  document.getElementById("lanIpVal").textContent = t.network.lan_ip;
  document.getElementById("wsClientsVal").textContent = String(p.ws_clients);

  const mcuBadge = document.getElementById("mcuMiniStatus");
  const modeBadge = document.getElementById("mcuModeBadge");
  const sb = p.serial_bridge || {};
  const label = sb.connected
    ? `🟢 USB Serial (${sb.port})`
    : p.mcu.hardware_online
    ? "🟢 ESP32 ↔ STM32 Online"
    : "Dual-MCU Simulator";
  if (mcuBadge) mcuBadge.textContent = label;
  if (modeBadge) modeBadge.textContent = label;

  const sbBadge = document.getElementById("serialBridgeBadge");
  if (sbBadge) {
    sbBadge.textContent = sb.connected ? `🟢 USB Serial: ${sb.port}` : "USB Serial: Chưa nối";
  }

  document.getElementById("disksGrid").innerHTML = (t.disks || [])
    .map(
      (d) => `
      <div class="disk-item">
        <div class="disk-head"><span>Ổ ${d.drive}</span><span>${d.percent}%</span></div>
        <div class="bar"><div class="bar-fill ${d.percent > 85 ? "gpu" : "cpu"}" style="width:${d.percent}%"></div></div>
        <div class="disk-sub">Trống ${d.free_gb} GB / ${d.total_gb} GB</div>
      </div>`
    )
    .join("");

  drawChart();
}

function drawChart() {
  const canvas = document.getElementById("telemetryChart");
  if (!canvas || !canvas.offsetParent) return;
  const ctx = canvas.getContext("2d");
  const w = (canvas.width = canvas.clientWidth);
  const h = (canvas.height = 210);
  ctx.clearRect(0, 0, w, h);

  ctx.strokeStyle = "rgba(148,163,184,0.14)";
  ctx.lineWidth = 1;
  ctx.font = "11px sans-serif";
  ctx.fillStyle = "#94a3b8";
  for (let i = 0; i <= 4; i++) {
    const y = 16 + ((h - 32) * i) / 4;
    ctx.beginPath();
    ctx.moveTo(32, y);
    ctx.lineTo(w - 8, y);
    ctx.stroke();
    ctx.fillText(`${100 - i * 25}`, 4, y + 4);
  }

  const pts = state.history;
  if (pts.length < 2) return;
  const drawSeries = (key, color) => {
    ctx.beginPath();
    ctx.strokeStyle = color;
    ctx.lineWidth = 2.2;
    let started = false;
    pts.forEach((pt, idx) => {
      const val = pt[key];
      if (val == null) return;
      const x = 32 + ((w - 42) * idx) / (pts.length - 1);
      const clamped = Math.max(0, Math.min(100, val));
      const y = h - 16 - ((h - 32) * clamped) / 100;
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    });
    ctx.stroke();
  };
  drawSeries("cpu_percent", "#38bdf8");
  drawSeries("ram_percent", "#a855f7");
  drawSeries("gpu_temp", "#f97316");
}

function renderLenovo(lenovo) {
  if (!lenovo || !lenovo.modes) return;
  const label = lenovo.backend_label || "";
  const b1 = document.getElementById("lenovoBackendDash");
  const b2 = document.getElementById("lenovoBackendRemote");
  if (b1) b1.textContent = label;
  if (b2) b2.textContent = label;

  const fanEl = document.getElementById("lenovoFansTag");
  if (fanEl) {
    if (lenovo.fan1_rpm != null || lenovo.fan2_rpm != null) {
      fanEl.textContent = `🌀 Fan1: ${lenovo.fan1_rpm ?? "--"} RPM · Fan2: ${lenovo.fan2_rpm ?? "--"} RPM`;
    } else {
      fanEl.textContent = lenovo.is_admin ? "🌀 Quạt: Auto" : "🌀 Chạy Admin để đọc quạt/CPU°C";
    }
  }

  for (let lvl = 0; lvl <= 2; lvl++) {
    const kb = document.getElementById(`kbdBtn${lvl}`);
    if (kb) kb.classList.toggle("primary", lenovo.keyboard_light === lvl);
  }

  const html = lenovo.modes
    .map(
      (m) => `
      <button class="lenovo-card ${m.id} ${m.id === lenovo.current ? "active" : ""}" onclick="sendLenovoMode('${m.id}')">
        <div class="lenovo-ico">${m.icon}</div>
        <div>
          <div class="lenovo-name">${escapeHtml(m.name)} <span class="lenovo-en">(${escapeHtml(m.en_name)})</span></div>
          <div class="lenovo-desc">${escapeHtml(m.description)}</div>
        </div>
      </button>`
    )
    .join("");
  const g1 = document.getElementById("lenovoModesDash");
  const g2 = document.getElementById("lenovoModesRemote");
  if (g1) g1.innerHTML = html;
  if (g2) g2.innerHTML = html;
}

async function sendLenovoMode(modeId) {
  const res = await api("/api/lenovo/mode", {
    method: "POST",
    body: JSON.stringify({ mode: modeId, source: isMobile() ? "iphone" : "web" }),
  });
  showToast(res.detail || "Đã đổi chế độ Lenovo");
}

async function sendLenovoKbd(level) {
  const res = await api("/api/lenovo/keyboard", {
    method: "POST",
    body: JSON.stringify({ level, source: isMobile() ? "iphone" : "web" }),
  });
  showToast(res.detail || "Đã chỉnh đèn phím");
}

function renderWorkspaces(wsState) {
  const grid = document.getElementById("workspaceGrid");
  if (!grid || !wsState.all) return;
  grid.innerHTML = wsState.all
    .map(
      (w) => `
      <button class="ws-card ${w.id === wsState.current ? "active" : ""}" onclick="sendWorkspace('${w.id}')">
        <div class="ws-ico">${w.icon}</div>
        <div class="ws-name">${w.name}</div>
        <div class="ws-desc">${w.description}</div>
      </button>`
    )
    .join("");
}

async function sendWorkspace(id) {
  const res = await api("/api/workspace", {
    method: "POST",
    body: JSON.stringify({ workspace: id, source: isMobile() ? "iphone" : "web" }),
  });
  if (res.ok) showToast(`Đã chuyển sang ${res.workspace.name}`);
}

async function sendControl(command, params = {}) {
  const res = await api("/api/control", {
    method: "POST",
    body: JSON.stringify({ command, params, source: isMobile() ? "iphone" : "web" }),
  });
  if (command !== "mouse_move") {
    showToast(res.detail || (res.ok ? "Đã thực hiện" : "Có lỗi xảy ra"));
  }
}

function confirmControl(command, message, params = {}) {
  if (window.confirm(message)) sendControl(command, params);
}

async function sendRemoteText(enter) {
  const inp = document.getElementById("remoteTypeInput");
  const text = inp.value;
  if (!text) return;
  await sendControl("type_text", { text, enter });
  inp.value = "";
}

function initTouchpad() {
  const pad = document.getElementById("touchpadArea");
  if (!pad) return;
  let lastX = null;
  let lastY = null;
  let moved = false;
  let accDx = 0;
  let accDy = 0;
  let flushTimer = null;

  const flush = () => {
    flushTimer = null;
    if (Math.abs(accDx) >= 1 || Math.abs(accDy) >= 1) {
      const dx = Math.round(accDx * 1.8);
      const dy = Math.round(accDy * 1.8);
      accDx = 0;
      accDy = 0;
      sendControl("mouse_move", { dx, dy });
    }
  };

  pad.addEventListener("pointerdown", (e) => {
    pad.setPointerCapture(e.pointerId);
    lastX = e.clientX;
    lastY = e.clientY;
    moved = false;
  });

  pad.addEventListener("pointermove", (e) => {
    if (lastX === null) return;
    const dx = e.clientX - lastX;
    const dy = e.clientY - lastY;
    lastX = e.clientX;
    lastY = e.clientY;
    if (Math.abs(dx) + Math.abs(dy) > 1.5) moved = true;
    accDx += dx;
    accDy += dy;
    if (!flushTimer) flushTimer = setTimeout(flush, 35);
  });

  pad.addEventListener("pointerup", () => {
    if (!moved && lastX !== null) {
      sendControl("mouse_click", { button: "left" });
    }
    lastX = null;
    lastY = null;
  });
}

function renderMcu(p) {
  const mcu = p.mcu;
  const t = p.telemetry;

  const pageSel = document.getElementById("tftPageSelect");
  if (pageSel.options.length === 0) {
    mcu.tft_pages.forEach((pg) => {
      const opt = document.createElement("option");
      opt.value = pg.id;
      opt.textContent = `${pg.id}. ${pg.name}`;
      pageSel.appendChild(opt);
    });
  }
  pageSel.value = String(mcu.tft_page);
  document.getElementById("tftPageBadge").textContent = `Trang ${mcu.tft_page}/${mcu.tft_pages.length}`;

  const trkSel = document.getElementById("dfTrackSelect");
  if (trkSel.options.length === 0) {
    Object.entries(mcu.tracks).forEach(([id, txt]) => {
      const opt = document.createElement("option");
      opt.value = id;
      opt.textContent = `${String(id).padStart(4, "0")}.mp3 — ${txt}`;
      trkSel.appendChild(opt);
    });
  }

  const strip = document.getElementById("ledStrip");
  const led = mcu.led;
  document.getElementById("ledMetaText").textContent =
    led.enabled ? `${led.mode} · ${led.brightness}% · ${led.bar_source}` : "OFF";
  document.getElementById("ledEnabledChk").checked = led.enabled;

  const colorInp = document.getElementById("ledColorInp");
  const modeSel = document.getElementById("ledModeSel");
  const barSel = document.getElementById("ledBarSel");
  const brRange = document.getElementById("ledBrRange");
  const spdRange = document.getElementById("ledSpdRange");
  const sensRange = document.getElementById("ledSensRange");
  const mSrcSel = document.getElementById("ledMusicSrcSel");
  if (document.activeElement !== colorInp) colorInp.value = led.color.startsWith("#") ? led.color : "#22C55E";
  if (document.activeElement !== modeSel) modeSel.value = led.mode === "off" ? "solid" : led.mode;
  if (document.activeElement !== barSel) barSel.value = led.bar_source || "status";
  if (mSrcSel && document.activeElement !== mSrcSel) mSrcSel.value = led.music_source || "bass";
  if (document.activeElement !== brRange) {
    brRange.value = led.brightness;
    document.getElementById("ledBrVal").textContent = `${led.brightness}%`;
  }
  if (spdRange && document.activeElement !== spdRange) {
    spdRange.value = led.speed || 3;
    document.getElementById("ledSpdVal").textContent = String(led.speed || 3);
  }
  if (sensRange && document.activeElement !== sensRange) {
    sensRange.value = led.music_sensitivity || 1.2;
    document.getElementById("ledSensVal").textContent = Number(led.music_sensitivity || 1.2).toFixed(1);
  }
  const viz = p.visualizer || {};
  const mBadge = document.getElementById("musicLiveBadge");
  if (mBadge) {
    if (viz.active) {
      const hitTag = viz.last_hit === "chat" ? "⬇️ CHÁT" : (viz.last_hit === "bum" ? "⬆️ BÙM" : "🎵 Chờ nhịp");
      mBadge.textContent = `${hitTag} · Bùm #${viz.bum_count || 0} / Chát #${viz.chat_count || 0}`;
    } else {
      mBadge.textContent = "Chờ chế độ nhạc";
    }
  }

  let litCount = 8;
  if (led.mode === "music_bumchat") {
    litCount = viz.last_hit === "bum" ? 8 : (viz.last_hit === "chat" ? 1 : Math.max(1, Math.round(((viz.level || 0) / 100) * 8)));
  } else if (led.mode === "music_vu" || led.mode === "music_rainbow") {
    litCount = Math.max(1, Math.round(((viz.level || 0) / 100) * 8));
  } else if (led.mode === "charge_wave") {
    litCount = Math.round(((t.battery.percent || 100) / 100) * 8);
  } else if (led.mode === "pomo_bar") {
    const remRatio = p.focus.total_sec > 0 ? p.focus.remaining_sec / p.focus.total_sec : 1;
    litCount = Math.ceil(remRatio * 8);
  } else if (led.bar_source === "cpu") litCount = Math.round((t.cpu.percent / 100) * 8);
  else if (led.bar_source === "ram") litCount = Math.round((t.ram.percent / 100) * 8);
  else if (led.bar_source === "battery") litCount = Math.round(((t.battery.percent || 100) / 100) * 8);
  else if (led.bar_source === "pomodoro") litCount = Math.round((p.focus.progress_percent / 100) * 8);

  const rainbow = ["#ef4444", "#f97316", "#eab308", "#22c55e", "#06b6d4", "#3b82f6", "#8b5cf6", "#ec4899"];
  const vuPal = ["#22c55e", "#4ade80", "#84cc16", "#eab308", "#f59e0b", "#f97316", "#ef4444", "#dc2626"];
  const firePal = ["#dc2626", "#ef4444", "#f97316", "#f97316", "#f59e0b", "#fbbf24", "#fde047", "#fef08a"];
  const oceanPal = ["#1d4ed8", "#2563eb", "#0284c7", "#0891b2", "#06b6d4", "#22d3ee", "#06b6d4", "#0284c7"];
  const cyberPal = ["#ec4899", "#d946ef", "#a855f7", "#8b5cf6", "#6366f1", "#3b82f6", "#06b6d4", "#22d3ee"];
  const tempVal = Math.max(t.cpu.temp_c || 0, t.gpu.temp_c || 45);
  const thermalColor = tempVal > 82 ? "#ef4444" : tempVal > 70 ? "#f97316" : tempVal > 55 ? "#eab308" : "#22c55e";

  strip.innerHTML = "";
  for (let i = 0; i < 8; i++) {
    const bulb = document.createElement("div");
    bulb.className = "led-bulb";
    let isOn = led.enabled && led.mode !== "off" && led.brightness > 0 && i < litCount;
    if (led.mode === "music_center" && led.enabled && led.brightness > 0) {
      const rings = Math.max(1, Math.round(((viz.level || 0) / 100) * 4));
      isOn = i >= 4 - rings && i < 4 + rings;
    }
    if (isOn) {
      let c = led.color;
      if (led.mode === "rainbow" || led.mode === "music_rainbow") c = rainbow[i];
      else if (led.mode === "music_vu") c = vuPal[i];
      else if (led.mode === "music_center") c = cyberPal[i];
      else if (led.mode === "thermal") c = thermalColor;
      else if (led.mode === "charge_wave") c = (t.battery.percent || 100) < 20 ? "#ef4444" : "#22c55e";
      else if (led.mode === "pomo_bar") c = p.focus.remaining_sec <= 60 ? "#f59e0b" : "#38bdf8";
      else if (led.mode === "fire") c = firePal[i];
      else if (led.mode === "ocean") c = oceanPal[i];
      else if (led.mode === "cyber") c = cyberPal[i];
      else if (led.mode === "police") c = i < 4 ? "#ef4444" : "#3b82f6";
      bulb.style.background = c;
      bulb.style.boxShadow = `0 0 ${8 + led.brightness / 3}px ${c}`;
      if (led.mode === "blink" || led.mode === "police" || (led.mode === "thermal" && tempVal > 82)) bulb.classList.add("blink");
      if (["breathe", "chase", "knight", "fire", "ocean", "cyber", "sparkle", "charge_wave"].includes(led.mode)) bulb.classList.add("breathe");
    }
    strip.appendChild(bulb);
  }

  const tft = document.getElementById("tftScreen");
  const pg = mcu.tft_page;
  const nowStr = new Date().toLocaleTimeString("vi-VN", { hour12: false });
  const dateStr = new Date().toLocaleDateString("vi-VN");
  let title = "NEXDESK TFT";
  let body = "";
  if (pg === 1) {
    title = "1. TỔNG QUAN HỆ THỐNG";
    body = `<div>CPU : ${t.cpu.percent.toFixed(1)}% ${t.cpu.temp_c ? `(${t.cpu.temp_c}°C)` : ""}</div>
            <div>GPU : ${t.gpu.available ? `${t.gpu.util_percent}% (${t.gpu.temp_c}°C)` : "N/A"}</div>
            <div>RAM : ${t.ram.percent.toFixed(1)}% (${t.ram.used_gb}/${t.ram.total_gb}G)</div>
            <div>BAT : ${t.battery.available ? t.battery.percent + "%" : "AC"} ${t.battery.ac_plugged ? "[CHG]" : ""}</div>`;
  } else if (pg === 2) {
    title = "2. NHIỆT ĐỘ & RTX 3050";
    body = `<div class="tft-big">${t.gpu.temp_c ?? "--"}°C</div>
            <div>VRAM: ${Math.round(t.gpu.vram_used_mb || 0)} / ${Math.round(t.gpu.vram_total_mb || 0)} MB</div>
            <div>PWR : ${t.gpu.power_w ?? "--"} W · FAN: ${p.lenovo.fan1_rpm ?? "--"} RPM</div>`;
  } else if (pg === 3) {
    title = "3. QUẢN LÝ PIN";
    body = `<div class="tft-big">${t.battery.available ? t.battery.percent + "%" : "AC"}</div>
            <div>${t.battery.status_text}</div>`;
  } else if (pg === 4) {
    title = "4. TỐC ĐỘ MẠNG";
    body = `<div>DOWN: ${formatSpeed(t.network.down_kbps)}</div>
            <div>UP  : ${formatSpeed(t.network.up_kbps)}</div>
            <div>LAN : ${t.network.lan_ip}</div>`;
  } else if (pg === 5) {
    title = "5. ĐỒNG HỒ BÀN";
    body = `<div class="tft-big">${nowStr}</div><div style="text-align:center">${dateStr}</div>`;
  } else if (pg === 6) {
    title = `6. POMODORO (${p.focus.phase.toUpperCase()})`;
    body = `<div class="tft-big">${formatClock(p.focus.remaining_sec)}</div>
            <div style="text-align:center">Trạng thái: ${p.focus.state} · Xong: ${p.focus.completed_sessions}</div>`;
  } else {
    title = "7. WORKSPACE & AUDIO";
    body = `<div>MODE: ${p.workspace.current.toUpperCase()} (${p.lenovo.current.toUpperCase()})</div>
            <div>MSG : ${escapeHtml(mcu.audio.last_text)}</div>`;
  }
  tft.innerHTML = `<div class="tft-title">${title}</div><div class="tft-body">${body}</div>`;

  document.getElementById("encModeLabel").textContent = mcu.encoder_mode;
  document.getElementById("phyButtons").innerHTML = mcu.buttons
    .map(
      (b) => `
      <button class="phy-btn" onclick="triggerMcuButton(${b.id})">
        <small>BTN ${b.id}</small>
        <strong>${escapeHtml(b.label)}</strong>
      </button>`
    )
    .join("");

  if (!state.btnEditorInitialized) {
    renderButtonEditor(mcu.buttons);
    state.btnEditorInitialized = true;
  }

  document.getElementById("audioMuteChk").checked = mcu.audio.muted;
  const volRange = document.getElementById("dfVolRange");
  if (document.activeElement !== volRange) {
    volRange.value = mcu.audio.volume;
    document.getElementById("dfVolVal").textContent = mcu.audio.volume;
  }
  document.getElementById("dfLastTrack").textContent = `${String(mcu.audio.last_track).padStart(4, "0")}.mp3 (#${mcu.audio.play_seq || 1})`;
  document.getElementById("dfLastText").textContent = mcu.audio.last_text;

  document.getElementById("uartLog").innerHTML = (mcu.uart_log || [])
    .slice()
    .reverse()
    .map((item) => {
      const isTx = item.direction.startsWith("ESP32");
      return `<div class="uart-line"><span class="uart-dir ${isTx ? "tx" : "rx"}">[${item.direction}]</span><span>${escapeHtml(item.frame)}</span></div>`;
    })
    .join("");
}

function renderButtonEditor(buttons) {
  const grid = document.getElementById("btnConfigGrid");
  if (!grid) return;
  grid.innerHTML = buttons
    .map((b) => {
      const curVal = `${b.action}:${b.param || ""}`;
      const opts = BUTTON_ACTION_OPTIONS.map(
        (o) => `<option value="${o.value}" ${o.value === curVal ? "selected" : ""}>${o.label}</option>`
      ).join("");
      return `
        <div class="btn-cfg-item" data-btn-id="${b.id}">
          <strong class="muted">Nút BTN ${b.id}</strong>
          <input type="text" class="bcfg-label" value="${escapeHtml(b.label)}" placeholder="Nhãn nút" />
          <select class="bcfg-action">${opts}</select>
        </div>`;
    })
    .join("");
}

async function saveButtonConfig() {
  const items = Array.from(document.querySelectorAll("#btnConfigGrid .btn-cfg-item"));
  const buttons = items.map((el) => {
    const id = Number(el.dataset.btnId);
    const label = el.querySelector(".bcfg-label").value.trim() || `Nút ${id}`;
    const [action, param = ""] = el.querySelector(".bcfg-action").value.split(":");
    return { id, label, action, param };
  });
  const res = await api("/api/mcu/buttons", { method: "POST", body: JSON.stringify({ buttons }) });
  if (res.ok) showToast("Đã lưu chức năng 6 nút nhấn STM32!");
}

async function setTftPage(pageId) {
  await api("/api/mcu/page", { method: "POST", body: JSON.stringify({ page: Number(pageId) }) });
}
function stepTftPage(delta) {
  if (!state.data) return;
  const total = state.data.mcu.tft_pages.length;
  const next = ((state.data.mcu.tft_page - 1 + delta + total) % total) + 1;
  setTftPage(next);
}
async function quickLedMode(mode) {
  document.getElementById("ledEnabledChk").checked = true;
  document.getElementById("ledModeSel").value = mode;
  await updateLedFromUi(false);
  showToast(`Đã bật hiệu ứng LED: ${mode}`);
}

async function updateLedFromUi(fromColorPicker = false) {
  const modeSel = document.getElementById("ledModeSel");
  const presetModes = ["rainbow", "music_vu", "music_center", "music_rainbow", "thermal", "charge_wave", "pomo_bar", "fire", "ocean", "cyber", "police"];
  if (fromColorPicker && presetModes.includes(modeSel.value)) modeSel.value = "solid";
  await api("/api/mcu/led", {
    method: "POST",
    body: JSON.stringify({
      enabled: document.getElementById("ledEnabledChk").checked,
      color: document.getElementById("ledColorInp").value,
      mode: modeSel.value,
      bar_source: document.getElementById("ledBarSel").value,
      brightness: Number(document.getElementById("ledBrRange").value),
      speed: Number(document.getElementById("ledSpdRange")?.value || 3),
      music_sensitivity: Number(document.getElementById("ledSensRange")?.value || 1.3),
      music_source: document.getElementById("ledMusicSrcSel")?.value || "bass",
    }),
  });
}
async function updateAudioMute() {
  await api("/api/mcu/audio", {
    method: "POST",
    body: JSON.stringify({ muted: document.getElementById("audioMuteChk").checked }),
  });
}
async function updateAudioVol() {
  await api("/api/mcu/audio", {
    method: "POST",
    body: JSON.stringify({ volume: Number(document.getElementById("dfVolRange").value) }),
  });
}
async function playSelectedTrack() {
  const id = Number(document.getElementById("dfTrackSelect").value);
  await api("/api/mcu/audio", { method: "POST", body: JSON.stringify({ play_track: id, force: true }) });
  showToast(`Đã gửi lệnh phát ${String(id).padStart(4, "0")}.mp3`);
}
async function speakDynamicStatus() {
  const res = await api("/api/mcu/speak-status", { method: "POST" });
  if (res.ok) showToast(`🗣️ Loa DFPlayer: ${res.spoken_text}`);
}
async function triggerMcuButton(id) {
  const res = await api("/api/mcu/button/trigger", { method: "POST", body: JSON.stringify({ id }) });
  showToast(`BTN ${id}: ${res.detail || "OK"}`);
}
async function triggerEncoder(direction) {
  const res = await api("/api/mcu/encoder", { method: "POST", body: JSON.stringify({ direction }) });
  showToast(`Encoder: ${res.detail || direction}`);
}

async function loadFiles() {
  const res = await api("/api/files");
  document.getElementById("sharedDirLabel").textContent = `Thư mục lưu trên Laptop: ${res.dir || "shared_files"}`;
  const list = document.getElementById("filesList");
  if (!res.items || res.items.length === 0) {
    list.innerHTML = `<div class="muted">Chưa có file nào trong thư mục chia sẻ.</div>`;
    return;
  }
  list.innerHTML = res.items
    .map(
      (f) => `
      <div class="rule-item">
        <div>
          <div class="rule-title">${escapeHtml(f.name)}</div>
          <div class="rule-meta">${formatBytes(f.size_bytes)} · ${formatTime(f.modified_at)}</div>
        </div>
        <div class="chip-row">
          <a class="btn sm primary" href="/api/files/download/${encodeURIComponent(f.name)}${state.token ? "?token=" + encodeURIComponent(state.token) : ""}">⬇️ Tải về</a>
          <button class="btn sm danger" onclick="deleteSharedFile('${escapeHtml(f.name).replace(/'/g, "\\'")}')">🗑</button>
        </div>
      </div>`
    )
    .join("");
}

async function uploadSelectedFiles() {
  const inp = document.getElementById("fileUploadInput");
  if (!inp.files || inp.files.length === 0) {
    showToast("Hãy chọn ít nhất 1 file hoặc ảnh trước");
    return;
  }
  const fd = new FormData();
  for (const f of inp.files) fd.append("files", f);
  const res = await api("/api/files/upload", { method: "POST", body: fd });
  if (res.ok) {
    inp.value = "";
    showToast(`Đã gửi ${res.files.length} file sang Laptop!`);
    loadFiles();
  } else {
    showToast(res.detail || "Lỗi tải file");
  }
}

async function deleteSharedFile(name) {
  await api(`/api/files/${encodeURIComponent(name)}`, { method: "DELETE" });
  loadFiles();
}

async function loadClipboard() {
  const res = await api("/api/clipboard");
  document.getElementById("clipboardText").value = res.text || "";
  const hist = document.getElementById("clipHistoryList");
  hist.innerHTML = (res.history || [])
    .map(
      (c) => `
      <div class="rule-item">
        <div style="flex:1;min-width:0;word-break:break-word;font-size:12.5px;">${escapeHtml(c.text)}</div>
        <button class="btn sm" onclick="copyTextValue(decodeURIComponent('${encodeURIComponent(c.text)}'))">📋 Copy</button>
      </div>`
    )
    .join("") || `<div class="muted">Chưa có lịch sử clipboard.</div>`;
}

async function sendClipboard() {
  const text = document.getElementById("clipboardText").value;
  await api("/api/clipboard", {
    method: "POST",
    body: JSON.stringify({ text, source: isMobile() ? "iphone" : "laptop" }),
  });
  showToast("Đã đồng bộ vào Clipboard của Laptop!");
  loadClipboard();
}

function copyClipboardToDevice() {
  copyTextValue(document.getElementById("clipboardText").value);
}

function copyTextValue(text) {
  if (!text) return;
  navigator.clipboard?.writeText(text).then(() => showToast("Đã copy vào bộ nhớ tạm!"));
}

function renderFocus(f) {
  document.getElementById("pomoClock").textContent = formatClock(f.remaining_sec);
  document.getElementById("pomoBar").style.width = `${f.progress_percent}%`;
  document.getElementById("pomoCompleted").textContent = String(f.completed_sessions);
  document.getElementById("pomoWorkCfg").textContent = `${f.work_minutes} phút`;
  document.getElementById("pomoBreakCfg").textContent = `${f.break_minutes} phút`;
  document.getElementById("focusPhaseBadge").textContent = f.phase === "work" ? "Phiên học tập" : "Giờ nghỉ ngơi";
  document.getElementById("pomoStateText").textContent =
    f.state === "running" ? "Đang chạy" : f.state === "paused" ? "Tạm dừng" : "Chờ bắt đầu";
  document.getElementById("pomoToggleBtn").textContent = f.state === "running" ? "⏸️ Tạm dừng" : "▶️ Bắt đầu";
}

async function sendFocus(action, extra = {}) {
  await api("/api/focus", { method: "POST", body: JSON.stringify({ action, ...extra }) });
}

async function loadHardware(force) {
  const data = await api(`/api/hardware${force ? "?force=1" : ""}`);
  document.getElementById("hardwareSpecs").innerHTML = `
    <div class="spec-row"><span>Hãng / Model</span><strong>${escapeHtml(data.manufacturer)} · ${escapeHtml(data.model)}</strong></div>
    <div class="spec-row"><span>Hostname</span><strong>${escapeHtml(data.hostname)}</strong></div>
    <div class="spec-row"><span>Hệ điều hành</span><strong>${escapeHtml(data.os)}</strong></div>
    <div class="spec-row"><span>CPU</span><strong>${escapeHtml(data.cpu.name)} (${data.cpu.logical_cores}T)</strong></div>
    <div class="spec-row"><span>GPU</span><strong>${escapeHtml(data.gpu.name)}</strong></div>
    <div class="spec-row"><span>Tổng RAM</span><strong>${data.ram_total_gb} GB</strong></div>
  `;
  const bh = data.battery_health || {};
  document.getElementById("batteryHealthBox").innerHTML = `
    <div><span>Dung lượng thiết kế</span><strong>${bh.design_mwh ? (bh.design_mwh / 1000).toFixed(1) + " Wh" : "Cần Admin"}</strong></div>
    <div><span>Sạc đầy thực tế</span><strong>${bh.full_mwh ? (bh.full_mwh / 1000).toFixed(1) + " Wh" : "--"}</strong></div>
    <div><span>Độ chai pin</span><strong>${bh.wear_percent != null ? bh.wear_percent + "% (Còn " + bh.health_percent + "%)" : "--"}</strong></div>
    <div><span>Số chu kỳ sạc</span><strong>${bh.cycles != null ? bh.cycles + " chu kỳ" : "--"}</strong></div>
  `;
  document.getElementById("sensorMatrix").innerHTML = (data.sensors || [])
    .map(
      (s) => `
      <div class="sensor-row">
        <div><strong>${escapeHtml(s.name)}</strong></div>
        <span>${s.supported ? "✅ Hỗ trợ" : "⏳ Mở rộng"}</span>
      </div>`
    )
    .join("");
}

async function loadProcesses() {
  const res = await api("/api/processes?limit=15");
  document.getElementById("processTableBody").innerHTML = (res.items || [])
    .map(
      (p) => `
      <tr>
        <td><strong>${escapeHtml(p.name)}</strong></td>
        <td>${p.pid}</td>
        <td>${p.instances || 1}</td>
        <td>${p.memory_mb} MB</td>
        <td><button class="btn sm danger" onclick="killProcess(${p.pid}, '${escapeHtml(p.name).replace(/'/g, "\\'")}')">✖ Đóng</button></td>
      </tr>`
    )
    .join("");
}

async function killProcess(pid, name) {
  if (!window.confirm(`Đóng ứng dụng ${name} (PID ${pid})?`)) return;
  const res = await api("/api/processes/kill", {
    method: "POST",
    body: JSON.stringify({ pid, name, source: isMobile() ? "iphone" : "web" }),
  });
  showToast(res.detail || "Đã xử lý");
  if (res.ok) loadProcesses();
}

async function loadRules() {
  const res = await api("/api/automation");
  document.getElementById("rulesList").innerHTML = (res.items || [])
    .map(
      (r) => `
      <div class="rule-item">
        <div>
          <div class="rule-title">${escapeHtml(r.name)}</div>
          <div class="rule-meta">
            Nếu <code>${r.metric} ${r.operator} ${r.threshold}</code> → LED ${r.led_color} (${r.led_mode})
            ${r.dfplayer_track ? `· MP3 #${String(r.dfplayer_track).padStart(4, "0")}` : ""} · Cooldown ${r.cooldown_sec}s
          </div>
        </div>
        <div class="chip-row">
          <button class="btn sm" onclick="toggleRule(${r.id}, ${r.enabled ? "false" : "true"})">${r.enabled ? "✅ Bật" : "⛔ Tắt"}</button>
          <button class="btn sm primary" onclick="testRule(${r.id})">▶ Test</button>
          <button class="btn sm danger" onclick="deleteRule(${r.id})">🗑</button>
        </div>
      </div>`
    )
    .join("");
}

async function createRule(ev) {
  ev.preventDefault();
  const payload = {
    name: document.getElementById("rName").value,
    metric: document.getElementById("rMetric").value,
    operator: document.getElementById("rOp").value,
    threshold: Number(document.getElementById("rThreshold").value),
    dfplayer_track: Number(document.getElementById("rTrack").value),
    led_color: document.getElementById("rColor").value,
    led_mode: "blink",
    message: document.getElementById("rMessage").value,
  };
  const res = await api("/api/automation", { method: "POST", body: JSON.stringify(payload) });
  if (res.ok) {
    ev.target.reset();
    showToast("Đã thêm quy tắc tự động hóa mới");
    loadRules();
  }
}
async function toggleRule(id, enabled) {
  await api(`/api/automation/${id}`, { method: "PATCH", body: JSON.stringify({ enabled }) });
  loadRules();
}
async function testRule(id) {
  const res = await api(`/api/automation/${id}/test`, { method: "POST" });
  if (res.ok) showToast(`Đã kích hoạt thử: ${res.alert.title}`);
}
async function deleteRule(id) {
  await api(`/api/automation/${id}`, { method: "DELETE" });
  loadRules();
}

async function loadAiConfig() {
  const cfg = await api("/api/ai/config");
  document.getElementById("aiModeBadge").textContent =
    cfg.has_api_key ? `Gemini Cloud (${cfg.model})` : "Local Smart Engine (Miễn phí)";
}

async function saveAiConfig() {
  const key = document.getElementById("aiApiKeyInput").value;
  await api("/api/ai/config", { method: "POST", body: JSON.stringify({ api_key: key }) });
  showToast("Đã lưu cấu hình AI!");
  loadAiConfig();
}

function appendChat(role, text) {
  const box = document.getElementById("aiChatBox");
  const el = document.createElement("div");
  el.className = `chat-msg ${role}`;
  el.textContent = text;
  box.appendChild(el);
  box.scrollTop = box.scrollHeight;
}

async function askAiQuick(q) {
  document.getElementById("aiPromptInput").value = q;
  await sendAiPrompt(new Event("submit"));
}

async function sendAiPrompt(ev) {
  ev.preventDefault();
  const inp = document.getElementById("aiPromptInput");
  const msg = inp.value.trim();
  if (!msg) return;
  inp.value = "";
  appendChat("user", msg);
  const res = await api("/api/ai/chat", { method: "POST", body: JSON.stringify({ message: msg }) });
  appendChat("bot", res.reply || "Không có phản hồi.");
}

async function loadStats() {
  const s = await api("/api/stats/summary");
  document.getElementById("statsCardsGrid").innerHTML = `
    <div class="card kpi"><div class="kpi-head"><span>CPU TB / Đỉnh</span></div><div class="kpi-val">${s.cpu.avg ?? "--"}%</div><div class="kpi-foot">Đỉnh: ${s.cpu.max ?? "--"}% · ${s.samples} mẫu</div></div>
    <div class="card kpi"><div class="kpi-head"><span>GPU Temp TB / Đỉnh</span></div><div class="kpi-val">${s.gpu_temp.avg ?? "--"}°C</div><div class="kpi-foot">Đỉnh: ${s.gpu_temp.max ?? "--"}°C</div></div>
    <div class="card kpi"><div class="kpi-head"><span>RAM TB / Đỉnh</span></div><div class="kpi-val">${s.ram.avg ?? "--"}%</div><div class="kpi-foot">Đỉnh: ${s.ram.max ?? "--"}%</div></div>
    <div class="card kpi"><div class="kpi-head"><span>Cảnh báo / Lệnh</span></div><div class="kpi-val">${s.alerts_total} / ${s.commands_total}</div><div class="kpi-foot">Pomodoro: ${s.pomodoro_completed} phiên</div></div>
  `;
}

async function loadSecurity() {
  const s = await api("/api/security/status");
  document.getElementById("secPinBadge").textContent = s.pin_enabled ? "🔒 Đang bật khóa PIN" : "🔓 Đang tắt PIN";
  const list = document.getElementById("secDevicesList");
  list.innerHTML = (s.devices || [])
    .map(
      (d) => `
      <div class="rule-item">
        <div>
          <div class="rule-title">${escapeHtml(d.label)}</div>
          <div class="rule-meta">ID: ${d.id} · Truy cập cuối: ${formatTime(d.last_seen)}</div>
        </div>
        <button class="btn sm danger" onclick="revokeDevice('${d.id}')">Thu hồi</button>
      </div>`
    )
    .join("") || `<div class="muted">Chưa có thiết bị ghép nối nào.</div>`;
}

async function saveSecurityPin() {
  const pin = document.getElementById("secNewPin").value.trim();
  const res = await api("/api/security/pin", { method: "POST", body: JSON.stringify({ pin }) });
  if (res.ok && res.token) {
    state.token = res.token;
    localStorage.setItem("nexdesk-token", res.token);
    document.getElementById("secNewPin").value = "";
  }
  showToast(res.detail || "Đã cập nhật PIN");
  loadSecurity();
}

async function disableSecurityPin() {
  if (!window.confirm("Tắt khóa mã PIN?")) return;
  const res = await api("/api/security/pin", { method: "POST", body: JSON.stringify({ pin: "" }) });
  showToast(res.detail || "Đã tắt PIN");
  loadSecurity();
}

async function generatePairQr() {
  const res = await api("/api/security/pair-url?label=iPhone%20QR");
  if (!res.ok) return;
  const box = document.getElementById("qrBox");
  const img = document.getElementById("qrImage");
  document.getElementById("qrPairUrl").textContent = res.url;
  img.style.display = "block";
  img.src = `https://api.qrserver.com/v1/create-qr-code/?size=160x160&data=${encodeURIComponent(res.url)}`;
  box.classList.remove("hidden");
  loadSecurity();
}

async function revokeDevice(id) {
  await api(`/api/security/devices/${id}`, { method: "DELETE" });
  showToast("Đã thu hồi thiết bị");
  loadSecurity();
}

async function revokeAllDevices() {
  if (!window.confirm("Ngắt toàn bộ kết nối từ xa ngay lập tức?")) return;
  const res = await api("/api/security/revoke-all", { method: "POST" });
  showToast(`Đã thu hồi ${res.revoked || 0} phiên từ xa`);
  loadSecurity();
}

async function loadComPorts() {
  const res = await api("/api/iot/ports");
  const sb = res.serial_bridge || {};
  const el = document.getElementById("comPortsList");
  if (!res.ports || res.ports.length === 0) {
    el.innerHTML = `<div class="muted">Chưa phát hiện cổng COM nào đang cắm.</div>`;
    return;
  }
  el.innerHTML = res.ports
    .map((p) => {
      const isThis = sb.connected && sb.port === p.port;
      return `
        <div class="com-item">
          <div>
            <strong>${escapeHtml(p.port)}</strong> — ${escapeHtml(p.board_hint)}
            <div class="muted">${escapeHtml(p.description)}</div>
          </div>
          <div class="chip-row">
            ${
              isThis
                ? `<button class="btn sm danger" onclick="disconnectSerial()">Ngắt USB</button>`
                : `<button class="btn sm primary" onclick="connectSerial('${escapeHtml(p.port)}')">🔌 Kết nối USB</button>`
            }
          </div>
        </div>`;
    })
    .join("");
}

async function connectSerial(port) {
  const res = await api("/api/iot/serial/connect", { method: "POST", body: JSON.stringify({ port }) });
  showToast(res.detail || "Kết nối USB Serial");
  loadComPorts();
}

async function disconnectSerial() {
  const res = await api("/api/iot/serial/disconnect", { method: "POST" });
  showToast(res.detail || "Đã ngắt USB Serial");
  loadComPorts();
}

function renderAlertBadge(unread) {
  const badge = document.getElementById("sidebarAlertBadge");
  if (unread > 0) {
    badge.textContent = String(unread);
    badge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
  }
}

async function loadAlerts() {
  const res = await api("/api/alerts");
  const el = document.getElementById("alertsList");
  el.innerHTML = (res.items || [])
    .map(
      (a) => `
      <div class="alert-item ${a.severity}">
        <div>
          <div class="rule-title">${escapeHtml(a.title)}</div>
          <div class="rule-meta">${escapeHtml(a.message)}</div>
        </div>
        <div class="muted">${formatTime(a.ts)}</div>
      </div>`
    )
    .join("") || `<div class="muted">Không có thông báo nào.</div>`;
}
async function markAlertsRead() {
  await api("/api/alerts/read", { method: "POST" });
  loadAlerts();
}
async function clearAlerts() {
  await api("/api/alerts/clear", { method: "POST" });
  loadAlerts();
}
async function loadLogs() {
  const res = await api("/api/logs");
  document.getElementById("logsTableBody").innerHTML = (res.items || [])
    .map(
      (l) => `
      <tr>
        <td>${formatTime(l.ts)}</td>
        <td>${escapeHtml(l.source)}</td>
        <td><code>${escapeHtml(l.command)}</code></td>
        <td>${l.status === "ok" ? "✅ OK" : "❌ Lỗi"}</td>
        <td>${escapeHtml(l.detail)}</td>
      </tr>`
    )
    .join("");
}

function formatClock(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}
function formatUptime(sec) {
  return `${Math.floor(sec / 3600)} giờ ${Math.floor((sec % 3600) / 60)} phút`;
}
function formatSpeed(kbps) {
  return kbps >= 1024 ? `${(kbps / 1024).toFixed(2)} MB/s` : `${Number(kbps || 0).toFixed(1)} KB/s`;
}
function formatBytes(b) {
  if (b >= 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(2)} MB`;
  if (b >= 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${b} B`;
}
function formatTime(ts) {
  return new Date(ts * 1000).toLocaleTimeString("vi-VN", { hour12: false });
}
function isMobile() {
  return window.innerWidth <= 760;
}
function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}
function showToast(msg) {
  const wrap = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}
