/* Disaster Relief Swarm — Pan-India Frontend Controller & 60fps Animation Engine */
(() => {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";

  const INDIA_CENTER = { lat: 22.5, lon: 80.0, zoom: 5 };
  const REGION_VIEWS = {
    All: { lat: 22.5, lon: 80.0, zoom: 5 },
    North: { lat: 29.8, lon: 77.8, zoom: 6 },
    South: { lat: 13.8, lon: 78.1, zoom: 6 },
    East: { lat: 22.7, lon: 86.3, zoom: 6 },
    West: { lat: 20.5, lon: 72.5, zoom: 6 },
    "North-East": { lat: 26.6, lon: 92.1, zoom: 7 },
  };

  const AGENT_SPECS = [
    { id: "CommanderAgent", label: "Commander", icon: "🧭", x: 180, y: 150, color: "#22d3ee" },
    { id: "WeatherAgent", label: "Weather", icon: "⛈️", x: 180, y: 42, color: "#60a5fa" },
    { id: "InventoryAgent", label: "Inventory", icon: "📦", x: 292, y: 112, color: "#c084fc" },
    { id: "FleetAgent", label: "Fleet", icon: "🚛", x: 256, y: 248, color: "#34d399" },
    { id: "RouteAgent", label: "Route", icon: "🗺️", x: 104, y: 248, color: "#38bdf8" },
    { id: "DispatchAgent", label: "Dispatch", icon: "🚀", x: 68, y: 112, color: "#fbbf24" },
  ];

  const VEHICLE_ICONS = {
    truck: "🚛",
    boat: "🚤",
    ambulance: "🚑",
  };

  const state = {
    config: { map_provider: "leaflet", gemini_enabled: false, gemini_model: "gemini-2.0-flash", database_backend: "in-memory" },
    warehouses: new Map(),
    camps: new Map(),
    villages: new Map(),
    medicalTeams: new Map(),
    vehicles: new Map(),
    vehicleAnim: new Map(),
    orders: new Map(),
    deliveredCelebrated: new Set(),
    dangerZones: [],
    weatherConditions: [],
    latestRouteFx: null,
    activeTacticalTab: "vehicles",
    activeRegion: "All",
    currentZoom: 5,
    activeAgentTimers: new Map(),
    pulses: [],
    kpiValues: { activeOrders: 0, deliveredUnits: 0, freeVehicles: 0, dangerZones: 0 },
    isTabHidden: document.hidden,
    reducedMotion: window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    soundEnabled: false,
    alerts: new Map(),
    mapMode: "leaflet",
    leafletMap: null,
    leafletLayerGroups: { staticMarkers: null, vehicles: null },
    leafletVehicleMarkers: new Map(),
    googleMap: null,
    googleMarkers: { staticMarkers: [], vehicles: new Map() },
    rafId: null,
  };

  // ---------- Safe DOM Helpers ----------
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function svgEl(tag, attrs = {}) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      node.setAttribute(k, String(v));
    }
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function formatTime(isoStr) {
    try {
      const d = new Date(isoStr);
      return d.toLocaleTimeString([], { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
    } catch {
      return "--:--:--";
    }
  }

  function escapeHtml(text) {
    return String(text || "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function matchesRegion(entityRegion) {
    return state.activeRegion === "All" || entityRegion === state.activeRegion;
  }

  // ---------- Motion & Tab Visibility ----------
  const motionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
  motionQuery.addEventListener("change", (ev) => {
    state.reducedMotion = ev.matches;
  });

  document.addEventListener("visibilitychange", () => {
    state.isTabHidden = document.hidden;
    if (!state.isTabHidden && state.rafId === null) {
      startAnimationLoop();
    }
  });

  // ---------- 1. SWARM NETWORK GRAPH ----------
  function initSwarmGraph() {
    const edgesGroup = document.getElementById("swarm-edges");
    const nodesGroup = document.getElementById("swarm-nodes");
    const rosterEl = document.getElementById("agent-roster");
    clearNode(edgesGroup);
    clearNode(nodesGroup);
    clearNode(rosterEl);

    const commander = AGENT_SPECS[0];
    const specialists = AGENT_SPECS.slice(1);
    const edges = [];
    specialists.forEach((sp, idx) => {
      edges.push([commander, sp]);
      edges.push([sp, specialists[(idx + 1) % specialists.length]]);
    });

    edges.forEach(([a, b]) => {
      edgesGroup.appendChild(
        svgEl("line", {
          x1: a.x,
          y1: a.y,
          x2: b.x,
          y2: b.y,
          class: "swarm-edge",
        })
      );
    });

    AGENT_SPECS.forEach((agent) => {
      const g = svgEl("g", {
        class: "swarm-node-group",
        id: `swarm-node-${agent.id}`,
        transform: `translate(${agent.x}, ${agent.y})`,
      });

      const thinkingRing = svgEl("circle", {
        cx: 0,
        cy: 0,
        r: agent.id === "CommanderAgent" ? 28 : 22,
        fill: "none",
        stroke: agent.color,
        "stroke-width": 2,
        "stroke-dasharray": "6 4",
        class: "thinking-ring",
      });

      const core = svgEl("circle", {
        cx: 0,
        cy: 0,
        r: agent.id === "CommanderAgent" ? 21 : 16,
        fill: "#0b1426",
        stroke: agent.color,
        "stroke-width": 2.4,
        filter: "url(#neon-glow)",
        class: "node-core",
      });

      const iconText = svgEl("text", {
        x: 0,
        y: 5,
        "text-anchor": "middle",
        "font-size": agent.id === "CommanderAgent" ? "16" : "13",
      });
      iconText.textContent = agent.icon;

      const labelText = svgEl("text", {
        x: 0,
        y: agent.id === "CommanderAgent" ? 39 : 33,
        "text-anchor": "middle",
        fill: "#e2e8f0",
        "font-size": "10.5",
        "font-weight": "700",
      });
      labelText.textContent = agent.label;

      g.append(thinkingRing, core, iconText, labelText);
      nodesGroup.appendChild(g);

      const li = el("li", "agent-roster-item");
      li.id = `roster-${agent.id}`;
      const nameWrap = el("span", "agent-name-wrap");
      nameWrap.append(el("span", "", agent.icon), el("span", "", agent.id));
      const badge = el("span", "agent-state-pill", "STANDBY");
      badge.id = `roster-state-${agent.id}`;
      li.append(nameWrap, badge);
      rosterEl.appendChild(li);
    });
  }

  function triggerSwarmPulse(senderName, targetName) {
    const sender = AGENT_SPECS.find((a) => a.id === senderName) || AGENT_SPECS[0];
    const targets =
      targetName === "Swarm"
        ? AGENT_SPECS.filter((a) => a.id !== sender.id)
        : [AGENT_SPECS.find((a) => a.id === targetName) || AGENT_SPECS[0]];

    activateAgentNode(sender.id);
    if (state.reducedMotion) return;

    targets.forEach((tgt) => {
      state.pulses.push({
        sx: sender.x,
        sy: sender.y,
        tx: tgt.x,
        ty: tgt.y,
        progress: 0,
        color: sender.color,
      });
    });
  }

  function activateAgentNode(agentId) {
    const node = document.getElementById(`swarm-node-${agentId}`);
    const rosterItem = document.getElementById(`roster-${agentId}`);
    const rosterState = document.getElementById(`roster-state-${agentId}`);
    if (node) node.classList.add("is-thinking");
    if (rosterItem) rosterItem.classList.add("is-active");
    if (rosterState) rosterState.textContent = "ACTIVE";

    if (state.activeAgentTimers.has(agentId)) {
      clearTimeout(state.activeAgentTimers.get(agentId));
    }
    const timer = setTimeout(() => {
      if (node) node.classList.remove("is-thinking");
      if (rosterItem) rosterItem.classList.remove("is-active");
      if (rosterState) rosterState.textContent = "READY";
    }, 2200);
    state.activeAgentTimers.set(agentId, timer);
  }

  // ---------- 8. COUNT-UP NUMBERS ----------
  function animateCountUp(elementId, key, newTarget) {
    const node = document.getElementById(elementId);
    if (!node) return;
    node.classList.remove("skeleton-text");

    const startVal = state.kpiValues[key] || 0;
    state.kpiValues[key] = newTarget;

    if (state.reducedMotion || state.isTabHidden || startVal === newTarget) {
      node.textContent = String(newTarget);
      return;
    }

    const startTime = performance.now();
    const duration = 520;
    function tick(now) {
      const t = Math.min(1, (now - startTime) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      node.textContent = String(Math.round(startVal + (newTarget - startVal) * eased));
      if (t < 1 && !state.isTabHidden) {
        requestAnimationFrame(tick);
      } else {
        node.textContent = String(newTarget);
      }
    }
    requestAnimationFrame(tick);
  }

  function refreshKpis() {
    const orders = Array.from(state.orders.values());
    const activeOrders = orders.filter((o) => o.status !== "DELIVERED" && o.status !== "FAILED").length;
    const deliveredUnits = orders
      .filter((o) => o.status === "DELIVERED")
      .reduce((acc, o) => acc + (o.total_units || 0), 0);
    const freeVehicles = Array.from(state.vehicles.values()).filter((v) => v.status === "available").length;
    const dangerCount = state.dangerZones.length;

    animateCountUp("stat-active-orders", "activeOrders", activeOrders);
    animateCountUp("stat-delivered-units", "deliveredUnits", deliveredUnits);
    animateCountUp("stat-vehicles-free", "freeVehicles", freeVehicles);
    animateCountUp("stat-danger-zones", "dangerZones", dangerCount);
  }

  // ---------- 6. LIVE AGENT LOG ----------
  function appendLogMessage(msg, animateTypewriter = true) {
    const logContainer = document.getElementById("agent-log");
    logContainer.querySelectorAll(".skeleton-block").forEach((s) => s.remove());

    const spec = AGENT_SPECS.find((a) => a.id === msg.agent) || { icon: "🤖" };
    const entry = el("article", `log-entry level-${msg.level || "info"}`);

    const meta = el("div", "log-meta");
    const badge = el("span", `agent-badge badge-${msg.agent}`, `${spec.icon} ${msg.agent} -> ${msg.target}`);
    const time = el("time", "log-time", formatTime(msg.timestamp));
    meta.append(badge, time);

    const body = el("p", "log-text", "");
    entry.append(meta, body);
    logContainer.appendChild(entry);

    while (logContainer.children.length > 80) {
      logContainer.removeChild(logContainer.firstChild);
    }

    const fullText = String(msg.text || "");
    if (!animateTypewriter || state.reducedMotion || state.isTabHidden || fullText.length > 220) {
      body.textContent = fullText;
    } else {
      let charIdx = 0;
      const step = () => {
        if (state.isTabHidden || state.reducedMotion) {
          body.textContent = fullText;
          return;
        }
        charIdx = Math.min(fullText.length, charIdx + 4);
        body.textContent = fullText.slice(0, charIdx);
        if (charIdx < fullText.length) {
          requestAnimationFrame(step);
        }
      };
      requestAnimationFrame(step);
    }

    logContainer.scrollTop = logContainer.scrollHeight;
  }

  // ---------- 7. ORDER TIMELINE TABLE ----------
  function renderOrdersTable() {
    const tbody = document.getElementById("orders-tbody");
    const countPill = document.getElementById("orders-count-pill");
    const orders = Array.from(state.orders.values()).sort((a, b) =>
      String(b.created_at).localeCompare(String(a.created_at))
    );
    countPill.textContent = `${orders.length} order${orders.length === 1 ? "" : "s"}`;
    clearNode(tbody);

    if (orders.length === 0) {
      const tr = el("tr");
      const td = el(
        "td",
        "empty-cell",
        'No relief orders dispatched yet. Use "New Relief Request" or "Simulate Disaster".'
      );
      td.colSpan = 6;
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }

    const stageProgress = { PENDING: 0.2, DISPATCHED: 0.45, IN_TRANSIT: 0.75, DELIVERED: 1.0, FAILED: 1.0 };

    orders.forEach((order) => {
      const tr = el("tr");

      const tdId = el("td");
      tdId.append(el("div", "mono", order.id));
      const prioClass = order.priority === "critical" || order.priority === "high" ? "chip-danger" : "chip-info";
      tdId.append(el("span", `status-chip ${prioClass}`, `⚑ ${String(order.priority).toUpperCase()}`));

      const tdCamp = el("td");
      tdCamp.append(el("strong", "", order.camp_name));
      if (order.camp_state || order.camp_region) {
        tdCamp.append(el("div", "panel-meta", `${order.camp_state || ""} • ${order.camp_region || ""} Region`));
      }
      if (order.notes) {
        tdCamp.append(el("div", "panel-meta", order.notes));
      }

      const tdSupplies = el("td");
      const itemsStr = Object.entries(order.items || {}).map(([k, v]) => `${k}: ${v}`).join(" • ");
      tdSupplies.append(el("div", "", itemsStr), el("div", "panel-meta", `Total: ${order.total_units} units`));

      const tdDepot = el("td");
      const depotNames = (order.allocations || [])
        .map((a) => (a.state ? `${a.warehouse_name} (${a.state})` : a.warehouse_name))
        .join(" + ");
      tdDepot.append(
        el("div", "", depotNames || "Assigned Depot"),
        el("div", "panel-meta", `${order.split_order ? "🔀 Split Order • " : ""}${order.vehicle_name || "Pending"}`)
      );

      const tdRoute = el("td");
      const routeName = order.selected_route ? order.selected_route.name : "Calculating";
      const routeDist = order.selected_route
        ? `${order.selected_route.distance_km} km • ${order.selected_route.estimated_minutes}m • Safety ${order.selected_route.safety_score}`
        : "";
      tdRoute.append(el("div", "", routeName), el("div", "panel-meta", routeDist));

      const tdTimeline = el("td");
      const wrap = el("div", "timeline-wrap");
      const statusBadgeWrap = el("div", "confetti-burst");
      const statusIcon =
        order.status === "DELIVERED" ? "✅" : order.status === "IN_TRANSIT" ? "🚚" : order.status === "DISPATCHED" ? "📡" : "⏳";
      const statusClass =
        order.status === "DELIVERED" ? "chip-ok" : order.status === "IN_TRANSIT" ? "chip-info" : "chip-warn";
      statusBadgeWrap.append(el("span", `status-chip ${statusClass}`, `${statusIcon} ${order.status}`));

      if (order.status === "DELIVERED") {
        const checkSvg = svgEl("svg", { width: 20, height: 20, viewBox: "0 0 24 24", "aria-hidden": "true" });
        checkSvg.appendChild(
          svgEl("path", {
            d: "M5 13l4 4L19 7",
            fill: "none",
            stroke: "#34d399",
            "stroke-width": 3,
            "stroke-linecap": "round",
            "stroke-linejoin": "round",
            class: "checkmark-path",
          })
        );
        statusBadgeWrap.appendChild(checkSvg);

        if (!state.deliveredCelebrated.has(order.id) && !state.reducedMotion && !state.isTabHidden) {
          state.deliveredCelebrated.add(order.id);
          const colors = ["#22d3ee", "#fbbf24", "#34d399", "#f472b6", "#a78bfa"];
          for (let i = 0; i < 8; i++) {
            const dot = el("span", "confetti-dot");
            const angle = (Math.PI * 2 * i) / 8;
            dot.style.backgroundColor = colors[i % colors.length];
            dot.style.setProperty("--dx", `${Math.round(Math.cos(angle) * 26)}px`);
            dot.style.setProperty("--dy", `${Math.round(Math.sin(angle) * 20 - 8)}px`);
            statusBadgeWrap.appendChild(dot);
          }
        }
      }

      const track = el("div", "timeline-track");
      const fill = el("div", "timeline-fill");
      fill.style.transform = `scaleX(${stageProgress[order.status] || 0.2})`;
      track.appendChild(fill);

      const stepsRow = el("div", "timeline-steps");
      const orderSteps = ["PENDING", "DISPATCHED", "IN_TRANSIT", "DELIVERED"];
      const currentIdx = orderSteps.indexOf(order.status);
      orderSteps.forEach((stepName, idx) => {
        stepsRow.appendChild(el("span", idx <= currentIdx ? "is-done" : "", stepName.replace("_", " ")));
      });

      wrap.append(statusBadgeWrap, track, stepsRow);
      tdTimeline.appendChild(wrap);
      tr.append(tdId, tdCamp, tdSupplies, tdDepot, tdRoute, tdTimeline);
      tbody.appendChild(tr);
    });
  }

  // ---------- ACCESSIBLE TACTICAL TABLE (Map Text Alternative with State & Region) ----------
  function renderTacticalTable() {
    const caption = document.getElementById("tactical-caption");
    const thead = document.getElementById("tactical-thead");
    const tbody = document.getElementById("tactical-tbody");
    clearNode(thead);
    clearNode(tbody);

    const tab = state.activeTacticalTab;
    const headRow = el("tr");

    if (tab === "vehicles") {
      caption.textContent = `Fleet vehicles (${state.activeRegion} filter) with state, region, live coordinates, and status.`;
      ["Vehicle", "Type & Speed", "State", "Region", "Status", "Capacity", "Coordinates"].forEach((col) => {
        const th = el("th", "", col);
        th.scope = "col";
        headRow.appendChild(th);
      });
      thead.appendChild(headRow);
      Array.from(state.vehicles.values())
        .filter((v) => matchesRegion(v.region))
        .forEach((v) => {
          const tr = el("tr");
          const th = el("th", "", v.name);
          th.scope = "row";
          const icon = VEHICLE_ICONS[v.type] || "🚐";
          const tdStatus = el("td");
          tdStatus.appendChild(
            el(
              "span",
              `status-chip ${v.status === "available" ? "chip-ok" : "chip-info"}`,
              `${v.status === "available" ? "●" : "▶"} ${v.status.toUpperCase()}`
            )
          );
          tr.append(
            th,
            el("td", "", `${icon} ${v.type.toUpperCase()} (${v.speed_kmh} km/h)`),
            el("td", "", v.state || "India"),
            el("td", "", v.region),
            tdStatus,
            el("td", "mono", `${v.capacity} u`),
            el("td", "mono", `${v.lat.toFixed(3)}, ${v.lon.toFixed(3)}`)
          );
          tbody.appendChild(tr);
        });
    } else if (tab === "medical-teams") {
      caption.textContent = "SIMULATED DATA: medical teams, staffing, specialities, and current availability.";
      ["Medical team", "State", "Region", "Staff", "Specialities", "Status", "Coordinates"].forEach((col) => { const th = el("th", "", col); th.scope = "col"; headRow.appendChild(th); });
      thead.appendChild(headRow);
      Array.from(state.medicalTeams.values()).filter((team) => matchesRegion(team.region)).forEach((team) => {
        const tr = el("tr"); const th = el("th", "", team.name); th.scope = "row";
        tr.append(th, el("td", "", team.state), el("td", "", team.region), el("td", "mono", team.staff_count), el("td", "", team.specialities.join(", ")), el("td", "", team.status), el("td", "mono", `${team.lat.toFixed(3)}, ${team.lon.toFixed(3)}`)); tbody.appendChild(tr);
      });
    } else if (tab === "villages") {
      caption.textContent = "SIMULATED DATA: villages, populations, and medical team coverage.";
      ["Village", "State", "Region", "Population", "Vulnerable", "Hospital km", "Risk profile"].forEach((col) => { const th = el("th", "", col); th.scope = "col"; headRow.appendChild(th); });
      thead.appendChild(headRow);
      Array.from(state.villages.values()).filter((v) => matchesRegion(v.region)).forEach((v) => {
        const tr = el("tr"); const th = el("th", "", v.name); th.scope = "row";
        tr.append(th, el("td", "", v.state), el("td", "", v.region), el("td", "mono", v.population.toLocaleString()), el("td", "", Object.values(v.vulnerable_population).reduce((a,b)=>a+b,0).toLocaleString()), el("td", "mono", v.nearest_hospital_km), el("td", "", Object.entries(v.risk_profile).map(([k,x])=>`${k}: ${x}`).join(", ")));
        tbody.appendChild(tr);
      });
    } else if (tab === "camps") {
      caption.textContent = `Relief camps across India (${state.activeRegion} filter) requiring emergency supplies.`;
      ["Camp Name", "State", "Region", "Population", "Urgency", "Coordinates"].forEach((col) => {
        const th = el("th", "", col);
        th.scope = "col";
        headRow.appendChild(th);
      });
      thead.appendChild(headRow);
      Array.from(state.camps.values())
        .filter((c) => matchesRegion(c.region))
        .forEach((c) => {
          const tr = el("tr");
          const th = el("th", "", c.name);
          th.scope = "row";
          const tdUrg = el("td");
          tdUrg.appendChild(
            el(
              "span",
              `status-chip ${c.urgency === "high" ? "chip-danger" : "chip-warn"}`,
              `▲ ${String(c.urgency).toUpperCase()}`
            )
          );
          tr.append(
            th,
            el("td", "", c.state),
            el("td", "", c.region),
            el("td", "mono", `${c.population}`),
            tdUrg,
            el("td", "mono", `${c.lat.toFixed(3)}, ${c.lon.toFixed(3)}`)
          );
          tbody.appendChild(tr);
        });
    } else if (tab === "warehouses") {
      caption.textContent = `Regional relief warehouses (${state.activeRegion} filter) with current supply stock.`;
      ["Warehouse", "State", "Region", "Food", "Water", "Medicine / Blankets", "Coordinates"].forEach((col) => {
        const th = el("th", "", col);
        th.scope = "col";
        headRow.appendChild(th);
      });
      thead.appendChild(headRow);
      Array.from(state.warehouses.values())
        .filter((w) => matchesRegion(w.region))
        .forEach((w) => {
          const tr = el("tr");
          const th = el("th", "", w.name);
          th.scope = "row";
          tr.append(
            th,
            el("td", "", w.state),
            el("td", "", w.region),
            el("td", "mono", `${w.stock.food}`),
            el("td", "mono", `${w.stock.water}`),
            el("td", "mono", `${w.stock.medicine} / ${w.stock.blankets}`),
            el("td", "mono", `${w.lat.toFixed(3)}, ${w.lon.toFixed(3)}`)
          );
          tbody.appendChild(tr);
        });
    } else {
      caption.textContent = "Active weather hazard danger zones detected across India.";
      ["Danger Zone", "State", "Region", "Hazard", "Risk Level", "Radius", "Advisory"].forEach((col) => {
        const th = el("th", "", col);
        th.scope = "col";
        headRow.appendChild(th);
      });
      thead.appendChild(headRow);
      const filtered = state.dangerZones.filter((z) => !z.region || matchesRegion(z.region));
      if (filtered.length === 0) {
        const tr = el("tr");
        const td = el("td", "empty-cell", "No active medium or high risk danger zones in selected region.");
        td.colSpan = 7;
        tr.appendChild(td);
        tbody.appendChild(tr);
      } else {
        filtered.forEach((z) => {
          const tr = el("tr");
          const th = el("th", "", z.name);
          th.scope = "row";
          const tdRisk = el("td");
          tdRisk.appendChild(
            el(
              "span",
              `status-chip ${z.risk_level === "high" ? "chip-danger" : "chip-warn"}`,
              `⚠ ${String(z.risk_level).toUpperCase()}`
            )
          );
          tr.append(
            th,
            el("td", "", z.state || "India"),
            el("td", "", z.region || "Multi"),
            el("td", "", String(z.hazard_type).toUpperCase()),
            tdRisk,
            el("td", "mono", `${z.radius_km} km`),
            el("td", "", z.advisory || "Detour advised")
          );
          tbody.appendChild(tr);
        });
      }
    }
  }

  // ---------- MAP INITIALIZATION & REGION VIEWPORT ----------
  async function initMap() {
    const label = document.getElementById("map-provider-label");
    if (state.config.map_provider === "google" && state.config.google_maps_api_key) {
      try {
        await loadGoogleMapsScript(state.config.google_maps_api_key);
        initGoogleMap();
        state.mapMode = "google";
        label.textContent = "Google Maps JS API • Pan-India Command Sector";
        return;
      } catch {
        // Fallback to Leaflet
      }
    }

    if (typeof window.L !== "undefined") {
      initLeafletMap();
      state.mapMode = "leaflet";
      label.textContent = "Leaflet + OpenStreetMap • Pan-India Command Sector";
      return;
    }

    state.mapMode = "tactical-svg";
    label.textContent = "Tactical India Grid (Offline Map Mode)";
  }

  function loadGoogleMapsScript(apiKey) {
    return new Promise((resolve, reject) => {
      if (window.google && window.google.maps) {
        resolve();
        return;
      }
      const script = document.createElement("script");
      script.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(apiKey)}`;
      script.async = true;
      script.onload = () => resolve();
      script.onerror = () => reject(new Error("Google Maps failed to load"));
      document.head.appendChild(script);
    });
  }

  function initGoogleMap() {
    const container = document.getElementById("map-canvas");
    state.googleMap = new window.google.maps.Map(container, {
      center: { lat: INDIA_CENTER.lat, lng: INDIA_CENTER.lon },
      zoom: INDIA_CENTER.zoom,
      styles: [
        { elementType: "geometry", stylers: [{ color: "#0b1426" }] },
        { elementType: "labels.text.fill", stylers: [{ color: "#cbd5e1" }] },
        { elementType: "labels.text.stroke", stylers: [{ color: "#060a14" }] },
        { featureType: "water", elementType: "geometry", stylers: [{ color: "#082f49" }] },
        { featureType: "road", elementType: "geometry", stylers: [{ color: "#1e293b" }] },
      ],
    });
    state.googleMap.addListener("bounds_changed", () => {
      state.currentZoom = state.googleMap.getZoom() || 5;
      syncStaticMarkers();
      renderMapOverlayFx();
    });
  }

  function initLeafletMap() {
    const container = document.getElementById("map-canvas");
    const map = window.L.map(container, {
      center: [INDIA_CENTER.lat, INDIA_CENTER.lon],
      zoom: INDIA_CENTER.zoom,
      minZoom: 4,
      zoomControl: true,
    });

    window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 18,
      attribution: "&copy; OpenStreetMap contributors",
    }).addTo(map);

    state.leafletLayerGroups.staticMarkers = window.L.layerGroup().addTo(map);
    state.leafletLayerGroups.vehicles = window.L.layerGroup().addTo(map);

    map.on("zoomend", () => {
      state.currentZoom = map.getZoom();
      syncStaticMarkers();
      syncVehicleMarkers();
      renderMapOverlayFx();
    });
    map.on("move resize", renderMapOverlayFx);
    state.leafletMap = map;
  }

  function focusRegion(regionName) {
    state.activeRegion = regionName;
    document.querySelectorAll(".region-btn").forEach((btn) => {
      const active = btn.dataset.region === regionName;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });

    const view = REGION_VIEWS[regionName] || INDIA_CENTER;
    if (state.mapMode === "leaflet" && state.leafletMap) {
      if (state.reducedMotion) {
        state.leafletMap.setView([view.lat, view.lon], view.zoom, { animate: false });
      } else {
        state.leafletMap.flyTo([view.lat, view.lon], view.zoom, { duration: 0.7 });
      }
      state.currentZoom = view.zoom;
    } else if (state.mapMode === "google" && state.googleMap) {
      state.googleMap.setCenter({ lat: view.lat, lng: view.lon });
      state.googleMap.setZoom(view.zoom);
      state.currentZoom = view.zoom;
    }

    syncStaticMarkers();
    syncVehicleMarkers();
    renderMapOverlayFx();
    renderTacticalTable();
  }

  function projectLatLon(lat, lon) {
    const overlay = document.getElementById("map-fx-overlay");
    const rect = overlay.getBoundingClientRect();
    const width = rect.width || 640;
    const height = rect.height || 520;

    if (state.mapMode === "leaflet" && state.leafletMap) {
      const pt = state.leafletMap.latLngToContainerPoint([lat, lon]);
      return { x: pt.x, y: pt.y, width, height };
    }

    if (state.mapMode === "google" && state.googleMap && state.googleMap.getBounds()) {
      const bounds = state.googleMap.getBounds();
      const ne = bounds.getNorthEast();
      const sw = bounds.getSouthWest();
      const x = ((lon - sw.lng()) / (ne.lng() - sw.lng() || 1)) * width;
      const y = ((ne.lat() - lat) / (ne.lat() - sw.lat() || 1)) * height;
      return { x, y, width, height };
    }

    // Pan-India Tactical SVG fallback bounds
    const minLat = 7.5;
    const maxLat = 35.5;
    const minLon = 67.5;
    const maxLon = 97.5;
    const x = ((lon - minLon) / (maxLon - minLon)) * width;
    const y = ((maxLat - lat) / (maxLat - minLat)) * height;
    return { x, y, width, height };
  }

  function kmToPixels(km, lat) {
    if (state.mapMode === "leaflet" && state.leafletMap) {
      const center = projectLatLon(lat, 80.0);
      const offsetDeg = km / 111.0;
      const edge = projectLatLon(lat + offsetDeg, 80.0);
      return Math.max(14, Math.abs(center.y - edge.y));
    }
    return Math.max(14, km * 0.6);
  }

  // Lightweight spatial clustering when zoomed out at India scale (zoom <= 5 & All)
  function clusterEntities(items, cellDeg = 1.6) {
    if (state.currentZoom >= 6 || state.activeRegion !== "All") {
      return items.map((item) => ({ clustered: false, items: [item], lat: item.lat, lon: item.lon }));
    }
    const buckets = new Map();
    items.forEach((item) => {
      const key = `${Math.round(item.lat / cellDeg)}:${Math.round(item.lon / cellDeg)}`;
      if (!buckets.has(key)) buckets.set(key, []);
      buckets.get(key).push(item);
    });
    const out = [];
    buckets.forEach((group) => {
      if (group.length === 1) {
        out.push({ clustered: false, items: group, lat: group[0].lat, lon: group[0].lon });
      } else {
        const avgLat = group.reduce((s, g) => s + g.lat, 0) / group.length;
        const avgLon = group.reduce((s, g) => s + g.lon, 0) / group.length;
        out.push({ clustered: true, items: group, lat: avgLat, lon: avgLon });
      }
    });
    return out;
  }

  function syncStaticMarkers() {
    const showLabels = state.currentZoom >= 7 || state.activeRegion !== "All";
    const visibleWarehouses = Array.from(state.warehouses.values())
      .filter((w) => matchesRegion(w.region))
      .map((w) => ({ kind: "warehouse", data: w, lat: w.lat, lon: w.lon }));
    const visibleCamps = Array.from(state.camps.values())
      .filter((c) => matchesRegion(c.region))
      .map((c) => ({ kind: "camp", data: c, lat: c.lat, lon: c.lon }));

    const clustered = clusterEntities([...visibleWarehouses, ...visibleCamps]);

    if (state.mapMode === "leaflet" && state.leafletMap && state.leafletLayerGroups.staticMarkers) {
      state.leafletLayerGroups.staticMarkers.clearLayers();

      clustered.forEach((entry) => {
        if (entry.clustered) {
          const statesList = Array.from(new Set(entry.items.map((i) => i.data.state))).join(", ");
          const icon = window.L.divIcon({
            className: "vehicle-div-icon",
            html: `<div class="cluster-badge">${entry.items.length}</div>`,
            iconSize: [34, 34],
            iconAnchor: [17, 17],
          });
          const marker = window.L.marker([entry.lat, entry.lon], { icon }).addTo(
            state.leafletLayerGroups.staticMarkers
          );
          marker.bindTooltip(`${entry.items.length} nodes (${escapeHtml(statesList)}) — Zoom in to expand`);
          marker.on("click", () => {
            state.leafletMap.setView([entry.lat, entry.lon], Math.max(7, state.currentZoom + 2));
          });
          return;
        }

        const item = entry.items[0];
        if (item.kind === "warehouse") {
          const w = item.data;
          const labelHtml = showLabels
            ? `<span class="map-state-label">${escapeHtml(w.state)} Depot</span>`
            : "";
          const icon = window.L.divIcon({
            className: "vehicle-div-icon",
            html: `<div style="display:flex;flex-direction:column;align-items:center;"><div class="vehicle-marker-shell" style="width:28px;height:28px;border-color:#38bdf8;color:#38bdf8;border-radius:7px;">■</div>${labelHtml}</div>`,
            iconSize: [70, 44],
            iconAnchor: [35, 14],
          });
          const marker = window.L.marker([w.lat, w.lon], { icon }).addTo(
            state.leafletLayerGroups.staticMarkers
          );
          marker.bindTooltip(`${w.name}, ${w.state} [${w.region}] • Food:${w.stock.food} Water:${w.stock.water}`);
        } else {
          const c = item.data;
          const labelHtml = showLabels
            ? `<span class="map-state-label">${escapeHtml(c.state)}</span>`
            : "";
          const icon = window.L.divIcon({
            className: "vehicle-div-icon",
            html: `<div style="display:flex;flex-direction:column;align-items:center;"><div class="vehicle-marker-shell" style="width:28px;height:28px;border-color:#fbbf24;color:#fbbf24;">▲</div>${labelHtml}</div>`,
            iconSize: [70, 44],
            iconAnchor: [35, 14],
          });
          const marker = window.L.marker([c.lat, c.lon], { icon }).addTo(
            state.leafletLayerGroups.staticMarkers
          );
          marker.bindTooltip(`${c.name}, ${c.state} [${c.region}] • Pop: ${c.population}`);
        }
      });
    } else if (state.mapMode === "google" && state.googleMap) {
      state.googleMarkers.staticMarkers.forEach((m) => m.setMap(null));
      state.googleMarkers.staticMarkers = [];
      clustered.forEach((entry) => {
        if (entry.clustered) {
          const m = new window.google.maps.Marker({
            position: { lat: entry.lat, lng: entry.lon },
            map: state.googleMap,
            title: `${entry.items.length} nodes (zoom in to expand)`,
            label: { text: String(entry.items.length), color: "#ffffff", fontWeight: "bold" },
          });
          state.googleMarkers.staticMarkers.push(m);
        } else {
          const item = entry.items[0];
          const d = item.data;
          const m = new window.google.maps.Marker({
            position: { lat: d.lat, lng: d.lon },
            map: state.googleMap,
            title: `${d.name}, ${d.state} [${d.region}]`,
            label: {
              text: item.kind === "warehouse" ? "W" : "C",
              color: "#031522",
              fontWeight: "bold",
            },
          });
          state.googleMarkers.staticMarkers.push(m);
        }
      });
    }
  }

  function syncVehicleMarkers() {
    const showLabels = state.currentZoom >= 7 || state.activeRegion !== "All";
    if (state.mapMode === "leaflet" && state.leafletMap && state.leafletLayerGroups.vehicles) {
      state.vehicles.forEach((v) => {
        const visible = matchesRegion(v.region) || v.status === "busy";
        const existing = state.leafletVehicleMarkers.get(v.id);
        if (!visible) {
          if (existing) {
            state.leafletLayerGroups.vehicles.removeLayer(existing);
            state.leafletVehicleMarkers.delete(v.id);
          }
          return;
        }

        const anim = state.vehicleAnim.get(v.id);
        const lat = anim ? anim.lat : v.lat;
        const lon = anim ? anim.lon : v.lon;
        const heading = anim ? anim.heading : v.heading || 0;
        const symbol = VEHICLE_ICONS[v.type] || "🚐";
        const busyCls = v.status === "busy" ? "is-busy" : "";
        const labelHtml = showLabels
          ? `<span class="map-state-label">${escapeHtml(v.state || v.region)}</span>`
          : "";
        const html = `<div style="display:flex;flex-direction:column;align-items:center;"><div class="vehicle-marker-shell ${busyCls}" style="width:30px;height:30px;"><span class="vehicle-arrow" style="transform:rotate(${heading}deg)">${symbol}</span></div>${labelHtml}</div>`;

        if (!existing) {
          const icon = window.L.divIcon({
            className: "vehicle-div-icon",
            html,
            iconSize: [70, 46],
            iconAnchor: [35, 15],
          });
          const marker = window.L.marker([lat, lon], { icon }).addTo(
            state.leafletLayerGroups.vehicles
          );
          marker.bindTooltip(`${v.name}, ${v.state || ""} [${v.region}] • ${v.status.toUpperCase()}`);
          state.leafletVehicleMarkers.set(v.id, marker);
        } else {
          existing.setLatLng([lat, lon]);
          existing.setIcon(
            window.L.divIcon({
              className: "vehicle-div-icon",
              html,
              iconSize: [70, 46],
              iconAnchor: [35, 15],
            })
          );
          existing.setTooltipContent(`${v.name}, ${v.state || ""} [${v.region}] • ${v.status.toUpperCase()}`);
        }
      });
    } else if (state.mapMode === "google" && state.googleMap) {
      state.vehicles.forEach((v) => {
        const visible = matchesRegion(v.region) || v.status === "busy";
        const anim = state.vehicleAnim.get(v.id);
        const pos = { lat: anim ? anim.lat : v.lat, lng: anim ? anim.lon : v.lon };
        if (!state.googleMarkers.vehicles.has(v.id)) {
          const m = new window.google.maps.Marker({
            position: pos,
            map: visible ? state.googleMap : null,
            title: `${v.name}, ${v.state || ""} [${v.region}] (${v.status})`,
          });
          state.googleMarkers.vehicles.set(v.id, m);
        } else {
          const m = state.googleMarkers.vehicles.get(v.id);
          m.setPosition(pos);
          m.setMap(visible ? state.googleMap : null);
        }
      });
    }
  }

  // ---------- OVERLAY FX: DANGER ZONES, ROUTE DRAWING, VEHICLE TRAILS ----------
  function renderMapOverlayFx() {
    const svg = document.getElementById("map-fx-overlay");
    if (!svg) return;
    clearNode(svg);

    if (state.mapMode === "tactical-svg") {
      state.warehouses.forEach((w) => {
        if (!matchesRegion(w.region)) return;
        const p = projectLatLon(w.lat, w.lon);
        svg.appendChild(svgEl("rect", { x: p.x - 6, y: p.y - 6, width: 12, height: 12, rx: 3, fill: "#38bdf8" }));
        if (state.activeRegion !== "All") {
          const txt = svgEl("text", { x: p.x + 8, y: p.y + 4, fill: "#bae6fd", "font-size": 10 });
          txt.textContent = w.state;
          svg.appendChild(txt);
        }
      });
      state.camps.forEach((c) => {
        if (!matchesRegion(c.region)) return;
        const p = projectLatLon(c.lat, c.lon);
        svg.appendChild(
          svgEl("polygon", {
            points: `${p.x},${p.y - 7} ${p.x + 7},${p.y + 6} ${p.x - 7},${p.y + 6}`,
            fill: "#fbbf24",
          })
        );
        if (state.activeRegion !== "All") {
          const txt = svgEl("text", { x: p.x + 8, y: p.y + 4, fill: "#fde68a", "font-size": 10 });
          txt.textContent = c.state;
          svg.appendChild(txt);
        }
      });
    }

    state.orders.forEach((order) => {
      if (order.emergency_level !== "CRITICAL" || order.status === "DELIVERED") return;
      const village = Array.from(state.villages.values()).find((v) => v.id === order.village || v.name === order.village);
      if (!village || !matchesRegion(village.region)) return;
      const point = projectLatLon(village.lat, village.lon);
      svg.appendChild(svgEl("circle", { cx: point.x, cy: point.y, r: 10, fill: "none", stroke: "#fb7185", "stroke-width": 3, class: "village-critical-ripple" }));
      const label = svgEl("text", { x: point.x + 12, y: point.y + 4, fill: "#fecaca", "font-size": 10, "font-weight": 700 });
      label.textContent = `CRITICAL ${village.name}`; svg.appendChild(label);
    });

    // 3. PULSING DANGER ZONES
    state.dangerZones.forEach((z) => {
      if (z.region && !matchesRegion(z.region)) return;
      const center = projectLatLon(z.lat, z.lon);
      const rPx = kmToPixels(z.radius_km || 35, z.lat);
      const isHigh = z.risk_level === "high";
      const fillCol = isHigh ? "rgba(239, 68, 68, 0.32)" : "rgba(245, 158, 11, 0.28)";
      const strokeCol = isHigh ? "#f87171" : "#fbbf24";

      svg.appendChild(
        svgEl("circle", {
          cx: center.x,
          cy: center.y,
          r: rPx,
          fill: fillCol,
          stroke: strokeCol,
          "stroke-width": 1.8,
          class: "dz-pulse-circle",
        })
      );

      if (z.hazard_type === "flood" || z.hazard_type === "heavy_rain") {
        svg.appendChild(
          svgEl("circle", {
            cx: center.x,
            cy: center.y,
            r: rPx * 0.72,
            fill: "none",
            stroke: "#38bdf8",
            "stroke-width": 2,
            class: "dz-flood-ripple",
          })
        );
      } else {
        svg.appendChild(
          svgEl("circle", {
            cx: center.x,
            cy: center.y,
            r: rPx * 1.08,
            fill: "none",
            stroke: "#fbbf24",
            "stroke-width": 2,
            "stroke-dasharray": "8 6",
            class: "dz-storm-ring",
          })
        );
      }

      const label = svgEl("text", {
        x: center.x,
        y: center.y + 4,
        "text-anchor": "middle",
        fill: "#fef2f2",
        "font-size": 10.5,
        "font-weight": 700,
      });
      label.textContent = `⚠ ${z.state ? z.state + " " : ""}${String(z.hazard_type).toUpperCase()}`;
      svg.appendChild(label);
    });

    // 4. ROUTE DRAWING
    if (state.latestRouteFx) {
      const { selected, rejected } = state.latestRouteFx;
      (rejected || []).forEach((route) => {
        const pts = (route.waypoints || [])
          .map((wp) => {
            const p = projectLatLon(wp.lat, wp.lon);
            return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
          })
          .join(" ");
        if (pts) svg.appendChild(svgEl("polyline", { points: pts, class: "route-rejected-path" }));
      });

      if (selected && selected.waypoints) {
        const pts = selected.waypoints
          .map((wp) => {
            const p = projectLatLon(wp.lat, wp.lon);
            return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
          })
          .join(" ");
        if (pts) {
          const poly = svgEl("polyline", { points: pts, class: "route-chosen-path" });
          svg.appendChild(poly);
          if (!state.reducedMotion && !state.latestRouteFx.drawn) {
            const length = typeof poly.getTotalLength === "function" ? poly.getTotalLength() : 600;
            poly.style.strokeDasharray = String(length);
            poly.style.strokeDashoffset = String(length);
            requestAnimationFrame(() => {
              poly.style.strokeDashoffset = "0";
            });
            state.latestRouteFx.drawn = true;
          }
        }
      }
    }

    // 2. VEHICLE FADING TRAILS
    state.vehicleAnim.forEach((anim, vehId) => {
      const veh = state.vehicles.get(vehId);
      if (veh && !matchesRegion(veh.region) && veh.status !== "busy") return;

      if (anim.trail && anim.trail.length > 1) {
        for (let i = 0; i < anim.trail.length - 1; i++) {
          const p1 = projectLatLon(anim.trail[i][0], anim.trail[i][1]);
          const p2 = projectLatLon(anim.trail[i + 1][0], anim.trail[i + 1][1]);
          const alpha = ((i + 1) / anim.trail.length) * 0.75;
          svg.appendChild(
            svgEl("line", {
              x1: p1.x,
              y1: p1.y,
              x2: p2.x,
              y2: p2.y,
              stroke: `rgba(34, 211, 238, ${alpha.toFixed(2)})`,
              "stroke-width": 3,
              "stroke-linecap": "round",
            })
          );
        }
      }

      if (state.mapMode === "tactical-svg") {
        const p = projectLatLon(anim.lat, anim.lon);
        const g = svgEl("g", { transform: `translate(${p.x}, ${p.y})` });
        g.appendChild(
          svgEl("circle", {
            cx: 0,
            cy: 0,
            r: 7,
            fill: veh && veh.status === "busy" ? "#22d3ee" : "#34d399",
          })
        );
        const icon = svgEl("text", { x: 0, y: 4, "text-anchor": "middle", "font-size": 10 });
        icon.textContent = veh ? VEHICLE_ICONS[veh.type] || "🚐" : "🚐";
        g.appendChild(icon);
        svg.appendChild(g);
      }
    });
  }

  // ---------- 60FPS ANIMATION LOOP ----------
  function startAnimationLoop() {
    if (state.rafId !== null) return;

    function frame() {
      if (state.isTabHidden) {
        state.rafId = null;
        return;
      }

      let vehicleMoved = false;
      state.vehicleAnim.forEach((anim) => {
        const dLat = anim.targetLat - anim.lat;
        const dLon = anim.targetLon - anim.lon;
        if (Math.abs(dLat) > 0.0001 || Math.abs(dLon) > 0.0001) {
          const factor = state.reducedMotion ? 1.0 : 0.16;
          anim.lat += dLat * factor;
          anim.lon += dLon * factor;
          vehicleMoved = true;
        }
      });

      if (vehicleMoved) {
        syncVehicleMarkers();
        renderMapOverlayFx();
      }

      const pulsesGroup = document.getElementById("swarm-pulses");
      if (pulsesGroup) {
        clearNode(pulsesGroup);
        if (!state.reducedMotion && state.pulses.length > 0) {
          const nextPulses = [];
          state.pulses.forEach((p) => {
            p.progress += 0.045;
            if (p.progress < 1) {
              const cx = p.sx + (p.tx - p.sx) * p.progress;
              const cy = p.sy + (p.ty - p.sy) * p.progress;
              pulsesGroup.appendChild(
                svgEl("circle", { cx, cy, r: 4.5, fill: p.color, filter: "url(#neon-glow)" })
              );
              nextPulses.push(p);
            }
          });
          state.pulses = nextPulses;
        } else {
          state.pulses = [];
        }
      }

      state.rafId = requestAnimationFrame(frame);
    }

    state.rafId = requestAnimationFrame(frame);
  }

  // ---------- DATA HYDRATION & SSE STREAM ----------
  function upsertVehicle(v) {
    state.vehicles.set(v.id, v);
    const existing = state.vehicleAnim.get(v.id);
    if (!existing) {
      state.vehicleAnim.set(v.id, {
        lat: v.lat,
        lon: v.lon,
        targetLat: v.lat,
        targetLon: v.lon,
        heading: v.heading || 0,
        trail: [[v.lat, v.lon]],
      });
    } else {
      existing.targetLat = v.lat;
      existing.targetLon = v.lon;
      existing.heading = v.heading || existing.heading;
      const last = existing.trail[existing.trail.length - 1];
      if (!last || Math.hypot(v.lat - last[0], v.lon - last[1]) > 0.005) {
        existing.trail.push([v.lat, v.lon]);
        if (existing.trail.length > 16) existing.trail.shift();
      }
      if (v.status === "available" && existing.trail.length > 2) {
        existing.trail = [[v.lat, v.lon]];
      }
    }
  }

  async function loadInitialState() {
    const radar = document.getElementById("radar-scope");
    radar.classList.add("is-loading");

    const [cfgRes, whRes, vehRes, campRes, ordRes, villageRes, teamRes] = await Promise.all([
      fetch("/api/config"),
      fetch("/api/warehouses"),
      fetch("/api/vehicles"),
      fetch("/api/camps"),
      fetch("/api/orders"),
      fetch("/api/villages"),
      fetch("/api/medical-teams"),
    ]);

    state.config = await cfgRes.json();
    const whData = await whRes.json();
    const vehData = await vehRes.json();
    const campData = await campRes.json();
    const ordData = await ordRes.json();
    const villageData = await villageRes.json();
    const teamData = await teamRes.json();

    (whData.warehouses || []).forEach((w) => state.warehouses.set(w.id, w));
    (vehData.vehicles || []).forEach(upsertVehicle);
    (campData.camps || []).forEach((c) => state.camps.set(c.id, c));
    (ordData.orders || []).forEach((o) => state.orders.set(o.id, o));
    (villageData.villages || []).forEach((v) => state.villages.set(v.id, v));
    (teamData.medical_teams || []).forEach((team) => state.medicalTeams.set(team.id, team));
    const villageSelect = document.getElementById("disaster-village-select");
    Array.from(state.villages.values()).forEach((v) => { const option = el("option", "", `${v.name} — ${v.state}`); option.value = v.id; villageSelect.appendChild(option); });

    const campSelect = document.getElementById("camp-select");
    clearNode(campSelect);
    const placeholder = el("option", "", "Select a relief camp...");
    placeholder.value = "";
    campSelect.appendChild(placeholder);
    Array.from(state.camps.values())
      .sort((a, b) => a.region.localeCompare(b.region) || a.state.localeCompare(b.state))
      .forEach((c) => {
        const opt = el("option", "", `${c.name} — ${c.state} [${c.region}]`);
        opt.value = c.id;
        campSelect.appendChild(opt);
      });

    const geminiBadge = document.getElementById("gemini-badge");
    geminiBadge.textContent = state.config.gemini_enabled
      ? `ADK • ${state.config.gemini_model}`
      : "ADK + Fallback Mode";
    document.getElementById("backend-meta").textContent =
      `Store: ${state.config.database_backend} • Model: ${state.config.gemini_model} • Max Range: ${state.config.max_delivery_distance_km || 1500} km`;

    await initMap();
    syncStaticMarkers();
    syncVehicleMarkers();
    renderOrdersTable();
    renderTacticalTable();
    refreshKpis();

    await scanWeather();
    refreshEmergencyState();
    refreshAlerts();
    refreshAssignments();
  }

  async function refreshAssignments() {
    const res = await fetch("/api/assignments");
    if (!res.ok) return;
    const data = await res.json();
    const vehiclesBody = document.getElementById("assignment-vehicles-body");
    clearNode(vehiclesBody);
    (data.vehicles || []).forEach((vehicle) => {
      const row = el("tr");
      row.append(
        el("td", "mono", vehicle.id),
        el("td", "", `${VEHICLE_ICONS[vehicle.type] || "🚐"} ${vehicle.type}`),
        el("td", "", `${vehicle.region} / ${vehicle.state || "—"}`),
        el("td", "", `${vehicle.display_status} (${vehicle.status})`),
        el("td", "mono", vehicle.capacity),
        el("td", "mono", vehicle.assigned_order_id || "—")
      );
      vehiclesBody.appendChild(row);
    });

    const ordersBody = document.getElementById("assignment-orders-body");
    clearNode(ordersBody);
    const orders = data.pending_orders || [];
    if (!orders.length) {
      const row = el("tr");
      const cell = el("td", "empty-cell", "No orders available for assignment.");
      cell.colSpan = 4;
      row.appendChild(cell);
      ordersBody.appendChild(row);
      return;
    }

    orders.forEach((order) => {
      const row = el("tr");
      const select = document.createElement("select");
      select.setAttribute("aria-label", `Suggested vehicles for order ${order.id}`);
      const placeholder = el("option", "", "Select suggested vehicle…");
      placeholder.value = "";
      select.appendChild(placeholder);
      (data.suggestions[order.id] || []).forEach((candidate) => {
        const option = el("option", "", `${candidate.vehicle.name} · ${candidate.distance_km} km · cap ${candidate.vehicle.capacity}`);
        option.value = candidate.vehicle.id;
        select.appendChild(option);
      });

      const assign = el("button", "btn btn-primary btn-sm", "Assign");
      assign.type = "button";
      assign.addEventListener("click", () => submitAssignment({ order_id: order.id, vehicle_id: select.value }));
      const autoAssign = el("button", "btn btn-secondary btn-sm", "Auto-assign");
      autoAssign.type = "button";
      autoAssign.addEventListener("click", () => submitAssignment({ order_id: order.id, auto_assign: true }));
      const unassign = el("button", "btn btn-secondary btn-sm", "Unassign / Reassign");
      unassign.type = "button";
      unassign.addEventListener("click", () => unassignVehicle(order.id));
      const actions = el("div", "assignment-actions");
      actions.append(assign, autoAssign, unassign);
      const selectCell = el("td");
      selectCell.appendChild(select);
      const actionCell = el("td");
      actionCell.appendChild(actions);
      row.append(
        el("td", "mono", order.id),
        el("td", "", `${order.village || order.camp_name}, ${order.camp_state}`),
        selectCell,
        actionCell
      );
      ordersBody.appendChild(row);
    });
  }

  async function submitAssignment(payload) {
    const status = document.getElementById("assignment-status");
    try {
      const response = await fetch("/api/assignments", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Assignment failed.");
      status.className = "form-status is-ok";
      status.textContent = `${data.vehicle.name} assigned to ${data.order.id}.`;
      await refreshAssignments();
    } catch (error) {
      status.className = "form-status is-err";
      status.textContent = error.message;
    }
  }

  async function unassignVehicle(orderId) {
    const status = document.getElementById("assignment-status");
    try {
      const response = await fetch(`/api/assignments/${encodeURIComponent(orderId)}`, { method: "DELETE" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not unassign vehicle.");
      status.className = "form-status is-ok";
      status.textContent = `Vehicle unassigned from ${orderId}.`;
      await refreshAssignments();
    } catch (error) {
      status.className = "form-status is-err";
      status.textContent = error.message;
    }
  }

  function renderAlerts() {
    const root = document.getElementById("medical-alert-list"); const banner = document.getElementById("critical-alert-banner");
    clearNode(root);
    const alerts = Array.from(state.alerts.values()).reverse();
    const critical = alerts.find((a) => a.severity === "CRITICAL" && a.status !== "RESOLVED");
    banner.hidden = !critical;
    if (critical) banner.textContent = `🚨 CRITICAL MEDICAL ALERT: ${critical.village}, ${critical.state} — ${critical.injured_count} injured. Team ${critical.nearest_team.name}, ETA ${critical.eta_minutes} minutes.`;
    if (!alerts.length) { root.textContent = "No active medical alerts."; return; }
    alerts.forEach((alert) => {
      const card = el("article", "medical-alert-card");
      const severity = alert.severity === "CRITICAL" ? "🚨 CRITICAL" : alert.severity === "URGENT" ? "⚠ URGENT" : "ℹ NORMAL";
      card.append(el("h3", "", `${severity} · ${alert.village}, ${alert.state}`), el("p", "", `${alert.affected_people_count} affected · ${alert.injured_count} injured · ${alert.medical_needs.join(", ")}`), el("p", "", `Team: ${alert.nearest_team.name} · ETA ${alert.eta_minutes} min · ${alert.status}`));
      const nextStatus = { SENT: "ACKNOWLEDGED", ACKNOWLEDGED: "TEAM_EN_ROUTE", TEAM_EN_ROUTE: "ON_SITE", ON_SITE: "RESOLVED" }[alert.status];
      if (nextStatus) {
        const label = { ACKNOWLEDGED: "Acknowledge", TEAM_EN_ROUTE: "Mark team en route", ON_SITE: "Mark on site", RESOLVED: "Resolve alert" }[nextStatus];
        const advance = el("button", "btn btn-secondary btn-sm", label); advance.type = "button"; advance.setAttribute("aria-label", `${label} for ${alert.village}`);
        advance.addEventListener("click", async () => { const path = nextStatus === "ACKNOWLEDGED" ? "acknowledge" : "status"; const options = { method: "POST" }; if (path === "status") { options.headers = {"Content-Type":"application/json"}; options.body = JSON.stringify({status:nextStatus}); } const res = await fetch(`/api/alerts/${encodeURIComponent(alert.alert_id)}/${path}`, options); if (res.ok) refreshAlerts(); }); card.appendChild(advance);
      }
      root.appendChild(card);
    });
  }

  async function refreshAlerts() {
    const res = await fetch("/api/alerts"); if (!res.ok) return;
    const data = await res.json(); (data.alerts || []).forEach((a) => state.alerts.set(a.alert_id, a)); renderAlerts();
  }

  function playAlertTone() {
    if (!state.soundEnabled) return;
    const audio = new AudioContext(); const oscillator = audio.createOscillator(); const gain = audio.createGain();
    oscillator.frequency.value = 880; gain.gain.value = 0.06; oscillator.connect(gain); gain.connect(audio.destination); oscillator.start(); oscillator.stop(audio.currentTime + 0.22);
    oscillator.onended = () => audio.close();
  }

  async function refreshEmergencyState() {
    const [statusRes, queueRes] = await Promise.all([fetch("/api/emergency/status"), fetch("/api/queue")]);
    const emergency = await statusRes.json(); const queue = await queueRes.json();
    document.getElementById("emergency-status-bar").hidden = !emergency.active;
    document.getElementById("emergency-activate-btn").hidden = emergency.active;
    document.getElementById("emergency-deactivate-btn").hidden = !emergency.active;
    const panel = document.getElementById("priority-queue-panel"); panel.hidden = !emergency.active;
    const content = document.getElementById("priority-queue-content"); clearNode(content);
    (queue.requests || []).forEach((order) => content.appendChild(el("p", "", `${order.emergency_level} · ${order.village || order.camp_name}, ${order.camp_state} · ${order.people_affected} affected / ${order.injured_count} injured · priority ${order.priority_score}`)));
    if (!queue.requests?.length) content.textContent = "No open emergency requests.";
  }

  async function setEmergencyMode(activate) {
    if (activate && !window.confirm("Activate Emergency Mode? All new requests will be treated as URGENT or above.")) return;
    const res = await fetch(`/api/emergency/${activate ? "activate" : "deactivate"}`, { method: "POST" });
    if (res.ok) refreshEmergencyState();
  }

  async function showVillageAssessment(villageId) {
    const card = document.getElementById("village-situation-card"); const content = document.getElementById("village-situation-content");
    if (!villageId) { card.hidden = true; return; }
    const village = state.villages.get(villageId); if (!village) return;
    card.hidden = false; content.textContent = "Calculating situation estimate…";
    const response = await fetch(`/api/villages/${encodeURIComponent(villageId)}/assessment?situation=flood`);
    if (!response.ok) { content.textContent = "Village assessment unavailable."; return; }
    const assessment = await response.json(); clearNode(content);
    const count = el("strong", "affected-count", "0"); count.id = "people-risk-count";
    content.append(el("p", "", `${village.name}, ${village.state} · Population ${village.population.toLocaleString()}`));
    const riskLine = el("p", "", "People at risk: "); riskLine.appendChild(count); content.appendChild(riskLine);
    content.append(el("p", "", `Vulnerable people: ${assessment.vulnerable_people.toLocaleString()} (${Object.entries(assessment.vulnerable_groups).map(([k,v])=>`${k.replaceAll("_", " ")}: ${v}`).join(", ")})`));
    content.append(el("p", "", `Nearest hospital: ${assessment.nearest_hospital_km} km · Response status: awaiting request`));
    content.append(el("p", "", `Estimated supplies/day: ${assessment.supplies_needed.water_litres.toLocaleString()} L water, ${assessment.supplies_needed.food_packets.toLocaleString()} food packets, ${assessment.supplies_needed.medicine_kits.toLocaleString()} medicine kits, ${assessment.supplies_needed.blankets.toLocaleString()} blankets`));
    const target = assessment.people_at_risk; const start = performance.now(); const duration = state.reducedMotion ? 0 : 650;
    const tick = (now) => { const ratio = duration ? Math.min(1, (now - start) / duration) : 1; count.textContent = Math.floor(target * ratio).toLocaleString(); if (ratio < 1) requestAnimationFrame(tick); };
    requestAnimationFrame(tick);
  }

  async function scanWeather() {
    const radar = document.getElementById("radar-scope");
    const summary = document.getElementById("weather-summary-text");
    radar.classList.add("is-loading");
    summary.textContent = `Scanning ${state.activeRegion} Open-Meteo cells...`;

    try {
      const qs = state.activeRegion && state.activeRegion !== "All"
        ? `?region=${encodeURIComponent(state.activeRegion)}`
        : "";
      const res = await fetch(`/api/weather${qs}`);
      const data = await res.json();
      updateWeatherState(data.conditions || [], data.danger_zones || []);
    } catch {
      summary.textContent = "Weather scan unavailable; using last state.";
    } finally {
      radar.classList.remove("is-loading");
    }
  }

  function updateWeatherState(conditions, dangerZones) {
    state.weatherConditions = conditions;
    state.dangerZones = dangerZones;

    const summary = document.getElementById("weather-summary-text");
    const sub = document.getElementById("weather-danger-list");
    const high = dangerZones.filter((z) => z.risk_level === "high").length;
    const med = dangerZones.filter((z) => z.risk_level === "medium").length;

    summary.textContent = `${conditions.length} active hub(s) scanned • ${dangerZones.length} danger zone(s)`;
    sub.textContent =
      dangerZones.length > 0
        ? `High Risk: ${high} | Medium Risk: ${med}`
        : "All scanned corridors LOW risk";

    renderMapOverlayFx();
    refreshKpis();
    if (state.activeTacticalTab === "dangers") renderTacticalTable();
  }

  function connectSseStream() {
    const pill = document.getElementById("connection-status");
    const text = document.getElementById("connection-text");
    const evtSource = new EventSource("/api/stream");

    evtSource.onopen = () => {
      pill.classList.remove("is-error");
      pill.classList.add("is-live");
      text.textContent = "SSE Live";
    };

    evtSource.onerror = () => {
      pill.classList.remove("is-live");
      pill.classList.add("is-error");
      text.textContent = "Reconnecting...";
    };

    evtSource.addEventListener("history", (ev) => {
      const payload = JSON.parse(ev.data);
      (payload.messages || []).forEach((m) => appendLogMessage(m, false));
    });

    evtSource.addEventListener("agent_message", (ev) => {
      const msg = JSON.parse(ev.data);
      appendLogMessage(msg, true);
      triggerSwarmPulse(msg.agent, msg.target);
    });

    evtSource.addEventListener("medical_alert", (ev) => {
      const alert = JSON.parse(ev.data); const wasCritical = state.alerts.get(alert.alert_id)?.severity === "CRITICAL";
      state.alerts.set(alert.alert_id, alert); renderAlerts();
      if (alert.severity === "CRITICAL" && !wasCritical) playAlertTone();
    });

    evtSource.addEventListener("vehicle_update", (ev) => {
      const veh = JSON.parse(ev.data);
      upsertVehicle(veh);
      syncVehicleMarkers();
      renderMapOverlayFx();
      refreshKpis();
      if (state.activeTacticalTab === "vehicles") renderTacticalTable();
    });

    evtSource.addEventListener("warehouse_update", (ev) => {
      const wh = JSON.parse(ev.data);
      state.warehouses.set(wh.id, wh);
      syncStaticMarkers();
      if (state.activeTacticalTab === "warehouses") renderTacticalTable();
    });

    evtSource.addEventListener("order_update", (ev) => {
      const order = JSON.parse(ev.data);
      state.orders.set(order.id, order);
      renderOrdersTable();
      refreshKpis();
      refreshAssignments();
    });

    evtSource.addEventListener("weather_update", (ev) => {
      const data = JSON.parse(ev.data);
      updateWeatherState(data.conditions || state.weatherConditions, data.danger_zones || []);
    });

    evtSource.addEventListener("route_update", (ev) => {
      const data = JSON.parse(ev.data);
      state.latestRouteFx = {
        selected: data.selected,
        rejected: data.rejected || [],
        drawn: false,
      };
      const bannerText = document.getElementById("route-explanation-text");
      if (bannerText && data.explanation) {
        bannerText.textContent = data.explanation;
      }
      renderMapOverlayFx();
    });
  }

  // ---------- FORM VALIDATION & SUBMISSION ----------
  function clearFormErrors() {
    ["camp-select", "qty-food", "qty-water", "qty-medicine", "qty-blankets", "priority-select", "notes-input"].forEach(
      (id) => {
        const input = document.getElementById(id);
        if (input) input.setAttribute("aria-invalid", "false");
      }
    );
    ["camp-error", "items-error", "priority-error", "notes-error"].forEach((id) => {
      const err = document.getElementById(id);
      if (err) err.textContent = "";
    });
  }

  function setFieldError(inputIds, errorId, message) {
    inputIds.forEach((id) => {
      const node = document.getElementById(id);
      if (node) node.setAttribute("aria-invalid", "true");
    });
    const errNode = document.getElementById(errorId);
    if (errNode) errNode.textContent = message;
  }

  async function handleReliefSubmit(ev) {
    ev.preventDefault();
    clearFormErrors();
    const statusBox = document.getElementById("form-status");
    statusBox.className = "form-status";
    statusBox.textContent = "";

    const camp = document.getElementById("camp-select").value.trim();
    const priority = document.getElementById("priority-select").value;
    const notes = document.getElementById("notes-input").value.trim();
    const itemFields = [
      ["food", "qty-food"],
      ["water", "qty-water"],
      ["medicine", "qty-medicine"],
      ["blankets", "qty-blankets"],
    ];

    let hasError = false;
    if (!camp) {
      setFieldError(["camp-select"], "camp-error", "Please select a target relief camp.");
      hasError = true;
    }

    const items = {};
    for (const [key, inputId] of itemFields) {
      const raw = Number(document.getElementById(inputId).value);
      if (!Number.isInteger(raw) || raw < 0 || raw > 10000) {
        setFieldError([inputId], "items-error", "Quantities must be whole numbers between 0 and 10,000.");
        hasError = true;
        break;
      }
      if (raw > 0) items[key] = raw;
    }

    if (!hasError && Object.keys(items).length === 0) {
      setFieldError(
        ["qty-food", "qty-water", "qty-medicine", "qty-blankets"],
        "items-error",
        "Enter a positive quantity for at least one supply item."
      );
      hasError = true;
    }

    if (notes.includes("<") || notes.includes(">")) {
      setFieldError(["notes-input"], "notes-error", "Field notes cannot contain < or > characters.");
      hasError = true;
    }

    if (hasError) return;

    const btn = document.getElementById("submit-request-btn");
    btn.disabled = true;
    statusBox.textContent = "Activating CommanderAgent swarm...";

    try {
      const res = await fetch("/api/requests", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ camp, items, priority, notes: notes || null }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Dispatch failed.");

      statusBox.classList.add("is-ok");
      statusBox.textContent = `Order ${data.order.id} dispatched via ${data.order.vehicle_name}!`;
      state.orders.set(data.order.id, data.order);
      renderOrdersTable();
      refreshKpis();
      if (data.order.camp_region) {
        focusRegion(data.order.camp_region);
      }
    } catch (err) {
      statusBox.classList.add("is-err");
      statusBox.textContent = err.message;
    } finally {
      btn.disabled = false;
    }
  }

  async function handleSimulateDisaster() {
    const btn = document.getElementById("simulate-disaster-btn");
    const regionSelect = document.getElementById("disaster-region-select");
    const chosenRegion = regionSelect ? regionSelect.value : "";
    const chosenVillage = document.getElementById("disaster-village-select").value;
    const chosenHazard = document.getElementById("disaster-type-select").value;
    const statusBox = document.getElementById("form-status");

    btn.disabled = true;
    statusBox.className = "form-status";
    statusBox.textContent = `Simulating ${chosenRegion || "pan-India"} disaster & emergency dispatches...`;

    try {
      const res = await fetch("/api/simulate-disaster", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          region: chosenRegion || null,
          disaster_type: chosenHazard || (chosenVillage ? "flood" : null),
          request_count: chosenVillage ? 1 : 3,
          emergency_level: chosenVillage ? "CRITICAL" : "NORMAL",
          village: chosenVillage || null,
          people_affected: chosenVillage ? 100 : 0,
          injured_count: chosenVillage ? 5 : 0,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Simulation failed.");

      (data.orders_created || []).forEach((o) => state.orders.set(o.id, o));
      renderOrdersTable();
      refreshKpis();
      if (data.region) {
        focusRegion(data.region);
      }
      statusBox.classList.add("is-ok");
      statusBox.textContent = `${data.scenario_name} (${data.region}): ${(data.orders_created || []).length} orders dispatched.`;
    } catch (err) {
      statusBox.classList.add("is-err");
      statusBox.textContent = err.message;
    } finally {
      btn.disabled = false;
    }
  }

  // ---------- BOOTSTRAP ----------
  document.addEventListener("DOMContentLoaded", async () => {
    initSwarmGraph();
    startAnimationLoop();

    document.getElementById("relief-form").addEventListener("submit", handleReliefSubmit);
    document.getElementById("simulate-disaster-btn").addEventListener("click", handleSimulateDisaster);
    document.getElementById("emergency-activate-btn").addEventListener("click", () => setEmergencyMode(true));
    document.getElementById("emergency-deactivate-btn").addEventListener("click", () => setEmergencyMode(false));
    document.getElementById("refresh-assignments-btn").addEventListener("click", refreshAssignments);
    document.getElementById("sound-toggle").addEventListener("click", (event) => {
      state.soundEnabled = !state.soundEnabled;
      event.currentTarget.setAttribute("aria-pressed", String(state.soundEnabled));
      event.currentTarget.textContent = state.soundEnabled ? "🔊 Sound On" : "🔇 Sound Off";
    });
    document.getElementById("disaster-village-select").addEventListener("change", (event) => showVillageAssessment(event.currentTarget.value));
    document.getElementById("refresh-weather-btn").addEventListener("click", scanWeather);
    document.getElementById("fit-india-btn").addEventListener("click", () => focusRegion("All"));

    document.querySelectorAll(".region-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        focusRegion(btn.dataset.region || "All");
      });
    });

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((b) => {
          b.classList.remove("active");
          b.setAttribute("aria-selected", "false");
        });
        btn.classList.add("active");
        btn.setAttribute("aria-selected", "true");
        state.activeTacticalTab = btn.dataset.tab || "vehicles";
        renderTacticalTable();
      });
    });

    await loadInitialState();
    connectSseStream();
  });
})();
