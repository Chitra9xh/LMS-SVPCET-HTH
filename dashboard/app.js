"use strict";

function initTheme() {
  const toggle = document.querySelector("#theme");
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  let preference;
  try {
    const saved = localStorage.getItem("lms-theme");
    if (saved === "dark" || saved === "light") preference = saved;
  } catch {
    // Storage can be blocked by browser privacy settings.
  }

  function applyTheme() {
    const theme = preference ?? (system.matches ? "dark" : "light");
    document.documentElement.dataset.theme = theme;
    toggle.setAttribute("aria-pressed", theme === "dark");
    toggle.title = theme === "dark" ? "Switch to light mode" : "Switch to dark mode";
  }

  applyTheme();
  toggle.hidden = false;
  system.addEventListener("change", applyTheme);
  toggle.addEventListener("click", () => {
    preference = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    applyTheme();
    try {
      localStorage.setItem("lms-theme", preference);
    } catch {
      // The choice still works for this page.
    }
  });
}

initTheme();

const types = {
  livestock: { kind: "band", label: "Smart band", unit: "band", icon: "cow" },
  environment: { kind: "barn", label: "Barn station", unit: "station", icon: "leaf" },
  rover: { kind: "rover", label: "Rover", unit: "rover", icon: "robot" },
};
const deviceTypes = Object.values(types);
const measurements = {
  band: [
    { field: "heart_rate_bpm", label: "Heart rate", unit: "bpm", icon: "heart" },
    { field: "spo2_pct", label: "SpO₂", unit: "%", icon: "drop" },
    { field: "contact_temp_c", label: "Contact temperature", unit: "°C", icon: "temperature" },
    { field: "activity", label: "Activity", unit: "g", icon: "activity" },
  ],
  barn: [
    { field: "temperature_c", label: "Air temperature", unit: "°C", icon: "temperature" },
    { field: "humidity_pct", label: "Humidity", unit: "%", icon: "drop" },
    { field: "pressure_hpa", label: "Pressure", unit: "hPa", icon: "pressure" },
    { field: "roll_deg", label: "Roll", unit: "°", icon: "tilt" },
    { field: "pitch_deg", label: "Pitch", unit: "°", icon: "tilt" },
  ],
};

const links = document.querySelectorAll(".brand, nav a");
const pageTitles = {
  overview: "Farm overview",
  livestock: "Herd",
  environment: "Barn environment",
  alerts: "Alerts",
  rover: "Rover",
};
const landing = document.querySelector("#landing");
const dashboard = document.querySelector("#dashboard");
const content = document.querySelector("#content");
const menu = document.querySelector("#menu");
const bar = document.querySelector(".bar");
const summary = document.querySelector("#summary");
const registry = document.querySelector("#registry");
const message = document.querySelector("#message");
const refresh = document.querySelector("#refresh");
const updated = document.querySelector("#updated");
const warning = document.querySelector("#warning");
const filters = document.querySelectorAll("#sources button");
const clock = new Intl.DateTimeFormat(undefined, { timeStyle: "medium", hourCycle: "h23" });
const lastSeen = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "medium", hourCycle: "h23" });

const readings = document.querySelector("#readings");
const sensor = document.querySelector("#sensor");
const metrics = document.querySelector("#metrics");
const period = document.querySelector("#period");
const plot = document.querySelector("#plot");
const roverPanel = document.querySelector("#rover-panel");
const roverPicker = document.querySelector("#rover-picker");
const number = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 });
const historyLimit = 500;
const alertPanel = document.querySelector("#alerts-panel");
const alertDevice = document.querySelector("#alert-device");
const alertButtons = document.querySelectorAll("#alert-states button");
const alertTypes = {
  elevated_contact_temp: ["Elevated contact temperature", "temperature"],
  unusual_heart_rate: ["Unusual heart rate", "heart"],
  low_activity: ["Low activity", "activity"],
  high_activity: ["High activity", "activity"],
  device_offline: ["Device offline", "bell"],
  heat_stress: ["Barn heat stress", "temperature"],
};
let alertState = "active";
let activeAlerts = null;
let filteredAlerts = null;
let alertFailed = false;

