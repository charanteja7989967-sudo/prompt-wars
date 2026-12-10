// Backend origin: "" = same origin (FastAPI serves this page). Set by config.js for the Vercel deploy.
const API_BASE = String(window.RELIEFSWARM_API_BASE || "").replace(/\/+$/, "");
const api = (path) => `${API_BASE}${path}`;

const BLR_CENTER = [12.9716, 77.5946];
const SVG_NS = "http://www.w3.org/2000/svg";
const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const map = L.map("map", { zoomControl: true, maxZoom: 18 }).setView(BLR_CENTER, 12);

// Esri Gray Canvas tiles (free, no API key): Light Gray for the light theme, Dark Gray for dark mode.
const esriCanvas = (shade) =>
  L.tileLayer(
    `https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_${shade}_Gray_Base/MapServer/tile/{z}/{y}/{x}`,
    { attribution: "Tiles &copy; Esri &mdash; Esri, DeLorme, NAVTEQ", maxNativeZoom: 16, maxZoom: 18 }
  );
const baseLayers = { light: esriCanvas("Light"), dark: esriCanvas("Dark") };
let activeBaseLayer = null;
let themeColors = { road: "#8C9BB8", nodeFill: "#A3B1CB", nodeStroke: "#6E7FA0" };

function readThemeColors() {
  const cs = getComputedStyle(document.documentElement);
  const v = (name, fallback) => cs.getPropertyValue(name).trim() || fallback;
  themeColors = {
    road: v("--road", "#8C9BB8"),
    nodeFill: v("--node-fill", "#A3B1CB"),
    nodeStroke: v("--node-stroke", "#6E7FA0"),
  };
}

function setBaseLayer(theme) {
  const next = baseLayers[theme] || baseLayers.light;
  if (next === activeBaseLayer) return;
  if (activeBaseLayer) map.removeLayer(activeBaseLayer);
  next.addTo(map);
  activeBaseLayer = next;
}

window.addEventListener("resize", () => map.invalidateSize());
setTimeout(() => map.invalidateSize(), 150);

// Custom panes: rings (above tiles, below roads) · routes (above roads) · glows (below markers)
for (const [name, z] of [["ringsPane", 250], ["routePane", 420], ["glowPane", 450]]) {
  const pane = map.createPane(name);
  pane.style.zIndex = String(z);
  pane.style.pointerEvents = "none";
}

const layers = {
  edges: L.layerGroup().addTo(map),
  nodes: L.layerGroup().addTo(map),
  hazards: L.layerGroup().addTo(map),
  routes: L.layerGroup().addTo(map),
  warehouses: L.layerGroup().addTo(map),
  camps: L.layerGroup().addTo(map),
  vehicles: L.layerGroup().addTo(map),
  glows: L.layerGroup().addTo(map),
};

/* ---------- Sci-fi rings centered on Bengaluru ---------- */
function svgEl(tag, attrs = {}) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
  return el;
}

function ringArc(r, startDeg, endDeg) {
  const toXY = (deg) => {
    const rad = ((deg - 90) * Math.PI) / 180;
    return [500 + r * Math.cos(rad), 500 + r * Math.sin(rad)];
  };
  const [x1, y1] = toXY(startDeg);
  const [x2, y2] = toXY(endDeg);
  const large = endDeg - startDeg > 180 ? 1 : 0;
  return `M ${x1.toFixed(2)} ${y1.toFixed(2)} A ${r} ${r} 0 ${large} 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`;
}

function spinning(group, seconds, reverse = false) {
  if (REDUCED_MOTION) return group;
  group.appendChild(
    svgEl("animateTransform", {
      attributeName: "transform",
      type: "rotate",
      from: `${reverse ? 360 : 0} 500 500`,
      to: `${reverse ? 0 : 360} 500 500`,
      dur: `${seconds}s`,
      repeatCount: "indefinite",
    })
  );
  return group;
}

