"use strict";

const types = {
  livestock: { kind: "band", label: "Smart band", unit: "band", icon: "cow" },
  environment: { kind: "barn", label: "Barn station", unit: "station", icon: "leaf" },
  rover: { kind: "rover", label: "Rover", unit: "rover", icon: "robot" },
};
const deviceTypes = Object.values(types);

const links = document.querySelectorAll("nav a");
const summary = document.querySelector("#summary");
const registry = document.querySelector("#registry");
const message = document.querySelector("#message");
const refresh = document.querySelector("#refresh");
const updated = document.querySelector("#updated");
const warning = document.querySelector("#warning");
const filters = document.querySelectorAll("#sources button");
const lastSeen = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "medium" });

let devices = null;
let source = "all";
let stale = false;

function deviceRow(device) {
  const row = document.querySelector("#device").content.cloneNode(true);
  const type = deviceTypes.find(item => item.kind === device.kind);
  row.querySelector("use").setAttribute("href", "#" + type.icon);
  row.querySelector("th span").textContent = device.device_id;
  row.querySelector("td").textContent = type.label;

  const origin = row.querySelector(".source");
  origin.textContent = device.source === "hardware" ? "Hardware" : "Simulation";
  origin.classList.add(device.source);

  const status = row.querySelector(".status");
  status.textContent = stale ? "Unknown" : device.online ? "Online" : "Offline";
  status.classList.toggle("online", !stale && device.online);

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

async function loadDevices() {
  refresh.disabled = true;
  const previous = updated.textContent;
  updated.textContent = devices ? "Refreshing…" : "Loading devices…";
  try {
    const response = await fetch("/api/devices", { signal: AbortSignal.timeout(5000) });
    if (!response.ok) throw new Error();
    const { items } = await response.json();
    if (!Array.isArray(items) || !items.every(validDevice)) throw new Error();
    devices = items;
    stale = false;
    updated.textContent = "Updated " + new Date().toLocaleTimeString();
  } catch {
    stale = true;
    updated.textContent = devices ? previous : "Refresh failed";
    warning.textContent = devices
      ? "Refresh failed. Showing the last device list. Current connection status is unknown."
      : "Could not load devices. Check the local server and refresh.";
  } finally {
    refresh.disabled = false;
    render();
  }
}

window.addEventListener("hashchange", () => {
  source = "all";
  render();
});
for (const filter of filters) {
  filter.addEventListener("click", () => {
    source = filter.value;
    render();
  });
}
refresh.addEventListener("click", loadDevices);
render();
loadDevices();