let devices = null;
let latest = [];
let busy = false;
let selectedDevice;
let roverDevice = null;
let roverReport = null;
let roverFailed = false;
let metric;
let historyKey;
let series = null;
let historyFailed = false;
let inspectedTime = null;
let source = "all";
let stale = false;

function showSource(container, device) {
  const origin = container.querySelector(".source");
  origin.textContent = device.source === "hardware" ? "Hardware" : "Simulation";
  origin.classList.toggle("simulation", device.source === "simulation");
}

function showIdentity(container, device) {
  showSource(container, device);
  const status = container.querySelector(".status");
  status.textContent = stale || device.online === null ? "Unknown" : device.online ? "Online" : "Offline";
  status.classList.toggle("online", !stale && device.online);
}

function deviceRow(device) {
  const row = document.querySelector("#device").content.cloneNode(true);
  const type = deviceTypes.find(item => item.kind === device.kind);
  row.querySelector("use").setAttribute("href", "#" + type.icon);
  row.querySelector("th span").textContent = device.device_id;
  row.querySelector("td").textContent = type.label;
  showIdentity(row, device);

  const time = row.querySelector("time");
  time.dateTime = device.last_seen_at;
  time.textContent = lastSeen.format(new Date(device.last_seen_at));
  return row;
}

function render() {
  const current = [...links].find(link => link.hash === location.hash) || links[0];
  const view = current.hash.slice(1);
  for (const link of links) {
    if (link === current) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }

  landing.hidden = view !== "home";
  dashboard.hidden = !landing.hidden;
  const title = pageTitles[view];
  dashboard.querySelector("h1").textContent = title || "";
  document.title = title ? title + " · Livestock Monitor" : "Livestock Monitoring System";
  summary.hidden = view !== "overview";
  alertPanel.hidden = view !== "alerts";
  registry.hidden = dashboard.hidden || !alertPanel.hidden;
  warning.hidden = !stale || registry.hidden;
  renderReadings(types[view]);
  renderRover(view === "rover");
  renderAlerts();
  if (registry.hidden) return;

  if (!summary.hidden) renderSummary();
  renderRegistry(types[view]);
}

function renderLanding(alertCount) {
  const count = test => devices && !stale ? devices.filter(test).length : "—";
  for (const type of deviceTypes) {
    document.getElementById(type.kind + "-total").textContent = count(d => d.kind === type.kind);
  }
  const hardware = count(d => d.source === "hardware");
  const simulated = count(d => d.source === "simulation");
  document.querySelector("#hardware-total").textContent = hardware;
  document.querySelector("#simulation-total").textContent = simulated;
  document.querySelector("#source-summary").textContent = devices && !stale ?
    hardware + " hardware · " + simulated + " simulated" : "";
  document.querySelector("#online-total").textContent = stale ? "Connection lost" :
    !devices ? "Connecting…" : !devices.length ? "No devices yet" :
    count(d => d.online) + " of " + devices.length + (devices.length === 1 ? " device online" : " devices online");
  document.querySelector("#active-total").textContent = alertCount ?? "—";
  const problem = document.querySelector("#landing-warning");
  problem.hidden = !stale && !alertFailed;
  const message = (stale ? "Device status unavailable." : "Alerts unavailable.") + " Retrying automatically.";
  if (!problem.hidden && problem.textContent !== message) problem.textContent = message;
}

function renderSummary() {
  for (const card of summary.querySelectorAll(".card")) {
    const type = types[card.hash.slice(1)];
    const group = devices?.filter(device => device.kind === type.kind);
    const online = group?.filter(device => device.online).length;
    card.querySelector("strong").textContent = group?.length ?? "—";
    card.querySelector("span").textContent = type.unit + (group?.length === 1 ? "" : "s");
    const detail = card.querySelector("small");
    detail.textContent = stale ? "Unknown" : group ? online + " online" : "Loading…";
    detail.classList.toggle("online", !stale && online > 0);
  }
}