function buildRingsOverlay() {
  const svg = svgEl("svg", { viewBox: "0 0 1000 1000", preserveAspectRatio: "xMidYMid meet" });
  svg.classList.add("scifi-rings");
  const stroke = { fill: "none", stroke: "#02EEFF", "vector-effect": "non-scaling-stroke" };

  // Static frame: outer dotted ring, faint inner rings, crosshair
  svg.appendChild(svgEl("circle", { cx: 500, cy: 500, r: 490, ...stroke, "stroke-opacity": 0.22, "stroke-dasharray": "1 6" }));
  svg.appendChild(svgEl("circle", { cx: 500, cy: 500, r: 210, ...stroke, "stroke-opacity": 0.1 }));
  svg.appendChild(svgEl("circle", { cx: 500, cy: 500, r: 120, ...stroke, "stroke-opacity": 0.14, "stroke-dasharray": "2 6" }));
  svg.appendChild(svgEl("line", { x1: 500, y1: 30, x2: 500, y2: 970, ...stroke, "stroke-opacity": 0.06 }));
  svg.appendChild(svgEl("line", { x1: 30, y1: 500, x2: 970, y2: 500, ...stroke, "stroke-opacity": 0.06 }));
  svg.appendChild(svgEl("circle", { cx: 500, cy: 500, r: 5, ...stroke, "stroke-opacity": 0.4 }));

  // Ring A: graduated bezel with ticks (slow clockwise)
  const bezel = svgEl("g");
  bezel.appendChild(svgEl("circle", { cx: 500, cy: 500, r: 440, ...stroke, "stroke-opacity": 0.16 }));
  for (let deg = 0; deg < 360; deg += 3) {
    const major = deg % 30 === 0;
    const rad = (deg * Math.PI) / 180;
    const r1 = 440;
    const r2 = major ? 468 : 450;
    bezel.appendChild(
      svgEl("line", {
        x1: 500 + r1 * Math.cos(rad), y1: 500 + r1 * Math.sin(rad),
        x2: 500 + r2 * Math.cos(rad), y2: 500 + r2 * Math.sin(rad),
        ...stroke, "stroke-opacity": major ? 0.32 : 0.12,
      })
    );
  }
  svg.appendChild(spinning(bezel, 160));

  // Ring B: segmented arcs (counter-clockwise)
  const segs = svgEl("g");
  for (const [a, b] of [[8, 70], [96, 150], [178, 262], [290, 340]]) {
    segs.appendChild(svgEl("path", { d: ringArc(360, a, b), ...stroke, "stroke-opacity": 0.24, "stroke-width": 1.5 }));
  }
  svg.appendChild(spinning(segs, 90, true));

  // Ring C: inner short arcs (faster clockwise)
  const inner = svgEl("g");
  for (const [a, b] of [[0, 40], [120, 160], [240, 280]]) {
    inner.appendChild(svgEl("path", { d: ringArc(280, a, b), ...stroke, "stroke-opacity": 0.3, "stroke-width": 2 }));
  }
  svg.appendChild(spinning(inner, 48));

  // Radar sweep wedge
  const sweepGrad = svgEl("linearGradient", { id: "ring-sweep", x1: 0, y1: 0, x2: 1, y2: 0 });
  sweepGrad.appendChild(svgEl("stop", { offset: "0%", "stop-color": "#02EEFF", "stop-opacity": 0 }));
  sweepGrad.appendChild(svgEl("stop", { offset: "100%", "stop-color": "#02EEFF", "stop-opacity": 0.09 }));
  const defs = svgEl("defs");
  defs.appendChild(sweepGrad);
  svg.insertBefore(defs, svg.firstChild);
  const sweep = svgEl("g");
  sweep.appendChild(svgEl("path", { d: `M 500 500 L 500 60 ${ringArc(440, 0, 32).replace(/^M [^A]+/, "")} Z`, fill: "url(#ring-sweep)" }));
  svg.appendChild(spinning(sweep, 14));

  const dLat = 0.16;
  const dLng = dLat / Math.cos((BLR_CENTER[0] * Math.PI) / 180);
  const bounds = [
    [BLR_CENTER[0] - dLat, BLR_CENTER[1] - dLng],
    [BLR_CENTER[0] + dLat, BLR_CENTER[1] + dLng],
  ];
  const overlay = L.svgOverlay(svg, bounds, { pane: "ringsPane", interactive: false }).addTo(map);
  const syncRingVisibility = () => {
    svg.style.display = map.getZoom() >= 15 ? "none" : "";
  };
  map.on("zoomend", syncRingVisibility);
  syncRingVisibility();
  return overlay;
}

buildRingsOverlay();

/* ---------- Gradient route renderer (#02EEFF → #7FA0FF → #4B64BF) ---------- */
const routeRenderer = L.svg({ pane: "routePane", padding: 0.5 }).addTo(map);
const routeDefs = svgEl("defs");
routeRenderer._container.insertBefore(routeDefs, routeRenderer._container.firstChild);
const routeGradients = new Map(); // gradientId -> { el, from, to }
const ROUTE_STOPS = [
  ["0%", "#02EEFF"],
  ["50%", "#7FA0FF"],
  ["100%", "#4B64BF"],
];

function placeRouteGradient(entry) {
  const p1 = map.latLngToLayerPoint(entry.from);
  const p2 = map.latLngToLayerPoint(entry.to);
  entry.el.setAttribute("x1", p1.x);
  entry.el.setAttribute("y1", p1.y);
  entry.el.setAttribute("x2", p2.x);
  entry.el.setAttribute("y2", p2.y);
}

function upsertRouteGradient(id, from, to) {
  let entry = routeGradients.get(id);
  if (!entry) {
    const el = svgEl("linearGradient", { id, gradientUnits: "userSpaceOnUse" });
    for (const [offset, color] of ROUTE_STOPS) el.appendChild(svgEl("stop", { offset, "stop-color": color }));
    routeDefs.appendChild(el);
    entry = { el };
    routeGradients.set(id, entry);
  }
  entry.from = from;
  entry.to = to;
  placeRouteGradient(entry);
}

function pruneRouteGradients(liveIds) {
  for (const [id, entry] of routeGradients.entries()) {
    if (!liveIds.has(id)) {
      entry.el.remove();
      routeGradients.delete(id);
    }
  }
}

// Layer-point coordinates change on zoom; re-anchor every gradient so it stays aligned with its route.
map.on("zoomend viewreset", () => routeGradients.forEach(placeRouteGradient));

/* ---------- Soft pulse glow under CRITICAL camps / SOS sites ---------- */
const glowMarkers = new Map(); // key -> marker (persistent, so the CSS pulse never restarts)
const glowIcon = L.divIcon({
  className: "",
  html: `<div class="crit-glow"><span class="core"></span><span class="ring"></span><span class="ring r2"></span></div>`,
  iconSize: [96, 96],
  iconAnchor: [48, 48],
});

