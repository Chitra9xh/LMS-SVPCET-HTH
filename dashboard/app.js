"use strict";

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

const links = document.querySelectorAll("nav a");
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
const number = new Intl.NumberFormat(undefined, { maximumSignificantDigits: 6 });
const historyLimit = 500;

let devices = null;
let latest = [];
let busy = false;
let selectedDevice;
let metric;
let historyKey;
let series = null;
let historyFailed = false;
let inspectedTime = null;
let source = "all";
let stale = false;

function showIdentity(container, device) {
  const origin = container.querySelector(".source");
  origin.textContent = device.source === "hardware" ? "Hardware" : "Simulation";
  origin.classList.toggle("simulation", device.source === "simulation");

  const status = container.querySelector(".status");
  status.textContent = stale ? "Unknown" : device.online ? "Online" : "Offline";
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

  const title = view === "overview" ? "Farm overview" : current.textContent;
  document.querySelector("h1").textContent = title;
  document.title = title + " · Livestock Monitor";
  summary.hidden = view !== "overview";
  registry.hidden = view === "alerts";
  document.querySelector("#actions").hidden = registry.hidden;
  document.querySelector("#alerts-panel").hidden = !registry.hidden;
  warning.hidden = !stale || registry.hidden;
  renderReadings(types[view]);
  if (registry.hidden) return;

  if (!summary.hidden) renderSummary();
  renderRegistry(types[view]);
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

  // Keep the native picker and keyboard focus stable during refreshes.
  if (group.length !== sensor.length || group.some((d, i) => d.device_id !== sensor.options[i].value)) {
    const previous = sensor.value;
    sensor.replaceChildren(...group.map(d => new Option(d.device_id, d.device_id)));
    if (group.some(d => d.device_id === previous)) sensor.value = previous;
  }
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

// A single request sequence owns both scheduled and operator-initiated updates.
async function poll(historyOnly = false) {
  if (busy) return;
  busy = true;
  refresh.disabled = true;
  try {
    if (!historyOnly) await loadSnapshot();
    while (historyKey && !stale) {
      const requested = historyKey;
      await loadHistory(requested);
      if (requested === historyKey) break;
    }
  } finally {
    busy = false;
    refresh.disabled = false;
  }
}

function changeSelection() {
  render();
  if (historyKey) poll(true);
}

window.addEventListener("hashchange", () => {
  source = "all";
  changeSelection();
});
for (const filter of filters) {
  filter.addEventListener("click", () => {
    source = filter.value;
    renderRegistry(types[location.hash.slice(1)]);
  });
}
sensor.addEventListener("change", changeSelection);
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