function renderRegistry(selected) {
  for (const filter of filters) filter.setAttribute("aria-pressed", filter.value === source);
  const shown = devices?.filter(device =>
    (!selected || device.kind === selected.kind) && (source === "all" || device.source === source)
  );
  document.querySelector("#count").textContent = shown?.length ?? "—";
  registry.querySelector("tbody").replaceChildren(...(shown || []).map(deviceRow));
  message.hidden = Boolean(shown?.length);
  if (message.hidden) return;

  const heading = message.querySelector("h3");
  const hint = message.querySelector("p");
  if (!devices) {
    heading.textContent = stale ? "Device list unavailable" : "Loading devices…";
    hint.textContent = "";
  } else if (source !== "all") {
    heading.textContent = "No matching devices";
    hint.textContent = "Select All to see devices from both sources.";
  } else {
    heading.textContent = selected ? "No " + selected.unit + "s yet" : "No devices yet";
    hint.textContent = "Devices appear here after their first telemetry report.";
  }
}

function validDevice(device) {
  return device && typeof device.device_id === "string" && device.device_id.length > 0 &&
    deviceTypes.some(type => type.kind === device.kind) &&
    ["hardware", "simulation"].includes(device.source) &&
    typeof device.online === "boolean" && typeof device.last_seen_at === "string" &&
    Number.isFinite(Date.parse(device.last_seen_at));
}

function measurement(row, field) {
  const value = row?.[field];
  if (!Number.isFinite(value)) return null;
  if (field === "heart_rate_bpm" || field === "spo2_pct") {
    if (row.signal_quality !== "good" || value <= 0 || (field === "spo2_pct" && value > 100)) return null;
  }
  if (field === "activity" && value < 0) return null;
  if (field === "humidity_pct" && (value < 0 || value > 100)) return null;
  if (field === "pressure_hpa" && value <= 0) return null;
  if ((field === "roll_deg" || field === "pitch_deg") && (value < -180 || value >= 180)) return null;
  return value;
}

function buildMetrics(fields) {
  metric = fields[0];
  metrics.replaceChildren();
  for (const item of fields) {
    const button = document.querySelector("#metric").content.firstElementChild.cloneNode(true);
    button.value = item.field;
    button.querySelector("use").setAttribute("href", "#" + item.icon);
    button.querySelector(".name").textContent = item.label;
    button.querySelector("small").textContent = item.unit;
    button.addEventListener("click", () => {
      metric = item;
      renderHistory();
    });
    metrics.append(button);
  }
}

// Keep native pickers and keyboard focus stable during refreshes.
function updatePicker(picker, group) {
  if (group.length === picker.length && group.every((d, i) => d.device_id === picker.options[i].value)) return;
  const previous = picker.value;
  picker.replaceChildren(...group.map(d => new Option(d.device_id || "All devices", d.device_id)));
  if (group.some(d => d.device_id === previous)) picker.value = previous;
}

function renderReadings(type) {
  const fields = measurements[type?.kind];
  const group = fields && devices?.filter(device => device.kind === type.kind);
  readings.hidden = !group?.length;
  if (readings.hidden) {
    selectedDevice = null;
    historyKey = null;
    series = null;
    return;
  }

  updatePicker(sensor, group);
  if (!fields.includes(metric)) buildMetrics(fields);
  selectedDevice = group[sensor.selectedIndex];
  showIdentity(readings, selectedDevice);
  const row = latest.find(item => matchesDevice(item, selectedDevice));
  const animal = document.querySelector("#animal");
  animal.hidden = type.kind !== "band" || !row;
  if (!animal.hidden) animal.textContent = "Animal · " + (row.animal_id || "Unavailable");
  const prefix = stale || !selectedDevice.online ? "Last known" : "Received";
  document.querySelector("#received").textContent = row
    ? prefix + " · " + lastSeen.format(new Date(row.received_at)) : "No reading available";

  for (const button of metrics.children) {
    const value = measurement(row, button.value);
    const display = button.querySelector("strong");
    display.textContent = value === null ? "Unavailable" : number.format(value);
    display.classList.toggle("missing", value === null);
    button.querySelector("small").hidden = value === null;
  }

  const key = sensor.value + "/" + period.value;
  if (historyKey !== key) {
    series = null;
    inspectedTime = null;
    historyFailed = false;
    historyKey = key;
    renderHistory();
  } else if (stale) {
    renderHistory();
  }
}