function renderCriticalGlows(world, nodeById) {
  const campById = new Map(world.camps.map((c) => [c.id, c]));
  const spots = new Map();
  for (const o of world.orders || []) {
    if (o.medical_urgency !== "critical" || o.status === "delivered" || o.status === "rejected") continue;
    const camp = o.camp_id ? campById.get(o.camp_id) : null;
    if (camp) {
      spots.set(`camp:${camp.id}`, [camp.lat, camp.lng]);
    } else if (nodeById.has(o.target_node)) {
      const n = nodeById.get(o.target_node);
      spots.set(`node:${n.id}`, [n.lat, n.lng]);
    }
  }
  for (const [key, latlng] of spots.entries()) {
    if (!glowMarkers.has(key)) {
      const m = L.marker(latlng, { icon: glowIcon, pane: "glowPane", interactive: false, keyboard: false });
      m.addTo(layers.glows);
      glowMarkers.set(key, m);
    }
  }
  for (const [key, marker] of glowMarkers.entries()) {
    if (!spots.has(key)) {
      layers.glows.removeLayer(marker);
      glowMarkers.delete(key);
    }
  }
}

const vehicleMarkers = new Map();
let currentWorld = null;
let sseSource = null;
let lastFeedSig = "";
let lastOrdersSig = "";

const AGENT_COLORS = {
  CoordinatorAgent: "#22C55E",
  HazardAgent: "#EF4444",
  RouteAgent: "#3B82F6",
  IntakeAgent: "#F59E0B",
  InventoryAgent: "#10B981",
  FleetAgent: "#A855F7",
  System: "#8B9199",
};

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function makeDivIcon(cls, text) {
  return L.divIcon({
    className: "",
    html: `<div class="marker-badge ${cls}">${esc(text)}</div>`,
    iconSize: [24, 24],
    iconAnchor: [12, 12],
  });
}

// Static layers (roads, junctions, hazards, warehouses, camps) are redrawn only when their data
// changes; trucks and routes update on every tick. Keeps the map smooth with frequent updates.
const layerSigs = {};
function layerChanged(key, sig) {
  if (layerSigs[key] === sig) return false;
  layerSigs[key] = sig;
  return true;
}

