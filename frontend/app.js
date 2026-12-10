const map = L.map("map", { zoomControl: true }).setView([12.9716, 77.5946], 12);

L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  attribution: "&copy; OpenStreetMap contributors",
  maxZoom: 18,
}).addTo(map);

const layers = {
  edges: L.layerGroup().addTo(map),
  nodes: L.layerGroup().addTo(map),
  hazards: L.layerGroup().addTo(map),
  routes: L.layerGroup().addTo(map),
  warehouses: L.layerGroup().addTo(map),
  camps: L.layerGroup().addTo(map),
  vehicles: L.layerGroup().addTo(map),
};

const vehicleMarkers = new Map();
let currentWorld = null;
let sseSource = null;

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
    iconSize: [26, 26],
    iconAnchor: [13, 13],
  });
}

function renderMap(world) {
  const nodeById = new Map(world.nodes.map((n) => [n.id, n]));

  // Road edges
  layers.edges.clearLayers();
  let blockedCount = 0;
  for (const edge of world.edges) {
    const a = nodeById.get(edge.from);
    const b = nodeById.get(edge.to);
    if (!a || !b) continue;
    if (edge.blocked) blockedCount += 1;

    const poly = L.polyline(
      [
        [a.lat, a.lng],
        [b.lat, b.lng],
      ],
      edge.blocked
        ? { color: "#ef4444", weight: 4, dashArray: "6 6", opacity: 0.95 }
        : { color: "#64748b", weight: 2.5, opacity: 0.55 }
    );
    poly.bindPopup(
      `<strong>${esc(edge.name)}</strong><br/>Distance: ${edge.distance_km} km<br/>Type: ${
        edge.is_bridge ? "Bridge / Flyover" : "Road"
      }<br/>Status: ${edge.blocked ? `BLOCKED (${esc(edge.blocked_reason || "Hazard")})` : "Open"}`
    );
    poly.addTo(layers.edges);
  }

  // Road nodes
  layers.nodes.clearLayers();
  for (const node of world.nodes) {
    L.circleMarker([node.lat, node.lng], {
      radius: 3.5,
      color: "#94a3b8",
      fillColor: "#cbd5e1",
      fillOpacity: 0.7,
      weight: 1,
    })
      .bindTooltip(`${node.name} (${node.id})`, { direction: "top" })
      .addTo(layers.nodes);
  }

  // Hazard zones
  layers.hazards.clearLayers();
  for (const h of world.hazards || []) {
    L.circle([h.lat, h.lng], {
      radius: h.radius_m,
      color: "#ef4444",
      fillColor: "#ef4444",
      fillOpacity: 0.2,
      weight: 2,
    })
      .bindPopup(`<strong>${esc(h.name)}</strong><br/>${esc(h.description)}`)
      .addTo(layers.hazards);
  }

  // Warehouses
  layers.warehouses.clearLayers();
  world.warehouses.forEach((w, idx) => {
    const s = w.stock;
    const r = w.reserved;
    const marker = L.marker([w.lat, w.lng], {
      icon: makeDivIcon("marker-warehouse", `W${idx + 1}`),
      zIndexOffset: 200,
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

  // Camps
  layers.camps.clearLayers();
  world.camps.forEach((c, idx) => {
    const marker = L.marker([c.lat, c.lng], {
      icon: makeDivIcon("marker-camp", `C${idx + 1}`),
      zIndexOffset: 150,
    });
    marker.bindPopup(
      `<strong>${esc(c.name)}</strong><br/>
       People: <b>${c.people}</b><br/>
       Needs — Water: ${c.needs.water}, Food: ${c.needs.food}, Med: ${c.needs.medicine}, Blankets: ${c.needs.blankets}`
    );
    marker.addTo(layers.camps);
  });

  // Vehicles + active routes
  layers.routes.clearLayers();
  const seenVeh = new Set();
  world.vehicles.forEach((v, idx) => {
    seenVeh.add(v.id);
    const label = `V${idx + 1}`;
    const icon = makeDivIcon(`marker-vehicle ${v.status}`, label);
    const phaseLine = v.phase ? `<br/>Phase: <b>${esc(v.phase)}</b>` : "";
    const tooltipText = v.phase ? `${v.name} — ${v.phase}` : `${v.name} (${v.status})`;
    const popupHtml = `<strong>${esc(v.name)}</strong><br/>Capacity: ${v.capacity} units<br/>Status: ${esc(v.status)}${phaseLine}<br/>Node: ${esc(v.current_node)}`;

    if (vehicleMarkers.has(v.id)) {
      const m = vehicleMarkers.get(v.id);
      m.setLatLng([v.lat, v.lng]);
      m.setIcon(icon);
      m.setPopupContent(popupHtml);
      m.setTooltipContent(tooltipText);
    } else {
      const m = L.marker([v.lat, v.lng], { icon, zIndexOffset: 300 }).addTo(layers.vehicles);
      m.bindPopup(popupHtml);
      m.bindTooltip(tooltipText, { direction: "top" });
      vehicleMarkers.set(v.id, m);
    }

    if (v.route_coords && v.route_coords.length >= 2) {
      const idxSeg = Math.min(v.route_segment_index || 0, v.route_coords.length - 1);
      const remainingCoords = [[v.lat, v.lng], ...v.route_coords.slice(idxSeg + 1)];
      if (remainingCoords.length >= 2) {
        L.polyline(remainingCoords, {
          color: "#38bdf8",
          weight: 4.5,
          opacity: 0.9,
        }).addTo(layers.routes);
      }
    }
  });

  for (const [vid, marker] of vehicleMarkers.entries()) {
    if (!seenVeh.has(vid)) {
      layers.vehicles.removeLayer(marker);
      vehicleMarkers.delete(vid);
    }
  }

  document.getElementById("m-nodes").textContent = world.nodes.length;
  document.getElementById("m-warehouses").textContent = world.warehouses.length;
  document.getElementById("m-camps").textContent = world.camps.length;
  const enRoute = world.vehicles.filter((v) => v.status === "en_route").length;
  document.getElementById("m-vehicles").textContent = `${enRoute}/${world.vehicles.length} active`;
  document.getElementById("m-blocked").textContent = blockedCount;

  const geminiEl = document.getElementById("m-gemini");
  geminiEl.textContent = world.gemini_configured ? "Gemini" : "Fallback";
  geminiEl.style.color = world.gemini_configured ? "#10b981" : "#f59e0b";

  if (world.weather && world.weather.fetched_at) {
    const rain = Number(world.weather.rain_mm ?? world.weather.precipitation_mm ?? 0).toFixed(1);
    const temp = world.weather.temperature_c !== null ? ` · ${world.weather.temperature_c}°C` : "";
    document.getElementById("m-weather").textContent = `${rain} mm${temp}`;
  } else {
    document.getElementById("m-weather").textContent = "Weather unavailable";
  }

  // Impact counters
  const imp = world.impact || {};
  document.getElementById("imp-people").textContent = imp.people_served ?? 0;
  document.getElementById("imp-delivered").textContent = imp.delivered ?? 0;
  document.getElementById("imp-transit").textContent = imp.in_transit ?? 0;
  document.getElementById("imp-rerouted").textContent = imp.rerouted ?? 0;

  // Mode toggle UI
  document.getElementById("mode-auto").classList.toggle("active", Boolean(world.auto_mode));
  document.getElementById("mode-approve").classList.toggle("active", !world.auto_mode);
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
    <p style="margin-bottom: 10px; color: #94a3b8; font-size: 0.8rem;">
      <strong>Priority:</strong> ${esc(order.medical_urgency.toUpperCase())} ·
      <strong>People:</strong> ${order.people} ·
      <strong>Warehouse:</strong> ${esc(wh ? wh.name : order.assigned_warehouse_id || "—")} ·
      <strong>Vehicle:</strong> ${esc(veh ? veh.name : order.assigned_vehicle_id || "—")} ·
      <strong>Distance:</strong> ${order.route_distance_km || 0} km
      ${order.delivery_phase ? `· <strong>Phase:</strong> ${esc(order.delivery_phase)}` : ""}
      ${order.reroute_count ? `· <strong>Reroutes:</strong> ${order.reroute_count}` : ""}
    </p>
    ${order.raw_sos ? `<p style="margin-bottom: 10px; font-size: 0.78rem; color: #f9a8d4;"><strong>Original SOS:</strong> ${esc(order.raw_sos)}</p>` : ""}
    <h4 style="font-size: 0.8rem; text-transform: uppercase; color: #cbd5e1; margin-bottom: 6px;">Multi-Agent Trace</h4>
    ${traceHtml}
  `;
  document.getElementById("why-modal").classList.remove("hidden");
}

function renderSidebar(world) {
  const feedEl = document.getElementById("agent-feed");
  if (world.events && world.events.length > 0) {
    feedEl.innerHTML = world.events
      .map((ev) => {
        const time = new Date(ev.timestamp).toLocaleTimeString([], {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        });
        const geminiBadge = ev.used_gemini ? `<span class="gemini-tag">Gemini</span>` : "";
        return `
          <div class="feed-item ${esc(ev.level)}">
            <div class="feed-meta">
              <span><span class="feed-agent">${esc(ev.agent)}</span> · ${esc(ev.action)}${geminiBadge}</span>
              <span>${esc(time)}</span>
            </div>
            <div>${esc(ev.detail)}</div>
          </div>
        `;
      })
      .join("");
  }

  const ordersCountEl = document.getElementById("orders-count");
  const ordersListEl = document.getElementById("orders-list");
  const orders = world.orders || [];

  if (orders.length === 0) {
    ordersCountEl.textContent = `${world.camps.length} camps`;
    ordersListEl.innerHTML = world.camps
      .map(
        (c) => `
        <div class="feed-item">
          <div class="feed-meta">
            <span class="feed-agent">${esc(c.name)}</span>
            <span>${c.people} people</span>
          </div>
          <div>Needs: ${c.needs.water} water, ${c.needs.food} food, ${c.needs.medicine} med, ${c.needs.blankets} blankets</div>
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
      const items = o.items;
      const total = items.water + items.food + items.medicine + items.blankets;
      const itemParts = [
        items.water > 0 ? `W:${items.water}` : "",
        items.food > 0 ? `F:${items.food}` : "",
        items.medicine > 0 ? `M:${items.medicine}` : "",
        items.blankets > 0 ? `B:${items.blankets}` : "",
      ].filter(Boolean);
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
          const pDist = o.proposed_distance_km !== null && o.proposed_distance_km !== undefined ? `${o.proposed_distance_km} km` : "—";
          proposedHtml = `<div class="proposed-plan">Proposed: <strong>${esc(pVehLabel)}</strong> · ${esc(pWh)} · ${esc(pDist)}</div>`;
        } else {
          proposedHtml = `<div class="proposed-plan">Proposed: Waiting for next available vehicle</div>`;
        }
      }

      const approvalBtns =
        o.status === "pending" && o.approval_status === "pending_approval"
          ? `<span class="approval-actions">
               <button class="btn-accept" data-accept-id="${esc(o.id)}">Accept</button>
               <button class="btn-reject" data-reject-id="${esc(o.id)}">Reject</button>
             </span>`
          : "";
      const whyBtn =
        o.coordinator_reason || (o.agent_trace && o.agent_trace.length)
          ? `<button class="btn-why" data-why-id="${esc(o.id)}">Why?</button>`
          : "";

      return `
        <div class="order-card">
          <div class="order-top">
            <span class="order-title">${esc(o.location_name)}</span>
            <span style="display:flex; gap:4px; align-items:center; flex-wrap:wrap;">
              ${sosBadge}
              ${phaseBadge}
              <span class="pill pill-${esc(o.medical_urgency)}">${esc(o.medical_urgency)}</span>
            </span>
          </div>
          <div style="color: #94a3b8;">
            ${o.people} people · ${total} units (${itemParts.join(" ")})
          </div>
          ${proposedHtml}
          <div class="order-footer">
            <span>
              <span class="status-${esc(o.status)}">${esc(o.status.replace("_", " ").toUpperCase())}</span>
              · ${esc(vehName)} · ${esc(whName)}
            </span>
            <span style="display:flex; gap:6px; align-items:center;">
              ${approvalBtns}
              ${whyBtn}
            </span>
          </div>
        </div>
      `;
    })
    .join("");

  ordersListEl.querySelectorAll("[data-why-id]").forEach((btn) => {
    btn.addEventListener("click", () => openWhyModal(btn.getAttribute("data-why-id")));
  });
  ordersListEl.querySelectorAll("[data-accept-id]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.getAttribute("data-accept-id");
      const res = await fetch(`/api/orders/${encodeURIComponent(id)}/accept`, { method: "POST" });
      if (res.ok) {
        const data = await res.json();
        if (data.world) applyWorld(data.world);
      }
    });
  });
  ordersListEl.querySelectorAll("[data-reject-id]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.getAttribute("data-reject-id");
      const res = await fetch(`/api/orders/${encodeURIComponent(id)}/reject`, { method: "POST" });
      if (res.ok) {
        const data = await res.json();
        if (data.world) applyWorld(data.world);
      }
    });
  });
}