function renderHistory() {
  for (const button of metrics.children) {
    button.setAttribute("aria-pressed", button.value === metric.field);
  }
  document.querySelector("#chart-title").textContent = metric.label + " history (" + metric.unit + ")";
  const origin = readings.querySelector(".source").textContent;
  const info = [sensor.value, origin];
  if (series?.length) {
    const count = series.length;
    info.push((count === historyLimit ? "Latest " : "") + count + (count === 1 ? " report" : " reports"));
  }
  document.querySelector("#chart-info").textContent = info.join(" · ");

  const note = document.querySelector("#chart-message");
  let text = "";
  if (historyFailed || (stale && !series)) text = "History unavailable. Retrying automatically.";
  else if (!series) text = "Loading history…";
  else if (!series.length) text = "No reports in this time window.";
  else if (series.every(row => measurement(row, metric.field) === null)) {
    text = "No valid measurements for this time window.";
  }
  note.hidden = !text;
  note.textContent = text;
  plot.parentElement.hidden = Boolean(text);
  if (!text) drawHistory();
}

function matchesDevice(row, device) {
  return row?.device_id === device.device_id && row.source === device.source;
}

function renderRover(visible) {
  roverPanel.hidden = !visible;
  const group = visible && devices ? devices.filter(device => device.kind === "rover" &&
    device.device_id === (device.source === "hardware" ? "rover-01" : "sim-rover-01")) : [];
  if (visible) updatePicker(roverPicker, group);
  const selected = group[roverPicker.selectedIndex];
  if (selected?.device_id !== roverDevice?.device_id) {
    roverReport = null;
    roverFailed = false;
  }
  roverDevice = selected;
  if (!visible) return;

  roverPicker.disabled = !selected;
  if (!selected) roverPicker.add(new Option("No rover selected", ""));
  for (const badge of roverPanel.querySelectorAll(".source, .status")) badge.hidden = !selected;
  // A previous status response cannot override a newer offline device list.
  const online = roverFailed ? null : selected?.online && (roverReport?.online ?? true);
  if (selected) showIdentity(roverPanel, { ...selected, online });
  const simulated = selected?.source === "simulation";
  document.querySelector("#camera-source").textContent = selected ? selected.device_id : "";
  document.querySelector("#camera-note").textContent = simulated
    ? "No simulated frames are available." : "Camera forwarding is not enabled.";
  document.querySelector("#control-note").textContent = simulated
    ? "Simulation is read-only. No commands can be sent."
    : "This dashboard cannot move or stop the rover.";
  showRoverReport(online);
}

function showRoverReport(online) {
  const report = roverReport?.status;
  const unavailable = stale || roverFailed;
  const note = document.querySelector("#rover-report");
  if (report) {
    const label = unavailable || !online ? "Historical report" : "Received";
    note.textContent = label + " · " + lastSeen.format(new Date(roverReport.received_at));
  } else if (unavailable) note.textContent = "Rover status unavailable.";
  else if (!devices) note.textContent = "Loading devices…";
  else if (!roverDevice) note.textContent = "Waiting for the first rover report.";
  else if (!roverReport) note.textContent = "Loading rover status…";
  else note.textContent = "No rover report since the server restarted.";
  if (roverFailed && !stale) note.textContent += " Retrying…";

  const label = value => value[0].toUpperCase() + value.slice(1).replaceAll("_", " ");
  document.querySelector("#mode").textContent = report ? label(report.mode) : "—";
  document.querySelector("#obstacle").textContent = report?.obstacle_cm == null
    ? "Unavailable" : number.format(report.obstacle_cm) + " cm";
  document.querySelector("#stop-reason").textContent = !report ? "—"
    : report.stop_reason ? label(report.stop_reason) : "None reported";
  document.querySelector("#target-lock").textContent = !report ? "—" : report.target_locked ? "Locked" : "No lock";
  document.querySelector("#camera-ready").textContent = !report ? "—" : report.camera_ready ? "Yes" : "No";
}