function renderMap(world) {
  const nodeById = new Map(world.nodes.map((n) => [n.id, n]));
  const blockedCount = world.edges.filter((e) => e.blocked).length;

  // Road edges
  if (layerChanged("edges", `${themeColors.road}|${world.edges.map((e) => (e.blocked ? e.id : "")).join(",")}`)) {
    layers.edges.clearLayers();
    for (const edge of world.edges) {
      const a = nodeById.get(edge.from);
      const b = nodeById.get(edge.to);
      if (!a || !b) continue;

      const poly = L.polyline(
        [
          [a.lat, a.lng],
          [b.lat, b.lng],
        ],
        edge.blocked
          ? { color: "#E5484D", weight: 3.5, dashArray: "6 6", opacity: 0.95 }
          : { color: themeColors.road, weight: 1.5, opacity: 0.8 }
      );
      poly.bindPopup(
        `<strong>${esc(edge.name)}</strong><br/>Distance: ${edge.distance_km} km<br/>Type: ${
          edge.is_bridge ? "Bridge / Flyover" : "Road"
        }<br/>Status: ${edge.blocked ? `BLOCKED (${esc(edge.blocked_reason || "Hazard")})` : "Open"}`
      );
      poly.addTo(layers.edges);
    }
  }

  // Road nodes
  if (layerChanged("nodes", `${themeColors.nodeFill}|${themeColors.nodeStroke}|${world.nodes.length}`)) {
    layers.nodes.clearLayers();
    for (const node of world.nodes) {
      L.circleMarker([node.lat, node.lng], {
        radius: 3,
        color: themeColors.nodeStroke,
        fillColor: themeColors.nodeFill,
        fillOpacity: 0.8,
        weight: 1,
      })
        .bindTooltip(`${node.name} (${node.id})`, { direction: "top" })
        .addTo(layers.nodes);
    }
  }

  // Hazard zones
  if (layerChanged("hazards", (world.hazards || []).map((h) => h.id).join(","))) {
    layers.hazards.clearLayers();
    for (const h of world.hazards || []) {
      L.circle([h.lat, h.lng], {
        radius: h.radius_m,
        color: "#EF4444",
        fillColor: "#EF4444",
        fillOpacity: 0.18,
        weight: 1.5,
      })
        .bindPopup(`<strong>${esc(h.name)}</strong><br/>${esc(h.description)}`)
        .addTo(layers.hazards);
    }
  }

  // Warehouses
  if (layerChanged("warehouses", JSON.stringify(world.warehouses.map((w) => [w.stock, w.reserved])))) {
    layers.warehouses.clearLayers();
    world.warehouses.forEach((w, idx) => {
      const s = w.stock;
      const r = w.reserved;
      const marker = L.marker([w.lat, w.lng], {
        icon: makeDivIcon("marker-warehouse", `W${idx + 1}`),
        zIndexOffset: 200,
        title: `Warehouse: ${w.name}`,
      });
      marker.bindPopup(
        `<strong>${esc(w.name)}</strong><br/>
         Water: ${s.water} (res ${r.water})<br/>
         Food: ${s.food} (res ${r.food})<br/>
         Medicine: ${s.medicine} (res ${r.medicine})<br/>
         Blankets: ${s.blankets} (res ${r.blankets})`
      );
      marker.addTo(layers.warehouses);
    });
  }

  // Camps
  if (layerChanged("camps", world.camps.map((c) => `${c.id}:${c.people}`).join(","))) {
    layers.camps.clearLayers();
    world.camps.forEach((c, idx) => {
      const marker = L.marker([c.lat, c.lng], {
        icon: makeDivIcon("marker-camp", `C${idx + 1}`),
        zIndexOffset: 150,
        title: `Relief camp: ${c.name}, ${c.people} people`,
      });
      marker.bindPopup(
        `<strong>${esc(c.name)}</strong><br/>
         People: <b>${c.people}</b><br/>
         Needs — Water: ${c.needs.water}, Food: ${c.needs.food}, Med: ${c.needs.medicine}, Blankets: ${c.needs.blankets}`
      );
      marker.addTo(layers.camps);
    });
  }

  // Vehicles + active routes (offset slightly when sharing exact coordinates with warehouses/other idle trucks)
  layers.routes.clearLayers();
  const seenVeh = new Set();
  const liveGradientIds = new Set();
  const occupiedSpots = new Map();
  for (const w of world.warehouses) {
    occupiedSpots.set(`${w.lat.toFixed(4)},${w.lng.toFixed(4)}`, 1);
  }
  for (const c of world.camps) {
    const key = `${c.lat.toFixed(4)},${c.lng.toFixed(4)}`;
    occupiedSpots.set(key, (occupiedSpots.get(key) || 0) + 1);
  }

  world.vehicles.forEach((v, idx) => {
    seenVeh.add(v.id);
    const label = `V${idx + 1}`;
    const icon = makeDivIcon(`marker-vehicle ${v.status}`, label);
    const phaseLine = v.phase ? `<br/>Phase: <b>${esc(v.phase)}</b>` : "";
    const tooltipText = v.phase ? `${v.name} — ${v.phase}` : `${v.name} (${v.status})`;
    const popupHtml = `<strong>${esc(v.name)}</strong><br/>Capacity: ${v.capacity} units<br/>Status: ${esc(v.status)}${phaseLine}<br/>Node: ${esc(v.current_node)}`;

    let displayLat = v.lat;
    let displayLng = v.lng;
    if (v.status !== "en_route") {
      const spotKey = `${v.lat.toFixed(4)},${v.lng.toFixed(4)}`;
      const count = occupiedSpots.get(spotKey) || 0;
      occupiedSpots.set(spotKey, count + 1);
      if (count > 0) {
        const angle = (count * 2.1);
        displayLat = v.lat + Math.sin(angle) * 0.0026;
        displayLng = v.lng + Math.cos(angle) * 0.0026;
      }
    }

    if (vehicleMarkers.has(v.id)) {
      const m = vehicleMarkers.get(v.id);
      m.setLatLng([displayLat, displayLng]);
      m.options.title = `Truck: ${tooltipText}`;
      m.setIcon(icon);
      m.setPopupContent(popupHtml);
      m.setTooltipContent(tooltipText);
    } else {
      const m = L.marker([displayLat, displayLng], { icon, zIndexOffset: 300, title: `Truck: ${tooltipText}` }).addTo(layers.vehicles);
      m.bindPopup(popupHtml);
      m.bindTooltip(tooltipText, { direction: "top" });
      vehicleMarkers.set(v.id, m);
    }

    if (v.route_coords && v.route_coords.length >= 2) {
      const idxSeg = Math.min(v.route_segment_index || 0, v.route_coords.length - 1);
      const remainingCoords = [[v.lat, v.lng], ...v.route_coords.slice(idxSeg + 1)];
      if (remainingCoords.length >= 2) {
        const gid = `rg-${String(v.id).replace(/[^a-zA-Z0-9_-]/g, "_")}`;
        upsertRouteGradient(gid, remainingCoords[0], remainingCoords[remainingCoords.length - 1]);
        liveGradientIds.add(gid);
        const routeStyle = {
          renderer: routeRenderer,
          color: `url(#${gid})`,
          lineCap: "round",
          lineJoin: "round",
          interactive: false,
        };
        // Soft halo + thin core line
        L.polyline(remainingCoords, { ...routeStyle, weight: 7, opacity: 0.14 }).addTo(layers.routes);
        L.polyline(remainingCoords, { ...routeStyle, weight: 2.25, opacity: 1 }).addTo(layers.routes);
      }
    }
  });
  pruneRouteGradients(liveGradientIds);
  renderCriticalGlows(world, nodeById);

  for (const [vid, marker] of vehicleMarkers.entries()) {
    if (!seenVeh.has(vid)) {
      layers.vehicles.removeLayer(marker);
      vehicleMarkers.delete(vid);
    }
  }

  // Header plain-text stats & LLM status dot
  const statsText = `${world.nodes.length} nodes · ${world.warehouses.length} warehouses · ${world.camps.length} camps · ${world.vehicles.length} trucks · ${blockedCount} blocked`;
  document.getElementById("m-stats").textContent = statsText;

  const llmDot = document.getElementById("llm-dot");
  llmDot.classList.toggle("ok", Boolean(world.gemini_configured));
  llmDot.classList.toggle("err", !world.gemini_configured);
  llmDot.title = world.gemini_configured ? "LLM: Gemini connected" : "LLM: Rule-based fallback";
  document.getElementById("llm-label").textContent = world.gemini_configured ? "Gemini" : "Fallback";

  if (world.weather && world.weather.fetched_at) {
    const rain = Number(world.weather.rain_mm ?? world.weather.precipitation_mm ?? 0).toFixed(1);
    const temp = world.weather.temperature_c !== null ? ` · ${world.weather.temperature_c}°C` : "";
    document.getElementById("m-weather").textContent = `${rain} mm rain${temp}`;
  } else {
    document.getElementById("m-weather").textContent = "Weather unavailable";
  }

  // Impact: people-served ring + KPI tiles
  const imp = world.impact || {};
  const served = Number(imp.people_served ?? 0);
  document.getElementById("imp-people").textContent = served.toLocaleString();
  document.getElementById("imp-delivered").textContent = imp.delivered ?? 0;
  document.getElementById("imp-transit").textContent = imp.in_transit ?? 0;
  document.getElementById("imp-rerouted").textContent = imp.rerouted ?? 0;
  renderPeopleRing(world, served);
  renderSupplies(world);

  // Mode toggle UI
  for (const [id, on] of [["mode-auto", Boolean(world.auto_mode)], ["mode-approve", !world.auto_mode]]) {
    const btn = document.getElementById(id);
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-pressed", String(on));
  }
}