function applyWorld(world) {
  currentWorld = world;
  renderMap(world);
  renderSidebar(world);
}

async function fetchWorld() {
  const res = await fetch("/api/world");
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  applyWorld(await res.json());
}

function connectStream() {
  if (sseSource) sseSource.close();
  sseSource = new EventSource("/api/stream");
  sseSource.onopen = () => {
    document.getElementById("sse-status").textContent = "LIVE";
  };
  sseSource.onmessage = (evt) => {
    try {
      applyWorld(JSON.parse(evt.data));
    } catch (e) {
      console.error("SSE parse error", e);
    }
  };
  sseSource.onerror = () => {
    document.getElementById("sse-status").textContent = "RECONNECTING";
  };
}

document.getElementById("btn-seed-orders").addEventListener("click", async () => {
  const res = await fetch("/api/orders/seed", { method: "POST" });
  if (res.ok) {
    const data = await res.json();
    if (data.world) applyWorld(data.world);
  }
});

document.getElementById("btn-dispatch").addEventListener("click", async () => {
  const btn = document.getElementById("btn-dispatch");
  btn.disabled = true;
  btn.textContent = "Coordinating...";
  try {
    const res = await fetch("/api/coordinator/run", { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      if (data.world) applyWorld(data.world);
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "Dispatch Relief";
  }
});

document.getElementById("btn-trigger-flood").addEventListener("click", async () => {
  const btn = document.getElementById("btn-trigger-flood");
  btn.disabled = true;
  try {
    const res = await fetch("/api/triggers/flood", { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      if (data.world) applyWorld(data.world);
    }
  } finally {
    btn.disabled = false;
  }
});

document.getElementById("btn-collapse-bridge").addEventListener("click", async () => {
  const btn = document.getElementById("btn-collapse-bridge");
  btn.disabled = true;
  try {
    const res = await fetch("/api/triggers/collapse-bridge", { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      if (data.world) applyWorld(data.world);
    }
  } finally {
    btn.disabled = false;
  }
});

document.getElementById("btn-reset").addEventListener("click", async () => {
  const res = await fetch("/api/reset", { method: "POST" });
  if (res.ok) applyWorld(await res.json());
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
      const reportRes = await fetch("/api/weather/check", {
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
    const res = await fetch("/api/weather/check", { method: "POST" });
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
  const res = await fetch("/api/settings/mode", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ auto_mode: autoMode }),
  });
  if (res.ok) {
    const data = await res.json();
    if (data.world) applyWorld(data.world);
  }
}

document.getElementById("mode-auto").addEventListener("click", () => setDispatchMode(true));
document.getElementById("mode-approve").addEventListener("click", () => setDispatchMode(false));

document.getElementById("sos-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = document.getElementById("sos-input");
  const btn = document.getElementById("btn-send-sos");
  const message = input.value.trim();
  if (!message) return;

  btn.disabled = true;
  btn.textContent = "Parsing...";
  try {
    const res = await fetch("/api/sos", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
    });
    if (res.ok) {
      const data = await res.json();
      input.value = "";
      if (data.world) applyWorld(data.world);
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "Send SOS";
  }
});

document.querySelectorAll(".sample-chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    document.getElementById("sos-input").value = chip.getAttribute("data-sos") || "";
    document.getElementById("sos-input").focus();
  });
});

document.getElementById("why-close").addEventListener("click", () => {
  document.getElementById("why-modal").classList.add("hidden");
});

document.getElementById("why-modal").addEventListener("click", (e) => {
  if (e.target.id === "why-modal") {
    document.getElementById("why-modal").classList.add("hidden");
  }
});

fetchWorld()
  .then(() => {
    connectStream();
    syncWeatherFromBrowser();
  })
  .catch((err) => console.error("Failed to load world:", err));