function validRover(data, device) {
  const status = data?.status;
  if (status === null) return data.received_at === null && data.online === false;
  return matchesDevice(status, device) && typeof data.online === "boolean" &&
    typeof data.received_at === "string" && Number.isFinite(Date.parse(data.received_at)) &&
    ["idle", "manual", "follow", "emergency_stop"].includes(status.mode) &&
    typeof status.camera_ready === "boolean" && typeof status.target_locked === "boolean" &&
    (status.stop_reason === null || typeof status.stop_reason === "string") &&
    (status.obstacle_cm === null || (Number.isFinite(status.obstacle_cm) && status.obstacle_cm > 0));
}

async function loadRover(device) {
  const query = new URLSearchParams({ device_id: device.device_id });
  try {
    const data = await getJSON("/api/rover/status?" + query);
    if (device !== roverDevice) return;
    if (!validRover(data, device)) throw new Error("Invalid rover status");
    roverReport = data;
    roverFailed = false;
  } catch {
    if (device !== roverDevice) return;
    roverFailed = true;
  }
  renderRover(true);
}

async function getJSON(path) {
  const response = await fetch(path, { signal: AbortSignal.timeout(5000) });
  if (!response.ok) throw new Error("Request failed");
  return response.json();
}

async function loadSnapshot() {
  try {
    const health = await getJSON("/api/health");
    if (health.status !== "ok") throw new Error("Server unavailable");
    const list = await getJSON("/api/devices");
    const current = await getJSON("/api/readings/latest");
    if (!Array.isArray(list.items) || !list.items.every(validDevice) ||
        !Array.isArray(current.items) || !current.items.every(validReading)) {
      throw new Error("Invalid response");
    }
    devices = list.items;
    latest = current.items;
    stale = false;
    updated.textContent = "Updated " + clock.format(Date.now());
  } catch {
    stale = true;
    if (!devices) updated.textContent = "Disconnected";
    warning.textContent = devices
      ? "Refresh failed. Showing last known data. Device status is unknown."
      : "Could not load devices. Check the local server. Retrying automatically.";
  }
  updated.classList.toggle("connected", !stale);
  render();
}

function validReading(row) {
  return row && typeof row.device_id === "string" && ["hardware", "simulation"].includes(row.source) &&
    typeof row.received_at === "string" && Number.isFinite(Date.parse(row.received_at));
}

async function loadHistory(key) {
  const device = selectedDevice;
  // The API excludes the end timestamp. Include the current millisecond.
  const end = Date.now() + 1;
  const params = new URLSearchParams({
    device_id: device.device_id,
    from: new Date(end - Number(period.value) * 60000).toISOString(),
    to: new Date(end).toISOString(),
    limit: historyLimit,
  });
  try {
    const { items } = await getJSON("/api/readings/history?" + params);
    if (key !== historyKey) return;
    if (!Array.isArray(items) || !items.every(row => validReading(row) && matchesDevice(row, device))) {
      throw new Error("Invalid history");
    }
    series = items.reverse();
    historyFailed = false;
  } catch {
    if (key !== historyKey) return;
    series = null;
    historyFailed = true;
  }
  renderHistory();
}

function eventRow(item) {
  const row = document.querySelector("#event").content.firstElementChild.cloneNode(true);
  const [title, icon] = Object.hasOwn(alertTypes, item.kind) ? alertTypes[item.kind] : [item.kind, "bell"];
  row.classList.add(item.state);
  row.querySelector("use").setAttribute("href", "#" + icon);
  row.querySelector("h3").textContent = title;
  row.querySelector(".status").textContent = item.state === "active" ? "Active" : "Resolved";
  showSource(row, item);
  row.querySelector(".identity").textContent = [item.device_id, item.animal_id].filter(Boolean).join(" · ");
  row.querySelector("p").textContent = item.message;
  for (const [label, stamp] of [["Opened", item.opened_at], ["Resolved", item.resolved_at]]) {
    if (!stamp) continue;
    const time = document.createElement("time");
    time.dateTime = stamp;
    time.textContent = label + " " + lastSeen.format(new Date(stamp));
    row.querySelector(".event-times").append(time);
  }
  return row;
}