const RING_CIRCUMFERENCE = 2 * Math.PI * 78;

function renderPeopleRing(world, served) {
  // People in need = every camp + each distinct SOS call (split "(Remaining)" orders count once).
  let total = world.camps.reduce((sum, c) => sum + (c.people || 0), 0);
  const sosSeen = new Set();
  for (const o of world.orders || []) {
    if (o.source !== "sos_intake") continue;
    const key = o.raw_sos || o.location_name.replace(" (Remaining)", "");
    if (sosSeen.has(key)) continue;
    sosSeen.add(key);
    total += o.people || 0;
  }
  const pct = total > 0 ? Math.min(100, (served / total) * 100) : 0;
  const ringEl = document.getElementById("ring-progress");
  ringEl.style.strokeDashoffset = String(RING_CIRCUMFERENCE * (1 - pct / 100));
  ringEl.style.opacity = pct > 0 ? "1" : "0"; // a 0-length round-capped dash would show as a dot
  document.getElementById("ring-pct").textContent = `${pct.toFixed(pct > 0 && pct < 10 ? 1 : 0)}% reached`;
  document.getElementById("ring-goal").textContent = `of ${total.toLocaleString()} people in need`;
  document
    .getElementById("ring-summary")
    .setAttribute("aria-label", `People served: ${served.toLocaleString()} of ${total.toLocaleString()} people in need (${Math.round(pct)}%)`);
}

let lastSuppliesSig = "";
const STOCK_KEYS = ["water", "food", "medicine", "blankets"];
const PHASE_LABEL = { idle: "Idle", en_route: "En route", blocked: "Blocked" };

function renderSupplies(world) {
  const sig =
    world.warehouses.map((w) => `${w.id}:${STOCK_KEYS.map((k) => w.stock[k] - w.reserved[k]).join(",")}`).join("|") +
    "#" +
    world.vehicles.map((v) => `${v.id}:${v.status}:${v.phase}`).join("|");
  if (sig === lastSuppliesSig) return;
  lastSuppliesSig = sig;

  const avail = (w, k) => Math.max(0, (w.stock[k] || 0) - (w.reserved[k] || 0));
  const maxVal = Math.max(1, ...world.warehouses.flatMap((w) => STOCK_KEYS.map((k) => w.stock[k] || 0)));
  let total = 0;

  document.getElementById("stock-chart").innerHTML = world.warehouses
    .map((w) => {
      const bars = STOCK_KEYS.map((k) => {
        const val = avail(w, k);
        total += val;
        const h = Math.max(2, Math.round((val / maxVal) * 100));
        return `<span class="bar ${k}" style="height:${h}%" title="${esc(w.name)} · ${k}: ${val.toLocaleString()} available"></span>`;
      }).join("");
      const short = w.name.split(/\s+/)[0];
      return `<div class="stock-group"><div class="stock-bars">${bars}</div><div class="stock-name" title="${esc(w.name)}">${esc(short)}</div></div>`;
    })
    .join("");
  document.getElementById("stock-total").textContent = `${total.toLocaleString()} units`;
  document.getElementById("stock-chart").setAttribute(
    "aria-label",
    "Unreserved stock. " +
      world.warehouses
        .map((w) => `${w.name}: ${STOCK_KEYS.map((k) => `${k} ${avail(w, k).toLocaleString()}`).join(", ")}`)
        .join(". ")
  );

  document.getElementById("fleet-list").innerHTML = world.vehicles
    .map((v) => {
      const status = v.phase || PHASE_LABEL[v.status] || v.status;
      return `
        <div class="fleet-item" role="listitem" title="${esc(v.name)} · capacity ${v.capacity}">
          <span class="fleet-dot ${esc(v.status)}" aria-hidden="true"></span>
          <span class="fleet-text">
            <span class="fleet-name">${esc(v.name)}</span>
            <span class="fleet-status">${esc(status)} · cap ${v.capacity}</span>
          </span>
        </div>`;
    })
    .join("");
}

/** Announce an action result to screen readers via the polite live region. */
function announce(message) {
  const el = document.getElementById("announcer");
  el.textContent = "";
  window.setTimeout(() => {
    el.textContent = message;
  }, 50);
}

function setButtonLabel(btn, text) {
  const label = btn.querySelector(".btn-label");
  if (label) label.textContent = text;
  else btn.textContent = text;
}

function openWhyModal(orderId) {
  if (!currentWorld) return;
  const order = (currentWorld.orders || []).find((o) => o.id === orderId);
  if (!order) return;

  const wh = currentWorld.warehouses.find((w) => w.id === order.assigned_warehouse_id);
  const veh = currentWorld.vehicles.find((v) => v.id === order.assigned_vehicle_id);

  document.getElementById("why-title").textContent = `Why? — ${order.location_name}`;
  const traceHtml = (order.agent_trace || []).length
    ? `<ul class="trace-list">${order.agent_trace.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>`
    : `<div class="empty-state">No trace steps recorded yet.</div>`;

  document.getElementById("why-body").innerHTML = `
    <div class="why-reason">${esc(order.coordinator_reason || "Pending coordinator assignment.")}</div>
    <p class="why-meta">
      Priority: ${esc(order.medical_urgency.toUpperCase())} ·
      People: ${order.people} ·
      Warehouse: ${esc(wh ? wh.name : order.assigned_warehouse_id || "—")} ·
      Vehicle: ${esc(veh ? veh.name : order.assigned_vehicle_id || "—")} ·
      Distance: ${order.route_distance_km || 0} km
      ${order.delivery_phase ? `· Phase: ${esc(order.delivery_phase)}` : ""}
      ${order.reroute_count ? `· Reroutes: ${order.reroute_count}` : ""}
    </p>
    ${order.raw_sos ? `<p class="why-sos">Original SOS: ${esc(order.raw_sos)}</p>` : ""}
    <h4 class="why-h4">Multi-Agent Trace</h4>
    ${traceHtml}
  `;
  lastFocusBeforeModal = document.activeElement;
  document.getElementById("why-modal").classList.remove("hidden");
  document.getElementById("why-close").focus();
}

