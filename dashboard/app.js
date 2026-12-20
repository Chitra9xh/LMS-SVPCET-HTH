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
    { field: "thi", label: "THI", unit: "", icon: "sun" },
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
const charts = document.querySelector("#charts");
const herd = document.querySelector("#herd");
const herdSource = document.querySelector("#herd-source");
const herdButtons = document.querySelectorAll("#herd-filter button");
let herdFilter = "all";
const roverPanel = document.querySelector("#rover-panel");
const roverPicker = document.querySelector("#rover-picker");
const number = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 });
const historyLimit = 500;
const alertLimit = 100;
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
let historyLimited = false;
let historyKey;
let series = null;
let historyFailed = false;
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

function setTitle(title) {
  dashboard.querySelector("h1").textContent = title || "";
  document.title = title ? title + " · Livestock Monitor" : "Livestock Monitoring System";
}

function render() {
  const [route, deviceId, animalId] = location.hash.split("/");
  const current = [...links].find(link => link.hash === route) || links[0];
  const view = current.hash.slice(1);
  for (const link of links) {
    if (link === current) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }

  landing.hidden = view !== "home";
  dashboard.hidden = !landing.hidden;
  setTitle(pageTitles[view]);
  summary.hidden = view !== "overview";
  alertPanel.hidden = view !== "alerts";
  herd.hidden = view !== "livestock" || Boolean(deviceId);
  document.querySelector("#back-herd").hidden = view !== "livestock" || !deviceId;
  registry.hidden = view !== "overview" && view !== "rover";
  warning.hidden = !stale || dashboard.hidden || !alertPanel.hidden;
  renderReadings(herd.hidden ? types[view] : null, deviceId, animalId);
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
  if (field === "thi") {
    // Display only. Warning state and cooling hysteresis belong to the server.
    const t = measurement(row, "temperature_c");
    const rh = measurement(row, "humidity_pct");
    if (t === null || rh === null) return null;
    const thi = 1.8 * t + 32 - (0.55 - 0.0055 * rh) * (1.8 * t - 26);
    return Number.isFinite(thi) ? thi : null;
  }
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

function latestFor(device) {
  return latest.find(row => matchesDevice(row, device));
}

function alertMatches(item, device, animal) {
  return matchesDevice(item, device) && (item.animal_id === null || item.animal_id === animal);
}

function deviceLink(device, animal) {
  if (device.kind === "barn") return "#environment/" + device.device_id;
  if (device.kind === "band" && animal) return "#livestock/" + device.device_id + "/" + animal;
}

// An old alert must never link to a different animal wearing the same band.
function alertLink(item) {
  const device = devices?.find(d => matchesDevice(item, d));
  if (!device) return;
  const animal = latestFor(device)?.animal_id;
  if (item.animal_id && item.animal_id !== animal) return;
  return deviceLink(device, animal);
}

function showAnimal(card, device, row, alerts) {
  const animal = row?.animal_id;
  showIdentity(card, device);
  card.querySelector("h3").textContent = animal || "No animal ID";
  card.querySelector("small").textContent = device.device_id;
  const link = deviceLink(device, animal);
  if (link) card.href = link;
  else card.removeAttribute("href");
  const vitals = card.querySelector(".vitals");
  for (const item of measurements.band) {
    let cell = vitals.querySelector("." + item.field);
    if (!cell) {
      cell = document.createElement("span");
      cell.className = item.field;
      cell.title = item.label;
      cell.setAttribute("role", "img");
      const icon = svgElement("svg", { "aria-hidden": true });
      icon.append(svgElement("use", { href: "#" + item.icon }));
      cell.append(icon, document.createElement("b"));
      vitals.append(cell);
    }
    const value = measurement(row, item.field);
    const label = value === null ? "—" : number.format(value) + " " + item.unit;
    cell.querySelector("b").textContent = label;
    cell.setAttribute("aria-label", item.label + " " + (value === null ? "unavailable" : label));
  }
  const flag = card.querySelector(".flag");
  const partial = activeAlerts?.length === alertLimit;
  if (alerts?.length) {
    const suffix = alerts.length === 1 && !partial ? " alert" : " alerts";
    flag.textContent = alerts.length + (partial ? "+" : "") + suffix;
  } else {
    flag.textContent = !alerts || partial ? "Alerts unknown" : "No active alerts";
  }
  if (!device.online || stale) flag.textContent += " · Last known";
  card.classList.toggle("flagged", Boolean(alerts?.length));
}

function showBarnSummary(barns) {
  const station = barns.length === 1 ? barns[0] : null;
  const row = station?.online && !stale ? latestFor(station) : null;
  const thi = measurement(row, "thi");
  const air = measurement(row, "temperature_c");
  const humidity = measurement(row, "humidity_pct");
  const heat = station && heatStatus(station);
  const risk = document.querySelector("#barn-risk");
  const info = !devices || stale ? "Unavailable" : !barns.length ? "No stations" :
    !station ? "Select a station" : !station.online ? "Offline" : "Unavailable";
  document.querySelector("#barn-thi").textContent = thi === null ? "—" : thi.toFixed(1);
  document.querySelector("#barn-air").textContent = air === null ? "—" : number.format(air) + " °C";
  risk.textContent = thi === null ? info : heat;
  risk.classList.toggle("hot", heat === "Heat warning" && thi !== null);
  document.querySelector("#barn-humidity").textContent = humidity === null ? info : number.format(humidity) + "% humidity";
  for (const link of herd.querySelectorAll("#herd-stats a")) {
    link.href = station ? deviceLink(station) : "#environment";
    if (station) {
      link.querySelector("small").textContent += station.source === "hardware" ? " · Hardware" : " · Simulation";
    }
  }
}

function renderHerd() {
  const bands = devices?.filter(d => d.kind === "band") || [];
  const known = devices && !stale;
  const alerts = !stale && !alertFailed ? activeAlerts : null;
  const animals = new Set();
  const cards = document.querySelector("#animals");
  let count = 0;
  let attention = 0;
  for (const device of bands) {
    const row = latestFor(device);
    if (row?.animal_id) animals.add(device.source + "/" + row.animal_id);
    const issues = alerts?.filter(a => alertMatches(a, device, row?.animal_id));
    if (issues?.length) attention++;
    if (herdSource.value !== "all" && device.source !== herdSource.value) continue;
    if (herdFilter === "attention" && !issues?.length) continue;
    if (herdFilter === "offline" && (stale || device.online)) continue;
    // Retain each link (and keyboard focus) across two-second updates.
    const key = "card-" + device.device_id;
    let card = document.getElementById(key);
    if (!card) {
      card = document.querySelector("#animal-card").content.firstElementChild.cloneNode(true);
      card.id = key;
    }
    if (cards.children[count] !== card) cards.insertBefore(card, cards.children[count] || null);
    showAnimal(card, device, row, issues);
    count++;
  }
  while (cards.children.length > count) cards.lastElementChild.remove();
  document.querySelector("#animal-count").textContent = known ? animals.size : "—";
  document.querySelector("#band-count").textContent = known ?
    bands.filter(d => d.online).length + " of " + bands.length + " bands online" : "Status unknown";
  const partial = alerts?.length === alertLimit;
  document.querySelector("#attention-count").textContent = !alerts || (partial && !attention)
    ? "—" : attention + (partial ? "+" : "");
  showBarnSummary(devices?.filter(d => d.kind === "barn") || []);
  const empty = document.querySelector("#herd-empty");
  empty.hidden = count > 0;
  empty.textContent = stale ? "Device status unavailable." : !devices ? "Loading animals…" :
    !bands.length ? "Animals will appear after their first band report." :
    herdFilter === "attention" && !alerts ? "Alert status unavailable." :
    herdFilter === "attention" && partial ? "No matches in the latest 100 alerts." : "No matching bands.";
  renderOpenAlerts(document.querySelector("#open-alerts"), alerts);
}

function renderOpenAlerts(container, items) {
  const rows = (items || []).slice(0, 5).map(item => {
    const link = document.createElement("a");
    const destination = container.id === "open-alerts" && alertLink(item);
    link.href = destination || "#alerts/" + item.device_id;
    link.dataset.key = item.id;
    const title = document.createElement("b");
    title.textContent = alertTypes[item.kind]?.[0] || item.kind;
    const detail = document.createElement("small");
    detail.textContent = (item.animal_id || item.device_id) + " · " + clock.format(new Date(item.opened_at));
    const badge = document.createElement("span");
    badge.className = "source";
    link.append(title, badge, detail);
    showSource(link, item);
    if (item.kind === "heat_stress") {
      const description = document.createElement("p");
      description.textContent = item.message;
      link.append(description);
    }
    return link;
  });
  const partial = activeAlerts?.length === alertLimit;
  if (!rows.length || items.length > rows.length || partial) {
    const note = document.createElement("p");
    note.textContent = alertFailed || stale ? "Alerts unavailable. Retrying…" : !items ? "Loading alerts…" :
      partial ? "Only the latest 100 active alerts were checked." :
      !rows.length ? "No open alerts." : "Showing the five most recent alerts.";
    rows.push(note);
  }
  replaceList(container, rows);
}

function replaceList(container, rows) {
  if (rows.length === container.childNodes.length &&
      rows.every((row, i) => row.isEqualNode(container.childNodes[i]))) return;
  const focused = container.contains(document.activeElement) && document.activeElement.dataset.key;
  container.replaceChildren(...rows);
  if (focused) {
    const match = [...container.querySelectorAll("[data-key]")].find(link => link.dataset.key === focused);
    match?.focus({ preventScroll: true });
  }
}

function buildMetrics(fields) {
  metrics.replaceChildren();
  charts.replaceChildren();
  for (const item of fields) {
    const button = document.querySelector("#metric").content.firstElementChild.cloneNode(true);
    button.value = item.field;
    button.querySelector("use").setAttribute("href", "#" + item.icon);
    button.querySelector(".name").textContent = item.label;
    button.querySelector("small").textContent = item.unit;
    const figure = document.querySelector("#chart").content.firstElementChild.cloneNode(true);
    figure.dataset.icon = item.icon;
    const heading = figure.querySelector("h3");
    heading.id = "trend-" + item.field;
    heading.textContent = item.label + (item.unit ? " (" + item.unit + ")" : "");
    const plot = figure.querySelector(".plot");
    plot.setAttribute("aria-labelledby", heading.id + " chart-info");
    figure.querySelector("output").id = "sample-" + item.field;
    plot.setAttribute("aria-describedby", "sample-" + item.field);
    button.setAttribute("aria-controls", heading.id);
    button.addEventListener("click", () => {
      heading.focus({ preventScroll: true });
      heading.scrollIntoView({ block: "start" });
    });
    metrics.append(button);
    charts.append(figure);
  }
}

// Keep native pickers and keyboard focus stable during refreshes.
function updatePicker(picker, group) {
  if (group.length === picker.length && group.every((d, i) => d.device_id === picker.options[i].value)) return;
  const previous = picker.value;
  picker.replaceChildren(...group.map(d => new Option(d.device_id || "All devices", d.device_id)));
  if (group.some(d => d.device_id === previous)) picker.value = previous;
}

function renderReadings(type, deviceId, animalId) {
  const fields = measurements[type?.kind];
  const band = type?.kind === "band";
  const group = fields && devices?.filter(device => device.kind === type.kind);
  if (group && !band) updatePicker(sensor, group);
  selectedDevice = group?.find(d => d.device_id === (deviceId || sensor.value));
  const row = selectedDevice && latestFor(selectedDevice);
  readings.hidden = !selectedDevice || (band && (!animalId || row?.animal_id !== animalId));
  const empty = document.querySelector("#readings-empty");
  empty.hidden = !fields || !readings.hidden;
  if (readings.hidden) {
    selectedDevice = null;
    historyKey = null;
    series = null;
    if (!empty.hidden) empty.textContent = stale ? "Device information unavailable." : !devices ? "Loading…" :
      band ? "This animal and band pairing is no longer available. Choose a current entry in Herd." :
      deviceId ? "Station unavailable. Choose Barn to see available stations." : "Waiting for the first barn report.";
    return;
  }

  if (band) setTitle(animalId);
  sensor.hidden = band;
  if (!band) sensor.value = selectedDevice.device_id;
  const identifier = document.querySelector("#band-id");
  identifier.hidden = !band;
  identifier.textContent = selectedDevice.device_id;
  const signal = document.querySelector("#signal-quality");
  signal.hidden = !band;
  if (band) signal.textContent = "Pulse signal · " + (row.signal_quality || "unavailable");
  showIdentity(readings, selectedDevice);
  const prefix = stale || !selectedDevice.online ? "Last known" : "Received";
  document.querySelector("#received").textContent = row
    ? prefix + " · " + lastSeen.format(new Date(row.received_at)) : "No reading available";
  document.querySelector("#device-alert-link").href = "#alerts/" + selectedDevice.device_id;
  document.querySelector("#reading-note").textContent = band
    ? "These signals are experimental. Consult a veterinarian about signs of illness."
    : "The temperature-humidity index (THI) needs both readings from the same report. A heat warning can stay open while the barn cools or readings are missing.";

  if (metrics.firstElementChild?.value !== fields[0].field) buildMetrics(fields);
  for (const button of metrics.children) {
    const value = measurement(row, button.value);
    const display = button.querySelector("strong");
    display.textContent = value === null ? "Unavailable" : button.value === "thi" ? value.toFixed(1) : number.format(value);
    display.classList.toggle("missing", value === null);
    button.querySelector("small").hidden = value === null;
  }

  const key = [selectedDevice.source, selectedDevice.device_id, animalId, period.value].join("/");
  if (historyKey !== key) {
    series = null;
    for (const plot of charts.querySelectorAll(".plot")) delete plot.dataset.time;
    historyFailed = false;
    historyKey = key;
    renderHistory();
  } else if (stale) {
    renderHistory();
  }
}

function renderHistory() {
  const origin = readings.querySelector(".source").textContent;
  const info = [selectedDevice.device_id, origin];
  if (series?.length) info.push(series.length + (series.length === 1 ? " report" : " reports"));
  if (series && historyLimited) info.push("Latest " + historyLimit + " device reports checked");
  document.querySelector("#chart-info").textContent = info.join(" · ");

  const note = document.querySelector("#chart-message");
  note.hidden = Boolean(series?.length);
  if (historyFailed || (stale && !series)) note.textContent = "History unavailable. Retrying automatically.";
  else if (!series) note.textContent = "Loading history…";
  else if (!series.length) note.textContent = historyLimited ? "No matches in the latest device reports." : "No matching reports in this time window.";
  charts.hidden = !series?.length;
  for (const button of metrics.children) button.disabled = charts.hidden;
  drawCharts();
}

function drawCharts() {
  if (readings.hidden || charts.hidden || !series?.length) return;
  measurements[selectedDevice.kind].forEach((item, index) => {
    const figure = charts.children[index];
    const plot = figure.querySelector(".plot");
    const missing = series.every(row => measurement(row, item.field) === null);
    figure.querySelector("p").hidden = !missing;
    plot.toggleAttribute("hidden", missing);
    figure.querySelector("figcaption").hidden = missing;
    if (!missing) drawHistory(plot, item);
  });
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
  const animal = latestFor(device)?.animal_id;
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
    historyLimited = items.length === historyLimit;
    // Keep gaps across band reassignments, even if a previous wearer returns.
    series = [];
    let gap = false;
    for (const row of items.reverse()) {
      if (device.kind === "band" && row.animal_id !== animal) {
        gap = true;
        continue;
      }
      series.push({ ...row, breakBefore: gap });
      gap = false;
    }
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
  const identity = row.querySelector(".identity");
  identity.textContent = [item.animal_id, item.device_id].filter(Boolean).join(" · ");
  const href = alertLink(item);
  if (href) {
    identity.href = href;
    identity.dataset.key = item.id;
  }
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

function heatStatus(device) {
  if (stale || alertFailed || !activeAlerts) return "Risk unknown";
  if (activeAlerts.some(a => matchesDevice(a, device) && a.kind === "heat_stress")) return "Heat warning";
  return activeAlerts.length < alertLimit ? "No warning" : "Risk unknown";
}

function barnCondition(device) {
  const card = document.querySelector("#condition").content.firstElementChild.cloneNode(true);
  const row = latestFor(device);
  const thi = measurement(row, "thi");
  showSource(card, device);
  const link = card.querySelector(".identity");
  link.textContent = device.device_id;
  link.dataset.key = device.device_id;
  link.href = deviceLink(device);
  const available = !stale && device.online && thi !== null;
  card.querySelector("strong").textContent = "THI " + (available ? thi.toFixed(1) : "—");
  const label = card.querySelector(".heat span");
  label.textContent = stale ? "Stale" : !device.online ? "Offline" : !available ? "Unavailable" : heatStatus(device);
  card.classList.toggle("hot", label.textContent === "Heat warning");
  if (available) {
    card.querySelector("p").textContent = number.format(row.temperature_c) + " °C  ·  " + number.format(row.humidity_pct) + "% humidity";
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
  const total = activeAlerts?.length === alertLimit ? "100+" : activeAlerts?.length;
  badge.hidden = !failed && !activeAlerts?.length;
  badge.textContent = failed ? "!" : total ?? "";
  badge.title = failed ? "Alerts unavailable" : "Active alerts";
  if (!landing.hidden) renderLanding(failed ? null : total);
  updated.hidden = !alertPanel.hidden && failed;
  if (!herd.hidden) renderHerd();
  if (!readings.hidden) {
    const animal = latestFor(selectedDevice)?.animal_id;
    const items = failed ? null : activeAlerts?.filter(a => alertMatches(a, selectedDevice, animal));
    renderOpenAlerts(document.querySelector("#device-alerts"), items);
    if (selectedDevice.kind === "barn") {
      const thi = metrics.firstElementChild;
      const risk = stale || !selectedDevice.online ? "Last known" : heatStatus(selectedDevice);
      thi.querySelector("small").textContent = risk;
      thi.classList.toggle("hot", risk === "Heat warning");
    }
  }
  if (alertPanel.hidden) return;
  updatePicker(alertDevice, [{ device_id: "" }, ...(devices || [])]);
  const requested = location.hash.split("/")[1] || "";
  alertDevice.value = requested;
  const unknown = Boolean(requested && !alertDevice.value);
  alertDevice.disabled = !devices;
  for (const button of alertButtons) button.setAttribute("aria-pressed", button.value === alertState);
  const allActive = alertState === "active" && !alertDevice.value;
  const items = unknown ? null : allActive ? activeAlerts : filteredAlerts;
  const problem = document.querySelector("#alert-warning");
  problem.hidden = !failed;
  problem.textContent = items
    ? "Alert refresh failed. Showing last known alerts. Retrying automatically."
    : "Alerts unavailable. Retrying automatically.";
  document.querySelector("#event-count").textContent = items?.length ?? "—";
  replaceList(document.querySelector("#events"), (items || []).map(eventRow));
  document.querySelector("#alert-limit").hidden = items?.length !== alertLimit;
  const empty = document.querySelector("#alert-empty");
  empty.hidden = Boolean(items?.length) || failed;
  empty.querySelector("h3").textContent = unknown && devices ? "Device unavailable" : items ? "No " + alertState + " alerts" : "Loading alerts…";
  const barns = devices?.filter(d => d.kind === "barn") || [];
  const conditions = document.querySelector("#conditions");
  replaceList(conditions, barns.map(barnCondition));
  if (!barns.length) conditions.textContent = stale ? "Unavailable" : devices ? "No barn reports yet" : "Loading…";
}

async function fetchAlerts(state, deviceId = "") {
  const params = new URLSearchParams({ state, limit: alertLimit });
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
  alertState = "active";
  filteredAlerts = null;
  changeSelection();
  content.focus({ preventScroll: true });
  window.scrollTo(0, 0);
});
function changeAlertFilter() {
  filteredAlerts = null;
  changeSelection();
}
alertDevice.addEventListener("change", () => {
  history.replaceState(null, "", alertDevice.value ? "#alerts/" + alertDevice.value : "#alerts");
  changeAlertFilter();
});
herdSource.addEventListener("change", renderHerd);
for (const button of herdButtons) {
  button.addEventListener("click", () => {
    herdFilter = button.value;
    for (const option of herdButtons) option.setAttribute("aria-pressed", option === button);
    renderHerd();
  });
}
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
sensor.addEventListener("change", () => {
  history.replaceState(null, "", "#environment/" + sensor.value);
  changeSelection();
});
roverPicker.addEventListener("change", changeSelection);
period.addEventListener("change", changeSelection);
refresh.addEventListener("click", () => poll());

function svgElement(name, attributes, text) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", name);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  if (text !== undefined) element.textContent = text;
  return element;
}

function drawHistory(plot, metric) {
  if (!plot.clientWidth) return;
  const figure = plot.parentElement;
  const points = series.map(row => ({
    time: Date.parse(row.received_at),
    animal: row.animal_id,
    breakBefore: row.breakBefore,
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
    if (points[i + 1]?.value != null && !points[i + 1].breakBefore) continue;
    const line = "M" + segment.join("L");
    const area = line + "V" + bottom + "H" + segment[0][0] + "Z";
    chart.append(svgElement("path", { d: area, class: "area" }), svgElement("path", { d: line + "h0" }));
    segment = [];
  }
  const guide = svgElement("line", { y1: 16, y2: bottom, class: "guide" });
  const marker = svgElement("circle", { r: 5 });
  chart.append(guide, marker);
  plot.replaceChildren(chart);

  const coverage = figure.querySelector(".coverage");
  coverage.textContent = lastSeen.formatRange(start, end);
  if (values.length < points.length) coverage.textContent += " · " + (points.length - values.length) + " unavailable";

  const inspectedTime = Number(plot.dataset.time);
  let index = points.findIndex(point => point.time === inspectedTime);
  function inspect(i) {
    index = i < 0 ? points.length - 1 : i;
    const point = points[index];
    if (i < 0) delete plot.dataset.time;
    else plot.dataset.time = point.time;
    const position = x(point.time);
    guide.setAttribute("x1", position);
    guide.setAttribute("x2", position);
    marker.setAttribute("cx", position);
    marker.setAttribute("visibility", point.value === null ? "hidden" : "visible");
    if (point.value !== null) marker.setAttribute("cy", y(point.value));
    const value = point.value === null ? "Unavailable" : metric.field === "thi"
      ? point.value.toFixed(1) : number.format(point.value) + " " + metric.unit;
    figure.querySelector("output").textContent =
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

new ResizeObserver(drawCharts).observe(charts);
render();
poll();
setInterval(() => poll(), 2000);