function barnCondition(device) {
  const card = document.querySelector("#condition").content.firstElementChild.cloneNode(true);
  const row = latest.find(item => matchesDevice(item, device));
  const t = measurement(row, "temperature_c");
  const rh = measurement(row, "humidity_pct");
  const available = !stale && device.online && t !== null && rh !== null;
  const heat = activeAlerts?.some(a => matchesDevice(a, device) && a.kind === "heat_stress");
  showSource(card, device);
  card.querySelector("b").textContent = device.device_id;
  const value = card.querySelector("strong");
  const label = card.querySelector(".heat span");
  value.textContent = "THI —";
  label.textContent = stale ? "Stale" : device.online ? "Unavailable" : "Offline";
  if (available) {
    // Display only. Risk and hysteresis decisions come from the server.
    const thi = 1.8 * t + 32 - (0.55 - 0.0055 * rh) * (1.8 * t - 26);
    if (Number.isFinite(thi)) value.textContent = "THI " + thi.toFixed(1);
    const known = Number.isFinite(thi) && activeAlerts && !alertFailed && (heat || activeAlerts.length < 100);
    label.textContent = known ? (heat ? "Heat warning" : "No warning") : "Risk unknown";
    card.classList.toggle("hot", Boolean(known && heat));
    card.querySelector("p").textContent = number.format(t) + " °C  ·  " + number.format(rh) + "% humidity";
  }
  if (row) {
    const time = card.querySelector("time");
    time.dateTime = row.received_at;
    time.textContent = "Reported " + lastSeen.format(new Date(row.received_at));
  }
  return card;
}

function renderAlerts() {
  const failed = alertFailed || stale;
  const badge = document.querySelector("#alert-count");
  const total = activeAlerts?.length === 100 ? "100+" : activeAlerts?.length;
  badge.hidden = !failed && !activeAlerts?.length;
  badge.textContent = failed ? "!" : total ?? "";
  badge.title = failed ? "Alerts unavailable" : "Active alerts";
  if (!landing.hidden) renderLanding(failed ? null : total);
  updated.hidden = !alertPanel.hidden && failed;
  if (alertPanel.hidden) return;
  updatePicker(alertDevice, [{ device_id: "" }, ...(devices || [])]);
  for (const button of alertButtons) button.setAttribute("aria-pressed", button.value === alertState);
  const items = alertState === "active" && !alertDevice.value ? activeAlerts : filteredAlerts;
  const problem = document.querySelector("#alert-warning");
  problem.hidden = !failed;
  problem.textContent = items
    ? "Alert refresh failed. Showing last known alerts. Retrying automatically."
    : "Alerts unavailable. Retrying automatically.";
  document.querySelector("#events").replaceChildren(...(items || []).map(eventRow));
  document.querySelector("#alert-limit").hidden = items?.length !== 100;
  const empty = document.querySelector("#alert-empty");
  empty.hidden = Boolean(items?.length) || failed;
  empty.querySelector("h3").textContent = items ? "No " + alertState + " alerts" : "Loading alerts…";
  const barns = devices?.filter(d => d.kind === "barn") || [];
  const conditions = document.querySelector("#conditions");
  conditions.replaceChildren(...barns.map(barnCondition));
  if (!barns.length) conditions.textContent = stale ? "Unavailable" : devices ? "No barn reports yet" : "Loading…";
}

async function fetchAlerts(state, deviceId = "") {
  const params = new URLSearchParams({ state, limit: 100 });
  if (deviceId) params.set("device_id", deviceId);
  const { items } = await getJSON("/api/alerts?" + params);
  if (!Array.isArray(items) || !items.every(a => a && a.state === state &&
      Number.isSafeInteger(a.id) && a.id > 0 && typeof a.device_id === "string" &&
      (!deviceId || deviceId === a.device_id) && ["simulation", "hardware"].includes(a.source) &&
      (a.animal_id === null || typeof a.animal_id === "string") &&
      typeof a.message === "string" && typeof a.kind === "string" &&
      Number.isFinite(Date.parse(a.opened_at)) &&
      (state === "active" ? a.resolved_at === null : Number.isFinite(Date.parse(a.resolved_at))))) {
    throw new Error("Invalid alert list");
  }
  return items;
}