let lastFocusBeforeModal = null;
function closeWhyModal() {
  const modal = document.getElementById("why-modal");
  if (modal.classList.contains("hidden")) return;
  modal.classList.add("hidden");
  if (lastFocusBeforeModal && document.contains(lastFocusBeforeModal)) lastFocusBeforeModal.focus();
}

function itemChipsHtml(items) {
  const parts = [
    ["Water", items.water],
    ["Food", items.food],
    ["Medicine", items.medicine],
    ["Blankets", items.blankets],
  ]
    .filter(([, n]) => n > 0)
    .map(([label, n]) => `<span class="item-chip">${label} <b>${Number(n).toLocaleString()}</b></span>`);
  return parts.length ? `<div class="item-chips">${parts.join("")}</div>` : "";
}

function renderSidebar(world) {
  const feedEl = document.getElementById("agent-feed");
  const events = world.events || [];
  const feedSig = events.map((e) => e.id).join(",");
  if (events.length > 0 && feedSig !== lastFeedSig) {
    lastFeedSig = feedSig;
    feedEl.innerHTML = events
      .map((ev) => {
        const time = new Date(ev.timestamp).toLocaleTimeString([], {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        });
        const dotColor = AGENT_COLORS[ev.agent] || "#8B9199";
        const name = String(ev.agent || "").replace(/Agent$/, "") || "System";
        const initials = name.slice(0, 2).toUpperCase();
        return `
          <div class="feed-entry">
            <span class="agent-avatar" style="--agent: ${esc(dotColor)};">${esc(initials)}</span>
            <div>
              <div class="feed-head">
                <span class="feed-agent-name">${esc(name)}</span>
                <span class="feed-time">${esc(time)}</span>
              </div>
              <div class="feed-msg">${esc(ev.detail)}</div>
            </div>
          </div>
        `;
      })
      .join("");
  }

  const ordersCountEl = document.getElementById("orders-count");
  const ordersListEl = document.getElementById("orders-list");
  const orders = world.orders || [];

  const ordersSig = orders.length
    ? orders
        .map(
          (o) =>
            `${o.id}:${o.status}:${o.approval_status}:${o.delivery_phase}:${o.assigned_vehicle_id}:${o.proposed_vehicle_id}:${o.proposed_warehouse_id}:${o.reroute_count}:${o.items.water + o.items.food + o.items.medicine + o.items.blankets}`
        )
        .join("|")
    : `camps:${world.camps.map((c) => `${c.id}:${c.needs.water + c.needs.food + c.needs.medicine + c.needs.blankets}`).join("|")}`;

  if (ordersSig === lastOrdersSig) {
    return;
  }
  lastOrdersSig = ordersSig;

  if (orders.length === 0) {
    ordersCountEl.textContent = `${world.camps.length} camps`;
    ordersListEl.innerHTML = world.camps
      .map(
        (c) => `
        <div class="order-item" role="listitem">
          <div class="order-top">
            <span class="order-title">${esc(c.name)}</span>
            <span class="order-people">${c.people} people</span>
          </div>
          ${itemChipsHtml(c.needs)}
        </div>`
      )
      .join("");
    return;
  }

  const whMap = new Map(world.warehouses.map((w) => [w.id, w.name]));
  const vehObjMap = new Map(world.vehicles.map((v) => [v.id, v]));
  const vehMap = new Map(world.vehicles.map((v) => [v.id, v.name]));
  const statusWeight = { in_transit: 0, blocked: 1, pending: 2, assigned: 3, delivered: 4, rejected: 5 };
  const urgencyWeight = { critical: 0, high: 1, medium: 2, low: 3 };

  const sorted = [...orders].sort(
    (a, b) =>
      (statusWeight[a.status] ?? 9) - (statusWeight[b.status] ?? 9) ||
      (urgencyWeight[a.medical_urgency] ?? 9) - (urgencyWeight[b.medical_urgency] ?? 9) ||
      b.people - a.people
  );

  ordersCountEl.textContent = `${orders.length} orders`;
  ordersListEl.innerHTML = sorted
    .map((o) => {
      const whName = whMap.get(o.assigned_warehouse_id) || "Unassigned";
      const vehName = vehMap.get(o.assigned_vehicle_id) || "Waiting vehicle";
      const sosBadge = o.source === "sos_intake" ? `<span class="pill pill-sos">From SOS</span>` : "";
      const phaseBadge =
        o.status === "in_transit" && o.delivery_phase
          ? `<span class="pill pill-phase">${esc(o.delivery_phase)}</span>`
          : "";

      let proposedHtml = "";
      if (o.status === "pending" && o.approval_status === "pending_approval") {
        if (o.proposed_vehicle_id && o.proposed_warehouse_id) {
          const pVeh = vehObjMap.get(o.proposed_vehicle_id);
          const pWh = whMap.get(o.proposed_warehouse_id) || o.proposed_warehouse_id;
          const pVehLabel = pVeh ? `${pVeh.name} (cap ${pVeh.capacity})` : o.proposed_vehicle_id;
          const pDist =
            o.proposed_distance_km !== null && o.proposed_distance_km !== undefined
              ? `${o.proposed_distance_km} km`
              : "—";
          proposedHtml = `<div class="proposed-plan">Proposed: ${esc(pVehLabel)} · ${esc(pWh)} · ${esc(pDist)}</div>`;
        } else {
          proposedHtml = `<div class="proposed-plan">Proposed: Waiting for next available vehicle</div>`;
        }
      }

      const approvalBtns =
        o.status === "pending" && o.approval_status === "pending_approval"
          ? `<button type="button" class="btn-inline accept" data-accept-id="${esc(o.id)}" aria-label="Accept plan for ${esc(o.location_name)}">Accept</button>
             <button type="button" class="btn-inline reject" data-reject-id="${esc(o.id)}" aria-label="Reject plan for ${esc(o.location_name)}">Reject</button>`
          : "";
      const whyBtn =
        o.coordinator_reason || (o.agent_trace && o.agent_trace.length)
          ? `<button type="button" class="btn-inline" data-why-id="${esc(o.id)}" aria-label="Why this plan for ${esc(o.location_name)}?">Why?</button>`
          : "";

      const statusText = o.status.replace("_", " ");
      return `
        <div class="order-item" role="listitem">
          <div class="order-top">
            <span class="order-title">${esc(o.location_name)}</span>
            <span class="order-people">${o.people} people</span>
          </div>
          ${itemChipsHtml(o.items)}
          <div class="order-tags">
            <span class="pill pill-${esc(o.medical_urgency)}">${esc(o.medical_urgency)}</span>
            ${sosBadge}
            ${phaseBadge}
          </div>
          ${proposedHtml}
          <div class="order-foot">
            <span class="order-meta">
              <span class="status status-${esc(o.status)}">${esc(statusText.charAt(0).toUpperCase() + statusText.slice(1))}</span>
              · ${esc(vehName)} · ${esc(whName)}
            </span>
            <span class="row-actions">
              ${approvalBtns}
              ${whyBtn}
            </span>
          </div>
        </div>
      `;
    })
    .join("");
}

