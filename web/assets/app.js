/* ==========================================================================
   区域气象数据发布与实时订阅系统 — 前端交互控制器
   驱动：/ (双端同屏)、/publisher、/subscriber
   支持：SSE 实时流 + file:// 离线演示
   ========================================================================== */

(function () {
  "use strict";

  const DEFAULT_CHANNELS = [
    { key: "temperature", label: "温度", topic: "iot/temperature", unit: "℃", filename: "temperature.txt", color: "#C84B31" },
    { key: "humidity", label: "湿度", topic: "iot/humidity", unit: "%RH", filename: "humidity.txt", color: "#0B7A75" },
    { key: "pressure", label: "气压", topic: "iot/pressure", unit: "hPa", filename: "pressure.txt", color: "#255C99" },
  ];

  const DEFAULT_MODES = [
    { value: "sample", label: "联调样例 (3条)" },
    { value: "temperature", label: "温度样例 (1条)" },
    { value: "all", label: "完整数据" },
  ];

  const OFFLINE_SAMPLES = [
    { topic: "iot/temperature", sensor: "temperature", label: "温度", timestamp: "2014-02-13T06:20:00", value: "3.0", unit: "℃" },
    { topic: "iot/humidity", sensor: "humidity", label: "湿度", timestamp: "2014-02-13T06:20:00", value: "93", unit: "%RH" },
    { topic: "iot/pressure", sensor: "pressure", label: "气压", timestamp: "2014-02-13T06:20:00", value: "989", unit: "hPa" },
  ];

  const MAX_MESSAGES = 1000;
  const MAX_SERIES = 60;
  const MAX_RECENT = 5;
  const INTERVAL_PRESETS = [0.05, 0.2, 0.5, 1.0];

  const isHttp = window.location.protocol === "http:" || window.location.protocol === "https:";
  const busChannel = typeof BroadcastChannel === "function" ? new BroadcastChannel("iot-telemetry-bus") : null;

  function loadSavedConn(storageKey) {
    const defaults = { transport: "mqtt", host: "127.0.0.1", port: 1883, username: "", password: "" };
    try {
      const raw = window.localStorage.getItem(storageKey);
      if (!raw) return defaults;
      const parsed = JSON.parse(raw);
      return {
        transport: ["auto", "local", "mqtt"].includes(parsed.transport) ? parsed.transport : "mqtt",
        host: String(parsed.host || "127.0.0.1").trim() || "127.0.0.1",
        port: Number(parsed.port) >= 1 && Number(parsed.port) <= 65535 ? Number(parsed.port) : 1883,
        username: String(parsed.username || ""),
        password: "",
      };
    } catch (_err) {
      return defaults;
    }
  }

  function saveConn(storageKey, cfg) {
    try {
      window.localStorage.setItem(storageKey, JSON.stringify({ ...cfg, password: "" }));
      return true;
    } catch (_err) {
      return false;
    }
  }

  function loadSavedDataDir() {
    try {
      return window.localStorage.getItem("iot_pub_data_dir") || "";
    } catch (_err) {
      return "";
    }
  }

  function saveDataDir(val) {
    try {
      window.localStorage.setItem("iot_pub_data_dir", val);
    } catch (_err) {
      // ignore storage errors
    }
  }

  function validateConn(cfg) {
    const host = String(cfg.host || "").trim();
    const port = Number(cfg.port);
    const username = String(cfg.username || "");
    const password = String(cfg.password || "");
    if (!host) throw new Error("请输入 Broker 地址");
    if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("端口范围 1–65535");
    if (password && !username) throw new Error("填写密码时需填写用户名");
    return {
      transport: ["auto", "local", "mqtt"].includes(cfg.transport) ? cfg.transport : "mqtt",
      host,
      port,
      username,
      password,
    };
  }

  const state = {
    offline: !isHttp,
    pubConn: loadSavedConn("iot_pub_conn"),
    subConn: loadSavedConn("iot_sub_conn"),
    pubDataDir: loadSavedDataDir(),
    meta: {
      default_broker_host: "127.0.0.1",
      default_broker_port: 1883,
      broker_online: false,
      channels: DEFAULT_CHANNELS,
      modes: DEFAULT_MODES,
      data_dir: { path: "./data", exists: false, all_ready: false, files: [] },
    },
    pub: {
      rev: 0,
      status: "idle",
      status_text: "就绪",
      running: false,
      active_transport: null,
      interval: 0.5,
      mode: "sample",
      data_dir: "./data",
      sent: 0,
      total: 0,
      missing: 0,
      percent: 0,
      elapsed: 0,
      latest: null,
      counts: { temperature: 0, humidity: 0, pressure: 0 },
      recent: [],
      error: null,
    },
    sub: {
      connected: false,
      state: "disconnected",
      status_text: "未连接",
      sensor: "temperature",
      label: "温度",
      topic: "iot/temperature",
      unit: "℃",
      error: null,
      count: 0,
      latest: null,
      stats: { min: null, max: null, avg: null },
      messages: [],
      series: [],
    },
    pubFormInitialized: false,
    chartHoverIndex: null,
    chartCoords: [],
    offlineTimer: null,
    offlineSum: 0,
  };

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function channelByKey(key) {
    return state.meta.channels.find((c) => c.key === key) || DEFAULT_CHANNELS[0];
  }

  function formatNumber(val) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    const num = Number(val);
    return Number.isInteger(num) ? String(num) : num.toFixed(1);
  }

  function formatJsonHighlight(payload) {
    if (!payload) return '<span class="pub-json-empty">等待发送</span>';
    const match = /^\{"([^"]+)":"([^"]+)"\}$/.exec(String(payload).trim());
    if (!match) return esc(payload);
    return `{<span class="pub-json-key">"${esc(match[1])}"</span>:<span class="pub-json-val">"${esc(match[2])}"</span>}`;
  }

  function setConnPill(mode, text) {
    const pill = document.getElementById("portal-conn-pill");
    const label = document.getElementById("portal-conn-text");
    if (!pill || !label) return;
    pill.classList.remove("is-live", "is-fallback");
    if (mode === "live") pill.classList.add("is-live");
    if (mode === "fallback") pill.classList.add("is-fallback");
    label.textContent = text;
  }

  function showOfflineBanner(message) {
    const el = document.getElementById("offline-banner");
    if (!el) return;
    el.hidden = !message;
    el.textContent = message || "";
  }

  async function apiPost(path, payload) {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `请求失败 (${res.status})`);
    return data;
  }

  /* --------------------------------------------------------------------------
     Portal View Switcher
     -------------------------------------------------------------------------- */
  function initPortalSwitcher() {
    const stage = document.getElementById("portal-stage");
    if (!stage) return;
    const buttons = document.querySelectorAll(".portal-seg-btn[data-view]");
    buttons.forEach((btn) => {
      btn.addEventListener("click", () => {
        const view = btn.getAttribute("data-view");
        stage.classList.remove("mode-split", "mode-publisher", "mode-subscriber");
        stage.classList.add(`mode-${view}`);
        buttons.forEach((b) => {
          const active = b === btn;
          b.classList.toggle("is-active", active);
          b.setAttribute("aria-selected", active ? "true" : "false");
        });
      });
    });
  }

  /* --------------------------------------------------------------------------
     PUBLISHER UI
     -------------------------------------------------------------------------- */
  const pubRoot = document.getElementById("publisher-root");
  const pubRefs = {};

  function mountPublisher() {
    if (!pubRoot) return;
    pubRoot.innerHTML = `
      <div class="pub-shell pub-compact">
        <div class="pub-hero">
          <div class="pub-hero-title-wrap">
            <h2 class="pub-title">
              <span class="pub-tx-led" id="pub-tx-led" aria-hidden="true"></span>
              数据发布端
            </h2>
            <p class="pub-desc">按测量时间逐条回放温湿压读数</p>
          </div>
          <div class="pub-hero-actions">
            <div class="pub-status-badge" id="pub-status-badge">
              <span class="dot" aria-hidden="true"></span>
              <span id="pub-status-short">就绪</span>
            </div>
            <button type="button" class="pub-btn-settings" id="pub-settings-btn" aria-haspopup="dialog">⚙ 设置</button>
          </div>
        </div>

        <section class="pub-panel pub-control-card" aria-label="回放控制">
          <div class="pub-field">
            <label>回放方式</label>
            <div class="pub-mode-group" id="pub-mode-group">
              ${DEFAULT_MODES.map((m) => `
                <button type="button" class="pub-mode-btn${m.value === "sample" ? " is-active" : ""}" data-mode="${m.value}">${esc(m.label)}</button>
              `).join("")}
            </div>
          </div>

          <div class="pub-field">
            <label for="pub-interval">发送间隔（秒）</label>
            <div class="pub-interval-row">
              <input class="pub-input tabular" id="pub-interval" type="number" min="0" step="0.05" value="0.5">
              <div class="pub-presets" id="pub-presets">
                ${INTERVAL_PRESETS.map((v) => `
                  <button type="button" class="pub-preset-btn${v === 0.5 ? " is-active" : ""}" data-preset="${v}">${v === 1 ? "1s" : `${v}s`}</button>
                `).join("")}
              </div>
            </div>
          </div>

          <div class="pub-controls-bar">
            <button type="button" class="pub-btn-primary" id="pub-start-btn">▶ 开始回放</button>
            <button type="button" class="pub-btn-stop" id="pub-stop-btn" disabled>■ 停止</button>
          </div>
        </section>

        <div class="pub-error-banner" id="pub-error" hidden></div>

        <section class="pub-deck" aria-label="发送进度与最新报文">
          <div class="pub-timeline-head">
            <div class="pub-progress-figure">
              <span class="pub-percent tabular" id="pub-percent">0.0%</span>
              <span class="pub-fraction tabular" id="pub-fraction">0 / 0</span>
            </div>
            <span class="pub-screen-status" id="pub-status-text">就绪</span>
          </div>

          <div class="pub-track-wrap" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" id="pub-progressbar">
            <div class="pub-track-fill" id="pub-track-fill"></div>
            <div class="pub-track-ticks" aria-hidden="true"></div>
          </div>

          <div class="pub-screen">
            <div class="pub-screen-top">
              <span class="pub-topic-chip" id="pub-latest-topic" data-sensor="">等待主题</span>
              <span class="pub-reading-ts" id="pub-latest-ts">—</span>
            </div>
            <div class="pub-reading-val tabular" id="pub-latest-val">—</div>
            <div class="pub-json-line" id="pub-latest-json">等待发送</div>
          </div>

          <div class="pub-inline-counts tabular" id="pub-inline-counts">
            <span>温度 <strong id="pub-ch-count-temperature">0</strong></span>
            <span class="pub-sep">·</span>
            <span>湿度 <strong id="pub-ch-count-humidity">0</strong></span>
            <span class="pub-sep">·</span>
            <span>气压 <strong id="pub-ch-count-pressure">0</strong></span>
          </div>

          <div class="pub-log-wrap" id="pub-log-wrap" hidden>
            <ul class="pub-log-list" id="pub-log-list"></ul>
          </div>
        </section>
      </div>

      <div class="obs-modal-backdrop" id="pub-settings-modal" hidden>
        <div class="obs-modal pub-modal" role="dialog" aria-modal="true" aria-labelledby="pub-settings-title">
          <div class="obs-modal-head">
            <h3 class="obs-modal-title" id="pub-settings-title">发布端设置</h3>
            <button type="button" class="obs-modal-close" id="pub-settings-close" aria-label="关闭设置">×</button>
          </div>
          <div class="obs-modal-body">
            <div class="pub-field">
              <label for="pub-data-dir">数据目录</label>
              <input class="pub-input mono" id="pub-data-dir" type="text" placeholder="data 目录路径">
              <div class="pub-file-badges" id="pub-file-badges"></div>
            </div>
            <div class="pub-field">
              <label for="pub-transport">传输通道</label>
              <select class="pub-select" id="pub-transport">
                <option value="auto">自动（连接失败时可能转本机总线）</option>
                <option value="local">本机联调总线</option>
                <option value="mqtt">外部 MQTT Broker</option>
              </select>
            </div>
            <div class="obs-modal-grid">
              <div class="pub-field">
                <label for="pub-host">Broker 地址</label>
                <input class="pub-input mono" id="pub-host" type="text" value="127.0.0.1">
              </div>
              <div class="pub-field">
                <label for="pub-port">端口</label>
                <input class="pub-input mono tabular" id="pub-port" type="number" min="1" max="65535" value="1883">
              </div>
            </div>
            <div class="obs-modal-auth">
              <div class="pub-field">
                <label for="pub-username">用户名（可选）</label>
                <input class="pub-input" id="pub-username" type="text" autocomplete="off">
              </div>
              <div class="pub-field">
                <label for="pub-password">密码（可选）</label>
                <input class="pub-input" id="pub-password" type="password" placeholder="本机 127.0.0.1:1883 留空自动认证" autocomplete="off">
              </div>
            </div>
            <div class="obs-modal-hint" id="pub-settings-hint" hidden></div>
            <div class="obs-modal-error" id="pub-settings-error" hidden></div>
          </div>
          <div class="obs-modal-foot">
            <button type="button" class="pub-btn-stop" id="pub-settings-cancel">取消</button>
            <button type="button" class="pub-btn-primary" id="pub-settings-save">保存</button>
          </div>
        </div>
      </div>
    `;

    pubRefs.txLed = document.getElementById("pub-tx-led");
    pubRefs.statusBadge = document.getElementById("pub-status-badge");
    pubRefs.statusShort = document.getElementById("pub-status-short");
    pubRefs.percent = document.getElementById("pub-percent");
    pubRefs.fraction = document.getElementById("pub-fraction");
    pubRefs.progressbar = document.getElementById("pub-progressbar");
    pubRefs.trackFill = document.getElementById("pub-track-fill");
    pubRefs.latestTopic = document.getElementById("pub-latest-topic");
    pubRefs.latestVal = document.getElementById("pub-latest-val");
    pubRefs.latestTs = document.getElementById("pub-latest-ts");
    pubRefs.latestJson = document.getElementById("pub-latest-json");
    pubRefs.statusText = document.getElementById("pub-status-text");
    pubRefs.error = document.getElementById("pub-error");
    pubRefs.fileBadges = document.getElementById("pub-file-badges");
    pubRefs.dataDir = document.getElementById("pub-data-dir");
    pubRefs.interval = document.getElementById("pub-interval");
    pubRefs.transport = document.getElementById("pub-transport");
    pubRefs.host = document.getElementById("pub-host");
    pubRefs.port = document.getElementById("pub-port");
    pubRefs.username = document.getElementById("pub-username");
    pubRefs.password = document.getElementById("pub-password");
    pubRefs.settingsBtn = document.getElementById("pub-settings-btn");
    pubRefs.settingsModal = document.getElementById("pub-settings-modal");
    pubRefs.settingsClose = document.getElementById("pub-settings-close");
    pubRefs.settingsCancel = document.getElementById("pub-settings-cancel");
    pubRefs.settingsSave = document.getElementById("pub-settings-save");
    pubRefs.settingsHint = document.getElementById("pub-settings-hint");
    pubRefs.settingsError = document.getElementById("pub-settings-error");
    pubRefs.startBtn = document.getElementById("pub-start-btn");
    pubRefs.stopBtn = document.getElementById("pub-stop-btn");
    pubRefs.logWrap = document.getElementById("pub-log-wrap");
    pubRefs.logList = document.getElementById("pub-log-list");
    pubRefs.modeBtns = Array.from(document.querySelectorAll(".pub-mode-btn"));
    pubRefs.presetBtns = Array.from(document.querySelectorAll(".pub-preset-btn"));

    pubRefs.modeBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        if (state.pub.running) return;
        state.pub.mode = btn.getAttribute("data-mode");
        pubRefs.modeBtns.forEach((b) => b.classList.toggle("is-active", b === btn));
      });
    });

    pubRefs.presetBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        if (state.pub.running) return;
        const val = btn.getAttribute("data-preset");
        pubRefs.interval.value = val;
        syncPresetButtons(val);
      });
    });

    pubRefs.interval.addEventListener("input", () => syncPresetButtons(pubRefs.interval.value));
    pubRefs.startBtn.addEventListener("click", handlePublisherStart);
    pubRefs.stopBtn.addEventListener("click", handlePublisherStop);
    pubRefs.settingsBtn.addEventListener("click", openPublisherSettings);
    pubRefs.settingsClose.addEventListener("click", closePublisherSettings);
    pubRefs.settingsCancel.addEventListener("click", closePublisherSettings);
    pubRefs.settingsSave.addEventListener("click", savePublisherSettings);
    pubRefs.settingsModal.addEventListener("click", (ev) => {
      if (ev.target === pubRefs.settingsModal) closePublisherSettings();
    });
  }

  function syncPresetButtons(val) {
    if (!pubRefs.presetBtns) return;
    const num = Number(val);
    pubRefs.presetBtns.forEach((btn) => {
      btn.classList.toggle("is-active", Number(btn.getAttribute("data-preset")) === num);
    });
  }

  function triggerTxPulse() {
    if (!pubRefs.txLed) return;
    pubRefs.txLed.classList.remove("is-pulse");
    void pubRefs.txLed.offsetWidth;
    pubRefs.txLed.classList.add("is-pulse");
  }

  function renderPublisherFiles() {
    if (!pubRefs.fileBadges) return;
    const files = state.meta.data_dir?.files || [];
    if (!files.length) {
      pubRefs.fileBadges.innerHTML = "";
      return;
    }
    pubRefs.fileBadges.innerHTML = files.map((f) => (
      `<span class="pub-file-badge ${f.exists ? "is-ok" : "is-missing"}">${f.exists ? "●" : "✕"} ${esc(f.filename)}</span>`
    )).join("");
  }

  function openPublisherSettings() {
    if (!pubRefs.settingsModal) return;
    pubRefs.dataDir.value = state.pubDataDir || state.pub.data_dir || state.meta.data_dir?.path || "./data";
    pubRefs.transport.value = state.pubConn.transport;
    pubRefs.host.value = state.pubConn.host;
    pubRefs.port.value = String(state.pubConn.port);
    pubRefs.username.value = state.pubConn.username;
    pubRefs.password.value = state.pubConn.password;
    pubRefs.settingsError.hidden = true;
    pubRefs.settingsError.textContent = "";
    const locked = Boolean(state.pub.running);
    [pubRefs.dataDir, pubRefs.transport, pubRefs.host, pubRefs.port, pubRefs.username, pubRefs.password, pubRefs.settingsSave]
      .forEach((el) => { el.disabled = locked; });
    pubRefs.settingsHint.hidden = !locked;
    pubRefs.settingsHint.textContent = locked ? "请先停止回放再修改设置" : "";
    renderPublisherFiles();
    pubRefs.settingsModal.hidden = false;
    if (!locked) pubRefs.host.focus();
  }

  function closePublisherSettings() {
    if (pubRefs.settingsModal) pubRefs.settingsModal.hidden = true;
  }

  function savePublisherSettings() {
    try {
      const next = validateConn({
        transport: pubRefs.transport.value,
        host: pubRefs.host.value,
        port: pubRefs.port.value,
        username: pubRefs.username.value,
        password: pubRefs.password.value,
      });
      const dirVal = pubRefs.dataDir.value.trim() || state.meta.data_dir?.path || "./data";
      state.pubConn = next;
      state.pubDataDir = dirVal;
      saveConn("iot_pub_conn", next);
      saveDataDir(dirVal);
      closePublisherSettings();
    } catch (err) {
      pubRefs.settingsError.hidden = false;
      pubRefs.settingsError.textContent = err.message;
    }
  }

  function renderPublisher() {
    if (!pubRoot) return;
    const p = state.pub;

    if (!state.pubFormInitialized) {
      pubRefs.interval.value = String(p.interval ?? 0.5);
      syncPresetButtons(pubRefs.interval.value);
      state.pubFormInitialized = true;
    }

    const statusMap = {
      idle: ["就绪", ""],
      preparing: ["读取中", "is-running"],
      running: ["发送中", "is-running"],
      stopping: ["停止中", "is-running"],
      completed: ["已完成", "is-completed"],
      stopped: ["已停止", ""],
      error: ["出错", "is-error"],
    };
    const [shortText, cls] = statusMap[p.status] || ["就绪", ""];
    pubRefs.statusBadge.className = `pub-status-badge ${cls}`.trim();
    pubRefs.statusShort.textContent = shortText;
    pubRefs.txLed.classList.toggle("is-running", p.running);

    const pct = Number(p.percent || 0);
    pubRefs.percent.textContent = `${pct.toFixed(1)}%`;
    pubRefs.fraction.textContent = `${p.sent || 0} / ${p.total || 0}`;
    pubRefs.trackFill.style.width = `${Math.max(0, Math.min(100, pct))}%`;
    pubRefs.trackFill.classList.toggle("is-done", p.status === "completed");
    pubRefs.progressbar.setAttribute("aria-valuenow", String(Math.round(pct)));
    pubRefs.statusText.textContent = p.status_text || shortText;

    pubRefs.error.hidden = !p.error;
    pubRefs.error.textContent = p.error || "";

    if (p.latest) {
      const l = p.latest;
      pubRefs.latestTopic.textContent = l.topic;
      pubRefs.latestTopic.setAttribute("data-sensor", l.sensor || "");
      pubRefs.latestVal.innerHTML = `${esc(l.value)}<span class="unit">${esc(l.unit)}</span>`;
      pubRefs.latestTs.textContent = l.display_time || l.timestamp;
      pubRefs.latestJson.innerHTML = formatJsonHighlight(l.payload);
    } else {
      pubRefs.latestTopic.textContent = "等待主题";
      pubRefs.latestTopic.setAttribute("data-sensor", "");
      pubRefs.latestVal.textContent = "—";
      pubRefs.latestTs.textContent = "—";
      pubRefs.latestJson.innerHTML = formatJsonHighlight(null);
    }

    DEFAULT_CHANNELS.forEach((ch) => {
      const countEl = document.getElementById(`pub-ch-count-${ch.key}`);
      if (countEl) countEl.textContent = String(p.counts?.[ch.key] || 0);
    });

    pubRefs.modeBtns.forEach((btn) => {
      btn.classList.toggle("is-active", btn.getAttribute("data-mode") === p.mode);
      btn.disabled = p.running;
    });
    pubRefs.presetBtns.forEach((btn) => { btn.disabled = p.running; });
    pubRefs.interval.disabled = p.running;
    pubRefs.startBtn.disabled = p.running;
    pubRefs.stopBtn.disabled = !p.running || p.status === "stopping";

    const recent = (p.recent || []).slice(0, MAX_RECENT);
    if (recent.length) {
      pubRefs.logWrap.hidden = false;
      pubRefs.logList.innerHTML = recent.map((item) => `
        <li class="pub-log-item">
          <span class="pub-log-idx tabular">#${item.index}</span>
          <span class="pub-log-topic" data-sensor="${esc(item.sensor)}">${esc(item.topic)}</span>
          <span class="pub-log-payload" title="${esc(item.payload)}">${esc(item.payload)}</span>
        </li>
      `).join("");
    } else {
      pubRefs.logWrap.hidden = true;
      pubRefs.logList.innerHTML = "";
    }

    renderPublisherFiles();
  }

  function applyPublisherState(next) {
    if (!next) return;
    const curRev = Number(state.pub?.rev || 0);
    const nextRev = Number(next.rev || 0);
    if (nextRev > 0 && curRev > 0 && nextRev < curRev) return;
    state.pub = next;
    renderPublisher();
  }

  async function handlePublisherStart() {
    const config = {
      data_dir: state.pubDataDir || state.pub.data_dir || state.meta.data_dir?.path || "./data",
      host: state.pubConn.host,
      port: Number(state.pubConn.port),
      interval: Number(pubRefs.interval.value),
      mode: state.pub.mode,
      transport: state.pubConn.transport,
      username: state.pubConn.username,
      password: state.pubConn.password,
    };

    if (state.offline) {
      runOfflineReplay(config);
      return;
    }

    try {
      state.pub.error = null;
      const res = await apiPost("/api/publisher/start", config);
      if (res.publisher) applyPublisherState(res.publisher);
    } catch (err) {
      state.pub.error = err.message;
      state.pub.status = "error";
      state.pub.status_text = "启动失败";
      renderPublisher();
    }
  }

  async function handlePublisherStop() {
    if (state.offline) {
      if (state.offlineTimer) {
        clearTimeout(state.offlineTimer);
        state.offlineTimer = null;
      }
      state.pub.running = false;
      state.pub.status = "stopped";
      state.pub.status_text = "已停止";
      renderPublisher();
      return;
    }
    try {
      const res = await apiPost("/api/publisher/stop");
      if (res.publisher) applyPublisherState(res.publisher);
    } catch (err) {
      state.pub.error = err.message;
      renderPublisher();
    }
  }

  function runOfflineReplay(config) {
    const items = config.mode === "temperature" ? OFFLINE_SAMPLES.slice(0, 1) : OFFLINE_SAMPLES;
    const total = items.length;
    const delayMs = Math.max(80, Math.min(3000, (Number(config.interval) || 0.5) * 1000));
    state.pub = {
      ...state.pub,
      running: true,
      status: "running",
      status_text: "离线演示发送中",
      sent: 0,
      total,
      percent: 0,
      latest: null,
      counts: { temperature: 0, humidity: 0, pressure: 0 },
      recent: [],
      error: null,
    };
    renderPublisher();

    let idx = 0;
    const sendNext = () => {
      if (!state.pub.running || idx >= total) {
        state.pub.running = false;
        state.pub.status = "completed";
        state.pub.status_text = "已完成";
        renderPublisher();
        return;
      }
      const sample = items[idx];
      idx += 1;
      const payload = JSON.stringify({ [sample.timestamp]: sample.value });
      const entry = {
        index: idx,
        total,
        topic: sample.topic,
        sensor: sample.sensor,
        label: sample.label,
        timestamp: sample.timestamp,
        display_time: sample.timestamp.replace("T", " "),
        value: Number(sample.value),
        unit: sample.unit,
        payload,
      };
      state.pub.sent = idx;
      state.pub.percent = Number(((idx / total) * 100).toFixed(1));
      state.pub.latest = entry;
      state.pub.counts[sample.sensor] = (state.pub.counts[sample.sensor] || 0) + 1;
      state.pub.recent.unshift(entry);
      renderPublisher();
      triggerTxPulse();

      deliverOfflineReading(entry);
      if (busChannel) busChannel.postMessage({ type: "reading", entry });

      if (idx < total) {
        state.offlineTimer = setTimeout(sendNext, delayMs);
      } else {
        state.pub.running = false;
        state.pub.status = "completed";
        state.pub.status_text = "已完成";
        renderPublisher();
      }
    };
    sendNext();
  }

  /* --------------------------------------------------------------------------
     SUBSCRIBER UI
     -------------------------------------------------------------------------- */
  const subRoot = document.getElementById("subscriber-root");
  const subRefs = {};

  function mountSubscriber() {
    if (!subRoot) return;
    subRoot.innerHTML = `
      <div class="sub-shell sub-compact" id="sub-shell" data-channel="temperature">
        <div class="sub-hero">
          <div>
            <h2 class="sub-title">实时订阅端</h2>
            <p class="sub-desc">单主题监听，切换自动退订旧通道</p>
          </div>
          <div class="sub-hero-actions">
            <div class="sub-status-pill" id="sub-status-pill">
              <span class="dot" aria-hidden="true"></span>
              <span id="sub-status-text">未连接</span>
            </div>
            <button type="button" class="sub-btn-connect" id="sub-conn-btn">连接</button>
            <button type="button" class="sub-btn-settings" id="sub-settings-btn" aria-haspopup="dialog">⚙ 设置</button>
          </div>
        </div>

        <div class="sub-error-banner" id="sub-error" hidden></div>

        <div class="sub-tuner" role="radiogroup" aria-label="选择订阅主题">
          ${DEFAULT_CHANNELS.map((ch) => `
            <button type="button" class="sub-band-btn${ch.key === "temperature" ? " is-active" : ""}" data-sensor="${ch.key}" role="radio" aria-checked="${ch.key === "temperature" ? "true" : "false"}">
              <span class="sub-band-top">
                <span class="sub-band-dot" aria-hidden="true"></span>
                <span class="sub-band-name">${esc(ch.label)}</span>
                <span class="sub-band-unit">${esc(ch.unit)}</span>
              </span>
              <span class="sub-band-topic">${esc(ch.topic)}</span>
            </button>
          `).join("")}
        </div>

        <section class="sub-instrument" aria-label="实时读数与近期趋势">
          <div class="sub-readout">
            <div class="sub-readout-label">
              <span id="sub-readout-title">当前温度</span>
              <span class="mono" style="font-size:10.5px;opacity:0.7" id="sub-readout-topic">iot/temperature</span>
            </div>
            <div class="sub-readout-value tabular" id="sub-readout-val">—</div>
            <div class="sub-readout-time" id="sub-readout-time">等待数据</div>
            <div class="sub-inline-stats tabular" id="sub-inline-stats">共 0 条 · 最低 — · 最高 —</div>
          </div>

          <div class="sub-chart-wrap">
            <div class="sub-chart-head">
              <span class="sub-chart-title">近期趋势</span>
              <span class="sub-chart-hover" id="sub-chart-hover"></span>
            </div>
            <div class="sub-chart-box" id="sub-chart-box">
              <svg class="sub-chart-svg" id="sub-chart-svg" viewBox="0 0 560 156" preserveAspectRatio="none" role="img" aria-label="近期趋势折线图"></svg>
            </div>
          </div>
        </section>

        <section class="sub-table-card" aria-label="消息列表">
          <div class="sub-table-head">
            <div>
              <span class="sub-table-title">消息列表</span>
              <span class="sub-table-sub tabular" id="sub-table-count">0 条</span>
            </div>
            <div class="sub-table-actions">
              <button type="button" class="sub-btn-ghost" id="sub-export-btn" disabled>导出</button>
              <button type="button" class="sub-btn-ghost" id="sub-clear-btn">清空</button>
            </div>
          </div>
          <div class="sub-table-scroll">
            <table class="sub-table">
              <thead>
                <tr>
                  <th class="col-seq">#</th>
                  <th>测量时间</th>
                  <th>主题</th>
                  <th class="col-num">数值</th>
                  <th>单位</th>
                </tr>
              </thead>
              <tbody id="sub-table-body">
                <tr class="sub-empty-row"><td colspan="5">暂无消息</td></tr>
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <div class="obs-modal-backdrop" id="sub-settings-modal" hidden>
        <div class="obs-modal sub-modal" role="dialog" aria-modal="true" aria-labelledby="sub-settings-title">
          <div class="obs-modal-head">
            <h3 class="obs-modal-title" id="sub-settings-title">订阅端设置</h3>
            <button type="button" class="obs-modal-close" id="sub-settings-close" aria-label="关闭设置">×</button>
          </div>
          <div class="obs-modal-body">
            <div class="sub-field">
              <label for="sub-transport">传输通道</label>
              <select class="sub-select" id="sub-transport">
                <option value="auto">自动（连接失败时可能转本机总线）</option>
                <option value="local">本机联调总线</option>
                <option value="mqtt">外部 MQTT Broker</option>
              </select>
            </div>
            <div class="obs-modal-grid">
              <div class="sub-field">
                <label for="sub-host">Broker 地址</label>
                <input class="sub-input mono" id="sub-host" type="text" value="127.0.0.1">
              </div>
              <div class="sub-field">
                <label for="sub-port">端口</label>
                <input class="sub-input mono tabular" id="sub-port" type="number" min="1" max="65535" value="1883">
              </div>
            </div>
            <div class="obs-modal-auth">
              <div class="sub-field">
                <label for="sub-username">用户名（可选）</label>
                <input class="sub-input" id="sub-username" type="text" autocomplete="off">
              </div>
              <div class="sub-field">
                <label for="sub-password">密码（可选）</label>
                <input class="sub-input" id="sub-password" type="password" placeholder="本机 127.0.0.1:1883 留空自动认证" autocomplete="off">
              </div>
            </div>
            <small>地址、端口和用户名保存在当前浏览器，密码仅本次使用。</small>
            <div class="obs-modal-error" role="status" id="sub-settings-error" hidden></div>
          </div>
          <div class="obs-modal-foot">
            <button type="button" class="sub-btn-ghost" id="sub-settings-test">测试连接</button>
            <button type="button" class="sub-btn-ghost" id="sub-settings-cancel">取消</button>
            <button type="button" class="sub-btn-connect" id="sub-settings-save">保存</button>
          </div>
        </div>
      </div>
    `;

    subRefs.shell = document.getElementById("sub-shell");
    subRefs.statusPill = document.getElementById("sub-status-pill");
    subRefs.statusText = document.getElementById("sub-status-text");
    subRefs.transport = document.getElementById("sub-transport");
    subRefs.host = document.getElementById("sub-host");
    subRefs.port = document.getElementById("sub-port");
    subRefs.username = document.getElementById("sub-username");
    subRefs.password = document.getElementById("sub-password");
    subRefs.connBtn = document.getElementById("sub-conn-btn");
    subRefs.settingsBtn = document.getElementById("sub-settings-btn");
    subRefs.settingsModal = document.getElementById("sub-settings-modal");
    subRefs.settingsClose = document.getElementById("sub-settings-close");
    subRefs.settingsCancel = document.getElementById("sub-settings-cancel");
    subRefs.settingsSave = document.getElementById("sub-settings-save");
    subRefs.test = document.getElementById("sub-settings-test");
    subRefs.test.addEventListener("click", testSubscriberSettings);
    subRefs.settingsModal.addEventListener("input", resetSubscriberTest);
    subRefs.settingsError = document.getElementById("sub-settings-error");
    subRefs.error = document.getElementById("sub-error");
    subRefs.bandBtns = Array.from(document.querySelectorAll(".sub-band-btn"));
    subRefs.readoutTitle = document.getElementById("sub-readout-title");
    subRefs.readoutTopic = document.getElementById("sub-readout-topic");
    subRefs.readoutVal = document.getElementById("sub-readout-val");
    subRefs.readoutTime = document.getElementById("sub-readout-time");
    subRefs.inlineStats = document.getElementById("sub-inline-stats");
    subRefs.chartSvg = document.getElementById("sub-chart-svg");
    subRefs.chartHover = document.getElementById("sub-chart-hover");
    subRefs.tableCount = document.getElementById("sub-table-count");
    subRefs.tableBody = document.getElementById("sub-table-body");
    subRefs.exportBtn = document.getElementById("sub-export-btn");
    subRefs.clearBtn = document.getElementById("sub-clear-btn");

    subRefs.connBtn.addEventListener("click", handleSubscriberToggle);
    subRefs.settingsBtn.addEventListener("click", openSubscriberSettings);
    subRefs.settingsClose.addEventListener("click", closeSubscriberSettings);
    subRefs.settingsCancel.addEventListener("click", closeSubscriberSettings);
    subRefs.settingsSave.addEventListener("click", saveSubscriberSettings);
    subRefs.settingsModal.addEventListener("click", (ev) => {
      if (ev.target === subRefs.settingsModal) closeSubscriberSettings();
    });
    subRefs.bandBtns.forEach((btn) => {
      btn.addEventListener("click", () => handleSubscriberSwitch(btn.getAttribute("data-sensor")));
    });
    subRefs.clearBtn.addEventListener("click", handleSubscriberClear);
    subRefs.exportBtn.addEventListener("click", handleSubscriberExport);

    subRefs.chartSvg.addEventListener("mousemove", handleChartHover);
    subRefs.chartSvg.addEventListener("mouseleave", () => {
      state.chartHoverIndex = null;
      subRefs.chartHover.textContent = "";
      renderStripChart();
    });
  }

  function renderStripChart() {
    if (!subRefs.chartSvg) return;
    const svg = subRefs.chartSvg;
    const series = state.sub.series || [];
    const ch = channelByKey(state.sub.sensor);
    const W = 560;
    const H = 156;
    const padL = 42;
    const padR = 14;
    const padT = 14;
    const padB = 24;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    if (!series.length) {
      state.chartCoords = [];
      let grid = "";
      for (let i = 0; i <= 4; i++) {
        const y = padT + (plotH * i) / 4;
        grid += `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#dbe6ef" stroke-width="1" stroke-dasharray="3 4"/>`;
      }
      for (let i = 0; i <= 6; i++) {
        const x = padL + (plotW * i) / 6;
        grid += `<line x1="${x}" y1="${padT}" x2="${x}" y2="${H - padB}" stroke="#e7eff6" stroke-width="1"/>`;
      }
      svg.innerHTML = `
        ${grid}
        <rect x="${padL}" y="${padT}" width="${plotW}" height="${plotH}" fill="none" stroke="#cbd8e4" stroke-width="1"/>
        <text x="${padL + plotW / 2}" y="${padT + plotH / 2 + 4}" text-anchor="middle" fill="#7c93a8" font-size="12.5" font-weight="600">暂无数据</text>
      `;
      return;
    }

    const vals = series.map((p) => Number(p.value));
    const minRaw = Math.min(...vals);
    const maxRaw = Math.max(...vals);
    const span = maxRaw - minRaw;
    const margin = span > 0 ? span * 0.16 : Math.max(Math.abs(maxRaw) * 0.05, 1);
    const yMin = minRaw - margin;
    const yMax = maxRaw + margin;
    const yRange = yMax - yMin || 1;

    const coords = series.map((p, idx) => {
      const x = series.length === 1 ? padL + plotW / 2 : padL + (plotW * idx) / (series.length - 1);
      const y = padT + plotH - ((Number(p.value) - yMin) / yRange) * plotH;
      return { x, y, point: p };
    });
    state.chartCoords = coords;

    const gridLines = [0, 0.25, 0.5, 0.75, 1].map((t) => {
      const y = padT + plotH * t;
      const tickVal = yMax - yRange * t;
      return `
        <line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="#dce7f0" stroke-width="1" />
        <text x="${padL - 7}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="#647c93" font-size="10.5" font-family="Cascadia Mono, Consolas, monospace">${tickVal.toFixed(span < 5 ? 1 : 0)}</text>
      `;
    }).join("");

    const linePath = coords.map((c, i) => `${i === 0 ? "M" : "L"}${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ");
    const areaPath = series.length > 1
      ? `${linePath} L${coords[coords.length - 1].x.toFixed(1)},${padT + plotH} L${coords[0].x.toFixed(1)},${padT + plotH} Z`
      : "";

    const dots = coords.length <= 36
      ? coords.map((c, i) => `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="${i === coords.length - 1 ? 4 : 2.5}" fill="${i === coords.length - 1 ? "#ffffff" : ch.color}" stroke="${ch.color}" stroke-width="${i === coords.length - 1 ? 2.2 : 0}"/>`).join("")
      : `<circle cx="${coords[coords.length - 1].x.toFixed(1)}" cy="${coords[coords.length - 1].y.toFixed(1)}" r="4.2" fill="#ffffff" stroke="${ch.color}" stroke-width="2.4"/>`;

    const firstTime = series[0].display_time.slice(5, 16);
    const lastTime = series[series.length - 1].display_time.slice(5, 16);

    let hoverMarkup = "";
    if (state.chartHoverIndex !== null && coords[state.chartHoverIndex]) {
      const hc = coords[state.chartHoverIndex];
      hoverMarkup = `
        <line x1="${hc.x.toFixed(1)}" y1="${padT}" x2="${hc.x.toFixed(1)}" y2="${padT + plotH}" stroke="${ch.color}" stroke-width="1" stroke-dasharray="3 3" stroke-opacity="0.7"/>
        <circle cx="${hc.x.toFixed(1)}" cy="${hc.y.toFixed(1)}" r="5" fill="${ch.color}" stroke="#ffffff" stroke-width="2"/>
      `;
    }

    svg.innerHTML = `
      <defs>
        <linearGradient id="stripGrad-${ch.key}" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="${ch.color}" stop-opacity="0.24"/>
          <stop offset="100%" stop-color="${ch.color}" stop-opacity="0.02"/>
        </linearGradient>
      </defs>
      ${gridLines}
      ${areaPath ? `<path d="${areaPath}" fill="url(#stripGrad-${ch.key})"/>` : ""}
      ${series.length > 1 ? `<path d="${linePath}" fill="none" stroke="${ch.color}" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>` : ""}
      ${dots}
      ${hoverMarkup}
      <text x="${padL}" y="${H - 6}" fill="#647c93" font-size="10.5" font-family="Cascadia Mono, Consolas, monospace">${esc(firstTime)}</text>
      <text x="${W - padR}" y="${H - 6}" text-anchor="end" fill="#647c93" font-size="10.5" font-family="Cascadia Mono, Consolas, monospace">${esc(lastTime)}</text>
    `;
  }

  function handleChartHover(ev) {
    if (!state.chartCoords.length) return;
    const rect = subRefs.chartSvg.getBoundingClientRect();
    const relX = ((ev.clientX - rect.left) / rect.width) * 560;
    let best = 0;
    let bestDist = Infinity;
    state.chartCoords.forEach((c, i) => {
      const dist = Math.abs(c.x - relX);
      if (dist < bestDist) {
        bestDist = dist;
        best = i;
      }
    });
    if (best !== state.chartHoverIndex) {
      state.chartHoverIndex = best;
      const p = state.chartCoords[best].point;
      subRefs.chartHover.textContent = `${p.display_time} · ${p.value} ${p.unit}`;
      renderStripChart();
    }
  }

  function renderSubscriber(highlightNewest) {
    if (!subRoot) return;
    const s = state.sub;
    const ch = channelByKey(s.sensor);

    subRefs.shell.setAttribute("data-channel", s.sensor);
    subRefs.bandBtns.forEach((btn) => {
      const active = btn.getAttribute("data-sensor") === s.sensor;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-checked", active ? "true" : "false");
    });

    const pillCls =
      s.state === "connected" ? "is-connected" :
      s.state === "connecting" || s.state === "reconnecting" ? "is-connecting" :
      s.state === "error" ? "is-error" : "";
    subRefs.statusPill.className = `sub-status-pill ${pillCls}`.trim();
    subRefs.statusText.textContent = s.status_text || "未连接";

    subRefs.connBtn.textContent = s.connected ? "断开" : "连接";
    subRefs.connBtn.classList.toggle("is-connected", s.connected);

    subRefs.error.hidden = !s.error;
    subRefs.error.textContent = s.error || "";

    subRefs.readoutTitle.textContent = `当前${ch.label}`;
    subRefs.readoutTopic.textContent = ch.topic;

    if (s.latest) {
      subRefs.readoutVal.innerHTML = `${esc(s.latest.value)}<span class="unit">${esc(ch.unit)}</span>`;
      subRefs.readoutTime.textContent = s.latest.display_time;
    } else {
      subRefs.readoutVal.textContent = "—";
      subRefs.readoutTime.textContent = "等待数据";
    }

    const minText = s.stats?.min !== null && s.stats?.min !== undefined ? `${formatNumber(s.stats.min)}` : "—";
    const maxText = s.stats?.max !== null && s.stats?.max !== undefined ? `${formatNumber(s.stats.max)}` : "—";
    subRefs.inlineStats.textContent = `共 ${s.count || 0} 条 · 最低 ${minText} · 最高 ${maxText}`;

    const rows = s.messages || [];
    subRefs.tableCount.textContent = s.count > MAX_MESSAGES
      ? `${s.count} 条（最近 ${MAX_MESSAGES} 条）`
      : `${s.count || 0} 条`;
    subRefs.exportBtn.disabled = rows.length === 0;

    if (!rows.length) {
      subRefs.tableBody.innerHTML = '<tr class="sub-empty-row"><td colspan="5">暂无消息</td></tr>';
    } else {
      const displayRows = rows.slice(0, 200);
      subRefs.tableBody.innerHTML = displayRows.map((r, i) => `
        <tr class="${highlightNewest && i === 0 ? "is-new" : ""}">
          <td class="col-seq">#${esc(r.seq)}</td>
          <td class="mono tabular">${esc(r.display_time)}</td>
          <td class="mono">${esc(r.topic)}</td>
          <td class="col-num tabular">${esc(r.value)}</td>
          <td class="col-unit">${esc(r.unit)}</td>
        </tr>
      `).join("");
    }

    renderStripChart();
  }

  function openSubscriberSettings() {
    if (!subRefs.settingsModal) return;
    subRefs.transport.value = state.subConn.transport;
    subRefs.host.value = state.subConn.host;
    subRefs.port.value = String(state.subConn.port);
    subRefs.username.value = state.subConn.username;
    subRefs.password.value = state.subConn.password;
    resetSubscriberTest();
    subRefs.settingsModal.hidden = false;
    subRefs.host.focus();
  }

  function closeSubscriberSettings() {
    resetSubscriberTest();
    if (subRefs.settingsModal) subRefs.settingsModal.hidden = true;
  }

  let testVersion = 0;
  function resetSubscriberTest() {
    testVersion++;
    subRefs.settingsError.hidden = true;
    subRefs.test.disabled = subRefs.transport.value === "local";
    subRefs.test.textContent = "测试连接";
  }

  function subscriberDraft() {
    const cfg = validateConn({
      transport: subRefs.transport.value, host: subRefs.host.value,
      port: subRefs.port.value, username: subRefs.username.value, password: subRefs.password.value,
    });
    if (/[\s/@?#]/.test(cfg.host) || cfg.host.split(":").length === 2) {
      throw new Error("请单独填写 Broker 主机名或 IP 地址");
    }
    return cfg;
  }

  function settingsMessage(text, ok = false) {
    subRefs.settingsError.hidden = false;
    subRefs.settingsError.classList.toggle("is-success", ok);
    subRefs.settingsError.textContent = text;
  }

  async function testSubscriberSettings() {
    const version = ++testVersion;
    subRefs.test.disabled = true;
    subRefs.test.textContent = "测试中…";
    subRefs.settingsError.hidden = true;
    try {
      const cfg = subscriberDraft();
      const result = await apiPost("/api/subscriber/test", cfg);
      if (!result.connected) throw new Error("未确认 MQTT 连接");
      if (version === testVersion) settingsMessage(`MQTT 连接成功 · ${cfg.host}:${cfg.port}`, true);
    } catch (err) {
      if (version === testVersion) settingsMessage(err instanceof TypeError ? "无法访问网页后端" : err.message);
    } finally {
      if (version === testVersion) {
        subRefs.test.disabled = false;
        subRefs.test.textContent = "测试连接";
      }
    }
  }

  async function saveSubscriberSettings() {
    try {
      const prev = state.subConn;
      const next = subscriberDraft();
      const changed =
        prev.transport !== next.transport ||
        prev.host !== next.host ||
        prev.port !== next.port ||
        prev.username !== next.username ||
        prev.password !== next.password;
      if (!saveConn("iot_sub_conn", next)) throw new Error("保存失败，请允许浏览器使用本地存储");
      state.subConn = next;
      subRefs.settingsSave.disabled = true;
      if (state.sub.connected && changed && !state.offline) {
        const res = await apiPost("/api/subscriber/connect", {
          host: next.host,
          port: next.port,
          username: next.username,
          password: next.password,
          transport: next.transport,
          sensor: state.sub.sensor,
        });
        if (res.subscriber) state.sub = res.subscriber;
      }
      closeSubscriberSettings();
      subRefs.settingsBtn.textContent = "✓ 已保存";
      setTimeout(() => { subRefs.settingsBtn.textContent = "⚙ 设置"; }, 1800);
      renderSubscriber(false);
    } catch (err) {
      settingsMessage(err.message);
    } finally {
      subRefs.settingsSave.disabled = false;
    }
  }

  async function handleSubscriberToggle() {
    if (state.offline) {
      if (state.sub.connected) {
        state.sub.connected = false;
        state.sub.state = "disconnected";
        state.sub.status_text = "已断开";
      } else {
        state.sub.connected = true;
        state.sub.state = "connected";
        state.sub.status_text = `已订阅 ${state.sub.topic}`;
      }
      renderSubscriber(false);
      return;
    }

    try {
      state.sub.error = null;
      if (state.sub.connected) {
        const res = await apiPost("/api/subscriber/disconnect");
        if (res.subscriber) state.sub = res.subscriber;
      } else {
        const res = await apiPost("/api/subscriber/connect", {
          host: state.subConn.host,
          port: Number(state.subConn.port),
          username: state.subConn.username,
          password: state.subConn.password,
          transport: state.subConn.transport,
          sensor: state.sub.sensor,
        });
        if (res.subscriber) state.sub = res.subscriber;
      }
      renderSubscriber(false);
    } catch (err) {
      state.sub.error = err.message;
      renderSubscriber(false);
    }
  }

  async function handleSubscriberSwitch(sensor) {
    if (state.offline) {
      const ch = channelByKey(sensor);
      state.sub.sensor = ch.key;
      state.sub.label = ch.label;
      state.sub.topic = ch.topic;
      state.sub.unit = ch.unit;
      clearOfflineSubData();
      if (state.sub.connected) state.sub.status_text = `已订阅 ${ch.topic}`;
      renderSubscriber(false);
      return;
    }

    try {
      state.sub.error = null;
      const res = await apiPost("/api/subscriber/switch", { sensor });
      if (res.subscriber) {
        state.sub = res.subscriber;
        state.chartHoverIndex = null;
        renderSubscriber(false);
      }
    } catch (err) {
      state.sub.error = err.message;
      renderSubscriber(false);
    }
  }

  async function handleSubscriberClear() {
    if (state.offline) {
      clearOfflineSubData();
      renderSubscriber(false);
      return;
    }
    try {
      const res = await apiPost("/api/subscriber/clear");
      if (res.subscriber) {
        state.sub = res.subscriber;
        state.chartHoverIndex = null;
        renderSubscriber(false);
      }
    } catch (err) {
      state.sub.error = err.message;
      renderSubscriber(false);
    }
  }

  function clearOfflineSubData() {
    state.sub.count = 0;
    state.sub.latest = null;
    state.sub.stats = { min: null, max: null, avg: null };
    state.sub.messages = [];
    state.sub.series = [];
    state.offlineSum = 0;
    state.chartHoverIndex = null;
  }

  function deliverOfflineReading(entry) {
    if (!state.sub.connected || entry.topic !== state.sub.topic) return;
    state.sub.count += 1;
    const val = Number(entry.value);
    state.offlineSum += val;
    const prevMin = state.sub.stats.min;
    const prevMax = state.sub.stats.max;
    state.sub.stats = {
      min: prevMin === null ? val : Math.min(prevMin, val),
      max: prevMax === null ? val : Math.max(prevMax, val),
      avg: Number((state.offlineSum / state.sub.count).toFixed(2)),
    };
    const item = {
      seq: state.sub.count,
      timestamp: entry.timestamp,
      display_time: entry.display_time,
      topic: entry.topic,
      sensor: entry.sensor,
      label: entry.label,
      value: val,
      unit: entry.unit,
    };
    state.sub.latest = item;
    state.sub.messages.unshift(item);
    if (state.sub.messages.length > MAX_MESSAGES) state.sub.messages.length = MAX_MESSAGES;
    state.sub.series.push({
      seq: item.seq,
      display_time: item.display_time,
      value: val,
      unit: item.unit,
    });
    if (state.sub.series.length > MAX_SERIES) state.sub.series.shift();
    renderSubscriber(true);
  }

  function handleSubscriberExport() {
    const rows = state.sub.messages || [];
    if (!rows.length) return;
    const header = ["序号", "测量时间", "主题", "数值", "单位"];
    const lines = [header.join(",")].concat(
      rows.map((r) => [r.seq, `"${r.display_time}"`, `"${r.topic}"`, r.value, `"${r.unit}"`].join(","))
    );
    const blob = new Blob(["\uFEFF" + lines.join("\r\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `subscriber-${state.sub.sensor}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  /* --------------------------------------------------------------------------
     SSE Connection & Fallback
     -------------------------------------------------------------------------- */
  function startSSE() {
    if (!isHttp) {
      setConnPill("fallback", "离线模式");
      showOfflineBanner("当前为离线文件模式，仅支持 3 条样例演示。");
      if (busChannel) {
        busChannel.onmessage = (ev) => {
          if (ev.data?.type === "reading") deliverOfflineReading(ev.data.entry);
        };
      }
      renderPublisher();
      renderSubscriber(false);
      return;
    }

    const source = new EventSource("/api/events");

    source.onopen = () => {
      state.offline = false;
      setConnPill("live", "已连接");
      showOfflineBanner("");
    };

    source.onerror = () => {
      setConnPill("fallback", "重连中…");
    };

    source.addEventListener("snapshot", (ev) => {
      const data = JSON.parse(ev.data);
      if (data.meta) state.meta = data.meta;
      if (data.publisher) state.pub = data.publisher;
      if (data.subscriber) state.sub = data.subscriber;
      renderPublisher();
      renderSubscriber(false);
    });

    source.addEventListener("publisher_state", (ev) => {
      applyPublisherState(JSON.parse(ev.data));
    });

    source.addEventListener("publisher_reading", (ev) => {
      const d = JSON.parse(ev.data);
      if (!d.entry) return;
      state.pub.latest = d.entry;
      state.pub.sent = d.sent;
      state.pub.total = d.total;
      state.pub.percent = d.percent;
      state.pub.elapsed = d.elapsed;
      state.pub.counts = d.counts || state.pub.counts;
      state.pub.status_text = d.status_text || state.pub.status_text;
      state.pub.recent = [d.entry, ...(state.pub.recent || [])].slice(0, MAX_RECENT);
      renderPublisher();
      triggerTxPulse();
    });

    source.addEventListener("subscriber_state", (ev) => {
      state.sub = JSON.parse(ev.data);
      state.chartHoverIndex = null;
      renderSubscriber(false);
    });

    source.addEventListener("subscriber_reading", (ev) => {
      const d = JSON.parse(ev.data);
      if (!d.item || d.topic !== state.sub.topic) return;
      state.sub.count = d.count;
      state.sub.stats = d.stats;
      state.sub.latest = d.item;
      state.sub.messages = [d.item, ...(state.sub.messages || [])].slice(0, MAX_MESSAGES);
      state.sub.series = [...(state.sub.series || []), {
        seq: d.item.seq,
        display_time: d.item.display_time,
        value: d.item.value,
        unit: d.item.unit,
      }].slice(-MAX_SERIES);
      renderSubscriber(true);
    });
  }

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      if (pubRefs.settingsModal && !pubRefs.settingsModal.hidden) closePublisherSettings();
      if (subRefs.settingsModal && !subRefs.settingsModal.hidden) closeSubscriberSettings();
    }
  });

  initPortalSwitcher();
  mountPublisher();
  mountSubscriber();
  renderPublisher();
  renderSubscriber(false);
  startSSE();
})();