async function loadAlerts() {
  try {
    activeAlerts = await fetchAlerts("active");
    const state = alertState;
    const device = alertDevice.value;
    if (!alertPanel.hidden && (state !== "active" || device)) {
      const items = await fetchAlerts(state, device);
      if (state === alertState && device === alertDevice.value) filteredAlerts = items;
    }
    alertFailed = false;
  } catch {
    alertFailed = true;
  }
  renderAlerts();
}

// A single request sequence owns both scheduled and operator-initiated updates.
async function poll(detailOnly = false) {
  if (busy) return;
  busy = true;
  refresh.disabled = true;
  try {
    if (!detailOnly) await loadSnapshot();
    if (!stale && (!detailOnly || !alertPanel.hidden)) await loadAlerts();
    while (!stale && (historyKey || roverDevice)) {
      const requested = historyKey || roverDevice;
      if (roverDevice) await loadRover(roverDevice);
      else await loadHistory(historyKey);
      if (requested === (historyKey || roverDevice)) break;
    }
  } finally {
    busy = false;
    refresh.disabled = false;
  }
}

function changeSelection() {
  render();
  if (historyKey || roverDevice || !alertPanel.hidden) poll(true);
}

function closeMenu() {
  menu.setAttribute("aria-expanded", "false");
}

menu.addEventListener("click", () => {
  menu.setAttribute("aria-expanded", menu.getAttribute("aria-expanded") !== "true");
});
bar.addEventListener("keydown", event => {
  if (event.key === "Escape" && menu.getAttribute("aria-expanded") === "true") {
    closeMenu();
    menu.focus();
  }
});
document.addEventListener("focusin", event => {
  if (!bar.contains(event.target)) closeMenu();
});
document.addEventListener("click", event => {
  if (!bar.contains(event.target) || event.target.closest("a")) closeMenu();
});
window.matchMedia("(min-width: 1024px)").addEventListener("change", closeMenu);
document.querySelector(".skip").addEventListener("click", event => {
  event.preventDefault();
  content.focus();
  window.scrollTo(0, 0);
});

window.addEventListener("hashchange", () => {
  closeMenu();
  source = "all";
  filteredAlerts = null;
  changeSelection();
  content.focus({ preventScroll: true });
  window.scrollTo(0, 0);
});
function changeAlertFilter() {
  filteredAlerts = null;
  changeSelection();
}
alertDevice.addEventListener("change", changeAlertFilter);
for (const button of alertButtons) {
  button.addEventListener("click", () => {
    alertState = button.value;
    changeAlertFilter();
  });
}
for (const filter of filters) {
  filter.addEventListener("click", () => {
    source = filter.value;
    renderRegistry(types[location.hash.slice(1)]);
  });
}
sensor.addEventListener("change", changeSelection);
roverPicker.addEventListener("change", changeSelection);
period.addEventListener("change", changeSelection);
refresh.addEventListener("click", () => poll());

function svgElement(name, attributes, text) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", name);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  if (text !== undefined) element.textContent = text;
  return element;
}