async function postOrderAction(id, action) {
  const res = await fetch(api(`/api/orders/${encodeURIComponent(id)}/${action}`), { method: "POST" });
  if (!res.ok) return;
  const data = await res.json();
  if (data.world) applyWorld(data.world);
  announce(action === "accept" ? "Plan accepted, dispatching." : "Plan rejected, next-best plan proposed.");
}

// One delegated handler instead of re-binding listeners on every re-render.
document.getElementById("orders-list").addEventListener("click", (e) => {
  const btn = e.target.closest("button");
  if (!btn) return;
  if (btn.dataset.whyId) openWhyModal(btn.dataset.whyId);
  else if (btn.dataset.acceptId) postOrderAction(btn.dataset.acceptId, "accept");
  else if (btn.dataset.rejectId) postOrderAction(btn.dataset.rejectId, "reject");
});

function applyWorld(world) {
  currentWorld = world;
  renderMap(world);
  renderSidebar(world);
}

async function fetchWorld() {
  const res = await fetch(api("/api/world"));
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  applyWorld(await res.json());
}

function connectStream() {
  if (sseSource) sseSource.close();
  sseSource = new EventSource(api("/api/stream"));
  sseSource.onopen = () => setLiveStatus("Live", true);
  sseSource.onmessage = (evt) => {
    try {
      applyWorld(JSON.parse(evt.data));
    } catch (e) {
      console.error("SSE parse error", e);
    }
  };
  sseSource.onerror = () => setLiveStatus("Reconnecting", false);
}

document.getElementById("btn-seed-orders").addEventListener("click", async () => {
  const res = await fetch(api("/api/orders/seed"), { method: "POST" });
  if (res.ok) {
    const data = await res.json();
    if (data.world) applyWorld(data.world);
  }
});

document.getElementById("btn-dispatch").addEventListener("click", async () => {
  const btn = document.getElementById("btn-dispatch");
  btn.disabled = true;
  setButtonLabel(btn, "Coordinating…");
  try {
    const res = await fetch(api("/api/coordinator/run"), { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      if (data.world) applyWorld(data.world);
      announce(`Coordinator dispatched ${(data.dispatched || []).length} deliveries.`);
    }
  } finally {
    btn.disabled = false;
    setButtonLabel(btn, "Dispatch Relief");
  }
});

document.getElementById("btn-trigger-flood").addEventListener("click", async () => {
  const btn = document.getElementById("btn-trigger-flood");
  btn.disabled = true;
  try {
    const res = await fetch(api("/api/triggers/flood"), { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      if (data.world) applyWorld(data.world);
      announce("Flood zone created. Affected trucks are rerouting.");
    }
  } finally {
    btn.disabled = false;
  }
});

document.getElementById("btn-collapse-bridge").addEventListener("click", async () => {
  const btn = document.getElementById("btn-collapse-bridge");
  btn.disabled = true;
  try {
    const res = await fetch(api("/api/triggers/collapse-bridge"), { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      if (data.world) applyWorld(data.world);
      announce("Road collapsed. Affected trucks are rerouting.");
    }
  } finally {
    btn.disabled = false;
  }
});

document.getElementById("btn-reset").addEventListener("click", async () => {
  const res = await fetch(api("/api/reset"), { method: "POST" });
  if (res.ok) {
    const data = await res.json();
    applyWorld(data);
    announce("World reset to the starting state.");
    if (!data.weather || !data.weather.fetched_at || data.weather.unavailable) {
      syncWeatherFromBrowser();
    }
  }
});

async function syncWeatherFromBrowser() {
  const weatherEl = document.getElementById("m-weather");
  const prevText = weatherEl.textContent;
  try {
    const omUrl =
      "https://api.open-meteo.com/v1/forecast?latitude=12.9716&longitude=77.5946" +
      "&current=temperature_2m,precipitation,rain,weather_code,wind_speed_10m&timezone=Asia%2FKolkata";
    const omRes = await fetch(omUrl, { signal: AbortSignal.timeout(8000) });
    if (omRes.ok) {
      const omData = await omRes.json();
      const cur = omData.current || {};
      const reportRes = await fetch(api("/api/weather/check"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          temperature_c: cur.temperature_2m ?? null,
          precipitation_mm: cur.precipitation ?? 0,
          rain_mm: cur.rain ?? 0,
          wind_speed_kmh: cur.wind_speed_10m ?? null,
          weather_code: cur.weather_code ?? null,
        }),
      });
      if (reportRes.ok) {
        const data = await reportRes.json();
        if (data.world) applyWorld(data.world);
        return;
      }
    }
  } catch (_err) {
    // Fall through to backend weather backup
  }

  try {
    const res = await fetch(api("/api/weather/check"), { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      if (data.world) applyWorld(data.world);
      return;
    }
  } catch (_err) {
    // Never break the app on weather failure
  }
  if (!currentWorld?.weather?.fetched_at) {
    weatherEl.textContent = "Weather unavailable";
  } else {
    weatherEl.textContent = prevText;
  }
}

document.getElementById("weather-pill").addEventListener("click", () => {
  syncWeatherFromBrowser();
});

async function setDispatchMode(autoMode) {
  const res = await fetch(api("/api/settings/mode"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ auto_mode: autoMode }),
  });
  if (res.ok) {
    const data = await res.json();
    if (data.world) applyWorld(data.world);
    announce(autoMode ? "Auto dispatch mode on." : "Approve mode on. Review each plan before dispatch.");
  }
}

document.getElementById("mode-auto").addEventListener("click", () => setDispatchMode(true));
document.getElementById("mode-approve").addEventListener("click", () => setDispatchMode(false));

const sosForm = document.getElementById("sos-form");
const sosInput = document.getElementById("sos-input");

sosInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    sosForm.requestSubmit();
  }
});

sosForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = document.getElementById("btn-send-sos");
  const message = sosInput.value.trim();
  if (!message) return;

  btn.disabled = true;
  setButtonLabel(btn, "Parsing…");
  try {
    const res = await fetch(api("/api/sos"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
    });
    if (res.ok) {
      const data = await res.json();
      sosInput.value = "";
      if (data.world) applyWorld(data.world);
      const sos = data.sos || {};
      announce(`SOS received: ${sos.location_name || "new order"}, ${sos.people || 0} people, ${sos.medical_urgency || ""} urgency.`);
    } else {
      announce("SOS could not be processed. Please check the message and try again.");
    }
  } finally {
    btn.disabled = false;
    setButtonLabel(btn, "Send SOS");
  }
});

document.querySelectorAll(".sample-chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    sosInput.value = chip.getAttribute("data-sos") || "";
    sosInput.focus();
  });
});

document.getElementById("why-close").addEventListener("click", closeWhyModal);

document.getElementById("why-modal").addEventListener("click", (e) => {
  if (e.target.id === "why-modal") closeWhyModal();
});

document.addEventListener("keydown", (e) => {
  const modal = document.getElementById("why-modal");
  if (modal.classList.contains("hidden")) return;
  if (e.key === "Escape") closeWhyModal();
  if (e.key === "Tab") {
    // Keep keyboard focus inside the open dialog.
    const focusable = modal.querySelectorAll("button, [href], [tabindex]:not([tabindex='-1'])");
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  }
});

/* ---------- Theme (light/dark) + frost slider ---------- */
function storeSet(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch (_err) {
    // Storage blocked (private mode etc.): the setting just won't persist.
  }
}

function applyTheme(theme, persist = false) {
  const t = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", t);
  setBaseLayer(t);
  readThemeColors();
  if (persist) storeSet("rs-theme", t);
  const themeBtn = document.getElementById("btn-theme");
  themeBtn.setAttribute("aria-pressed", String(t === "dark"));
  themeBtn.setAttribute("aria-label", t === "dark" ? "Switch to light mode" : "Switch to dark mode");
  if (currentWorld) renderMap(currentWorld);
}

document.getElementById("btn-theme").addEventListener("click", () => {
  const isDark = document.documentElement.getAttribute("data-theme") === "dark";
  applyTheme(isDark ? "light" : "dark", true);
});

const frostInput = document.getElementById("frost-range");
frostInput.value =
  parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--frost")) || 0.35;
frostInput.addEventListener("input", () => {
  document.documentElement.style.setProperty("--frost", frostInput.value);
  storeSet("rs-frost", frostInput.value);
});

applyTheme(document.documentElement.getAttribute("data-theme"));

function setLiveStatus(text, healthy) {
  document.getElementById("sse-status").textContent = text;
  document.querySelector(".live-pill")?.classList.toggle("warn", !healthy);
}

// Render's free tier sleeps; keep retrying until the backend wakes instead of leaving a blank map.
async function boot(attempt = 1) {
  try {
    await fetchWorld();
    connectStream();
    syncWeatherFromBrowser();
  } catch (err) {
    console.warn(`Backend not reachable yet (attempt ${attempt}):`, err);
    setLiveStatus("Waking backend…", false);
    setTimeout(() => boot(attempt + 1), Math.min(2000 * attempt, 8000));
  }
}

boot();