function drawHistory() {
  if (readings.hidden || plot.parentElement.hidden || !plot.clientWidth) return;
  const points = series.map(row => ({
    time: Date.parse(row.received_at),
    animal: row.animal_id,
    value: measurement(row, metric.field),
  }));
  const values = points.map(p => p.value).filter(value => value !== null);
  const start = points[0].time;
  const end = points.at(-1).time;
  const low = Math.min(...values);
  const high = Math.max(...values);
  // Choose readable grid intervals, including for a single or constant value.
  const target = high / 4 - low / 4 || Math.abs(low) / 80 || 0.25;
  const magnitude = 10 ** Math.max(-308, Math.floor(Math.log10(target)));
  const step = [1, 2, 2.5, 5, 10].find(n => n * magnitude >= target) * magnitude;
  const first = Math.floor(low / step) - (low === high ? 2 : 0);
  const last = Math.ceil(high / step) + (low === high ? 2 : 0);
  const width = plot.clientWidth;
  const left = 70;
  const right = width - 22;
  const bottom = plot.clientHeight - 36;
  const x = time => start === end ? (left + right) / 2 : left + (time - start) / (end - start) * (right - left);
  const y = value => 16 + (last - value / step) / (last - first) * (bottom - 16);
  const chart = document.createDocumentFragment();
  for (let i = 0; i <= last - first; i++) {
    const value = (first + i) * step;
    const line = y(value);
    chart.append(svgElement("line", { x1: left, x2: right, y1: line, y2: line }));
    chart.append(svgElement("text", { x: left - 10, y: line + 4, "text-anchor": "end" }, number.format(value)));
  }
  const timeLabel = new Intl.DateTimeFormat(undefined, {
    hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
    fractionalSecondDigits: end - start < 5000 ? 3 : undefined,
  });
  const ticks = start === end ? 1 : width < 560 ? 2 : 5;
  for (let i = 0; i < ticks; i++) {
    const time = ticks === 1 ? start : start + (end - start) * i / (ticks - 1);
    const anchor = ticks === 1 ? "middle" : i === 0 ? "start" : i === ticks - 1 ? "end" : "middle";
    chart.append(svgElement("text", { x: x(time), y: bottom + 25, "text-anchor": anchor }, timeLabel.format(time)));
  }

  // Start a new stroke after each missing measurement. A single sample is a dot.
  let segment = [];
  for (let i = 0; i < points.length; i++) {
    const point = points[i];
    if (point.value === null) continue;
    segment.push([x(point.time), y(point.value)]);
    if (points[i + 1]?.value != null && point.animal === points[i + 1].animal) continue;
    const line = "M" + segment.join("L");
    const area = line + "V" + bottom + "H" + segment[0][0] + "Z";
    chart.append(svgElement("path", { d: area, class: "area" }), svgElement("path", { d: line + "h0" }));
    segment = [];
  }
  const guide = svgElement("line", { y1: 16, y2: bottom, class: "guide" });
  const marker = svgElement("circle", { r: 5 });
  chart.append(guide, marker);
  plot.replaceChildren(chart);

  const coverage = document.querySelector("#coverage");
  coverage.textContent = lastSeen.formatRange(start, end);
  if (values.length < points.length) coverage.textContent += " · " + (points.length - values.length) + " unavailable";

  let index = points.findIndex(point => point.time === inspectedTime);
  function inspect(i) {
    index = i < 0 ? points.length - 1 : i;
    const point = points[index];
    inspectedTime = i < 0 ? null : point.time;
    const position = x(point.time);
    guide.setAttribute("x1", position);
    guide.setAttribute("x2", position);
    marker.setAttribute("cx", position);
    marker.setAttribute("visibility", point.value === null ? "hidden" : "visible");
    if (point.value !== null) marker.setAttribute("cy", y(point.value));
    const value = point.value === null ? "Unavailable" : number.format(point.value) + " " + metric.unit;
    document.querySelector("#sample").textContent =
      [point.animal, timeLabel.format(point.time), value].filter(Boolean).join(" · ");
  }
  inspect(index);
  plot.onpointerdown = plot.onpointermove = event => {
    const target = event.clientX - plot.getBoundingClientRect().left;
    const distance = p => Math.abs(x(p.time) - target);
    inspect(points.reduce((best, p, i) => distance(p) <= distance(points[best]) ? i : best, 0));
  };
  plot.onpointerleave = event => { if (event.pointerType !== "touch") inspect(-1); };
  plot.onblur = () => inspect(-1);
  plot.onkeydown = event => {
    if (event.key === "ArrowLeft") inspect(Math.max(index - 1, 0));
    if (event.key === "ArrowRight") inspect(Math.min(index + 1, points.length - 1));
  };
}

new ResizeObserver(drawHistory).observe(plot);
render();
poll();
setInterval(() => poll(), 2000);
