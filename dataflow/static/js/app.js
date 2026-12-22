/* DataFlow front-end: vanilla JS + SVG graph canvas. */
(() => {
  "use strict";

  const NODE_W = 176, NODE_H = 70;
  const TYPES = ["source", "vendor", "warehouse", "downstream"];
  const TYPE_LABEL = { source: "Source", vendor: "Vendor", warehouse: "Warehouse", downstream: "Downstream" };
  const SVG_NS = "http://www.w3.org/2000/svg";
  // Palette for custom (user-typed) groups; standard groups keep their CSS colours.
  const CUSTOM_COLORS = ["#38bdf8", "#facc15", "#4ade80", "#fb7185", "#c084fc", "#22d3ee", "#a3e635", "#f97316"];
  const groupKey = (t) => (t || "source").trim() || "source";
  const isStandard = (t) => TYPES.includes(groupKey(t));
  function typeLabel(t) {
    const k = groupKey(t);
    return TYPE_LABEL[k] || k;
  }
  function groupColor(t) {
    const k = groupKey(t);
    if (isStandard(k)) return getComputedStyle(document.documentElement).getPropertyValue("--" + k).trim() || "#94a3b8";
    let h = 0;
    for (const ch of k.toLowerCase()) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
    return CUSTOM_COLORS[h % CUSTOM_COLORS.length];
  }
  // Groups shown in the toolbar: the four standard groups plus any custom groups used in this flow.
  function flowGroups() {
    const groups = [...TYPES];
    for (const n of state.flow ? state.flow.nodes : []) {
      const k = groupKey(n.system_type);
      if (!groups.includes(k)) groups.push(k);
    }
    return groups;
  }
  function groupChoices() {
    const names = TYPES.map((t) => TYPE_LABEL[t]);
    for (const g of flowGroups()) if (!isStandard(g) && !names.includes(g)) names.push(g);
    return names;
  }

  // Public read-only share pages set data-shared-kind / data-shared-token on <body>.
  // Standalone HTML exports embed all flow data in window.DATAFLOW_EXPORT and make no network requests.
  const EMBEDDED = window.DATAFLOW_EXPORT && window.DATAFLOW_EXPORT.flows ? window.DATAFLOW_EXPORT : null;
  const SHARED = EMBEDDED
    ? { kind: "flow", token: "embedded", rootId: EMBEDDED.root_id }
    : document.body.dataset.sharedToken
    ? { kind: document.body.dataset.sharedKind, token: document.body.dataset.sharedToken, rootId: null }
    : null;
  const params = new URLSearchParams(location.search);
  let readOnly = !!SHARED;   // public share, a flow shared with the user as viewer, or View only mode
  // "View only" chosen on the Homepage (?mode=view): read-only even for owners/editors.
  const VIEW_MODE = !SHARED && params.get("mode") === "view";

  function sharedUrl(id) {
    const base = `/api/shared/${SHARED.kind}/${encodeURIComponent(SHARED.token)}`;
    if (SHARED.kind === "folder") return `${base}/flows/${id}`;
    if (SHARED.rootId === null || id === SHARED.rootId) return base;
    return `${base}/subflows/${id}`;
  }
  function applyReadOnly() {
    readOnly = !!SHARED || VIEW_MODE || (state.flow && state.flow.access === "viewer");
    document.body.classList.toggle("readonly", !!readOnly);
    document.body.classList.toggle("view-mode", VIEW_MODE);
    const pill = $("#mode-pill");
    if (pill) {
      const viewer = state.flow && state.flow.access === "viewer";
      pill.hidden = !(VIEW_MODE || viewer);
      pill.textContent = viewer && !VIEW_MODE ? "👁 View only (shared as viewer)" : "👁 View only";
    }
    const sw = $("#btn-switch-mode");
    if (sw) {
      const canEdit = state.flow && state.flow.access !== "viewer";
      sw.hidden = !(VIEW_MODE && canEdit);
      const id = state.flow ? state.flow.id : null;
      sw.href = "/builder?mode=edit" + (id ? "#flow=" + id : "");
    }
  }

  const state = {
    flows: [],
    flow: null,            // full flow detail
    view: { x: 0, y: 0, k: 1 },
    hiddenTypes: new Set(),
    ownerFilter: "",
    selection: null,       // {kind: 'node'|'edge', id}
    highlight: null,       // {name, node_ids, edge_ids, pathId}
    mode: null,            // null | 'connect' | 'path'
    connectFrom: null,
    pathDraft: { nodes: [], edges: [] },
    viewpoint: "graph",
    swimlanes: false,      // swimlane view toggle
    laneLayout: null,      // computed lane bands while swimlane view is on
    generatorBadge: {},    // flow id -> "llm" | "local" | "vsdx" | "local-fallback"
  };

  const $ = (sel) => document.querySelector(sel);
  // Assign a handler only if the element exists on this page (shared pages omit edit controls).
  const on = (sel, prop, fn) => { const e = $(sel); if (e) e[prop] = fn; };
  const svg = $("#canvas");
  const viewport = $("#viewport");

  // ------------------------------------------------------------ utilities
  function embeddedApi(url, options) {
    const method = (options.method || "GET").toUpperCase();
    if (method !== "GET") return Promise.reject(new Error("This exported file is read-only"));
    const m = /(\d+)(?:\/route)?$/.exec(url.split("?")[0]);
    const id = m ? Number(m[1]) : EMBEDDED.root_id;
    const flow = EMBEDDED.flows[String(id)] || (url.indexOf("/route") < 0 ? null : EMBEDDED.flows[String(EMBEDDED.root_id)]);
    if (!flow) return Promise.reject(new Error("Not found in this export"));
    return Promise.resolve(JSON.parse(JSON.stringify(flow)));
  }

  async function api(url, options = {}) {
    if (EMBEDDED) return embeddedApi(url, options);
    const opts = { headers: {}, credentials: "same-origin", ...options };
    if (VIEW_MODE) opts.headers["X-DataFlow-Mode"] = "view";
    if (opts.body !== undefined && typeof opts.body !== "string") {
      opts.body = JSON.stringify(opts.body);
      opts.headers["Content-Type"] = "application/json";
    }
    const res = await fetch(url, opts);
    if (res.status === 401) { window.location.href = "/login"; throw new Error("auth"); }
    const ct = res.headers.get("content-type") || "";
    const data = ct.includes("json") ? await res.json() : await res.text();
    if (!res.ok) throw new Error((data && data.error) || `Request failed (${res.status})`);
    return data;
  }

  let toastTimer;
  function toast(msg, isError = false) {
    const t = $("#toast");
    t.textContent = msg;
    t.classList.toggle("error", isError);
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, 2800);
  }

  function el(tag, attrs = {}, children = []) {
    const e = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    for (const c of [].concat(children)) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    return e;
  }

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function modal({ title, fields, okText = "OK" }) {
    return new Promise((resolve) => {
      const backdrop = $("#modal-backdrop");
      $("#modal-title").textContent = title;
      const body = $("#modal-body");
      body.innerHTML = fields.map((f, i) => {
        const id = `modal-f-${i}`;
        if (f.type === "datalist") {
        return '<div class="form-row"><label for="' + id + '">' + esc(f.label) + '</label>' +
          '<input id="' + id + '" type="text" list="' + id + '-list" value="' + esc(f.value || "") + '" placeholder="' + esc(f.placeholder || "") + '" autocomplete="off">' +
          '<datalist id="' + id + '-list">' + f.options.map((o) => '<option value="' + esc(o) + '">').join("") + '</datalist>' +
          (f.hint ? '<p class="small muted field-hint">' + esc(f.hint) + '</p>' : "") + "</div>";
      }
      if (f.type === "select") {
          return `<div class="form-row"><label for="${id}">${esc(f.label)}</label><select id="${id}">` +
            f.options.map((o) => `<option value="${esc(o.value)}" ${o.value === f.value ? "selected" : ""}>${esc(o.label)}</option>`).join("") +
            "</select></div>";
        }
        if (f.type === "textarea") {
          return `<div class="form-row"><label for="${id}">${esc(f.label)}</label><textarea id="${id}">${esc(f.value || "")}</textarea></div>`;
        }
        if (f.type === "html") return f.html;
        return `<div class="form-row"><label for="${id}">${esc(f.label)}</label><input id="${id}" type="text" value="${esc(f.value || "")}" placeholder="${esc(f.placeholder || "")}"></div>`;
      }).join("");
      $("#modal-ok").textContent = okText;
      backdrop.hidden = false;
      const first = body.querySelector("input, select, textarea");
      if (first) setTimeout(() => first.focus(), 30);
      const done = (ok) => {
        backdrop.hidden = true;
        $("#modal-ok").onclick = $("#modal-cancel").onclick = null;
        document.removeEventListener("keydown", onKey);
        if (!ok) return resolve(null);
        resolve(fields.map((f, i) => { const x = document.getElementById(`modal-f-${i}`); return x ? x.value : null; }));
      };
      const onKey = (ev) => {
        if (ev.key === "Escape") done(false);
        if (ev.key === "Enter" && ev.target.tagName !== "TEXTAREA") done(true);
      };
      $("#modal-ok").onclick = () => done(true);
      $("#modal-cancel").onclick = () => done(false);
      document.addEventListener("keydown", onKey);
    });
  }

  // ------------------------------------------------------------ data loading
  async function loadFlows() {
    if (SHARED) return;
    state.flows = await api("/api/flows");
    renderFlowList();
  }

  async function loadFlow(id, { fit = true } = {}) {
    state.flow = await api(SHARED ? sharedUrl(id) : `/api/flows/${id}`);
    if (SHARED && SHARED.rootId === null && SHARED.kind === "flow") SHARED.rootId = state.flow.id;
    applyReadOnly();
    state.selection = null;
    state.highlight = null;
    setMode(null);
    state.ownerFilter = "";
    if (!SHARED) {
      localStorage.setItem("dataflow:lastFlow", String(id));
      history.replaceState(null, "", location.pathname + location.search + `#flow=${id}`);
    }
    renderAll();
    if (fit) fitView();
    if (state.viewpoint === "gps") renderGps();
    window.dispatchEvent(new Event("dataflow:loaded"));
  }

  async function refreshFlow() {
    const sel = state.selection;
    state.flow = await api(`/api/flows/${state.flow.id}`);
    if (state.highlight && state.highlight.pathId) {
      const p = state.flow.paths.find((x) => x.id === state.highlight.pathId);
      state.highlight = p ? { ...p, pathId: p.id } : null;
    }
    state.selection = sel;
    await loadFlows();
    applyReadOnly();
    renderAll();
  }

  // ------------------------------------------------------------ rendering
  function renderAll() {
    renderFlowList();
    renderBreadcrumbs();
    renderPaths();
    renderSubflows();
    renderOwnerFilter();
    renderGroupControls();
    renderGraph();
    renderInspector();
    updatePathButtons();
  }

  function renderFlowList() {
    const ul = $("#flow-list");
    if (!ul) return;
    ul.innerHTML = "";
    const tops = state.flows.filter((f) => !f.parent_flow_id);
    for (const f of tops) {
      const li = document.createElement("li");
      li.dataset.id = f.id;
      if (state.flow && (state.flow.id === f.id || state.flow.breadcrumbs[0]?.id === f.id)) li.classList.add("active");
      li.innerHTML = `<span class="name">${esc(f.name)}</span><span class="meta">${f.node_count} nodes</span>` +
        `<button class="icon-btn" title="Delete flow" data-del="${f.id}">✕</button>`;
      li.onclick = (ev) => {
        if (ev.target.dataset.del) return;
        loadFlow(f.id);
      };
      li.querySelector("[data-del]").onclick = async (ev) => {
        ev.stopPropagation();
        if (!confirm(`Delete flow "${f.name}" and its sub-flows?`)) return;
        await api(`/api/flows/${f.id}`, { method: "DELETE" });
        await loadFlows();
        const next = state.flows.find((x) => !x.parent_flow_id);
        if (state.flow && state.flow.breadcrumbs[0]?.id === f.id) {
          if (next) await loadFlow(next.id); else { state.flow = null; renderAll(); }
        }
      };
      ul.appendChild(li);
    }
  }

  function renderBreadcrumbs() {
    const bc = $("#breadcrumbs");
    bc.innerHTML = "";
    if (!state.flow) return;
    state.flow.breadcrumbs.forEach((b, i, arr) => {
      if (i > 0) bc.insertAdjacentHTML("beforeend", "<span>›</span>");
      if (i === arr.length - 1) {
        bc.insertAdjacentHTML("beforeend", `<span class="current">${esc(b.name)}</span>`);
        const gen = state.generatorBadge[b.id];
        if (gen) {
          const label = { llm: "✨ AI generated", local: "⚙ Local parser", "local-fallback": "⚙ Local parser (LLM unavailable)", vsdx: "⇩ Imported from Visio", "repo-local": "⌥ From GitHub repo", "repo-llm": "⌥ From GitHub repo (AI)", "repo-local-fallback": "⌥ From GitHub repo" }[gen] || gen;
          bc.insertAdjacentHTML("beforeend", `<span class="gen-badge" title="How this flow was created">${label}</span>`);
        }
      } else {
        const a = document.createElement("a");
        a.textContent = b.name;
        a.onclick = () => loadFlow(b.id);
        bc.appendChild(a);
      }
    });
  }

  function renderPaths() {
    const ul = $("#path-list");
    ul.innerHTML = "";
    const paths = state.flow ? state.flow.paths : [];
    $("#path-empty").hidden = paths.length > 0;
    for (const p of paths) {
      const li = document.createElement("li");
      li.dataset.pathId = p.id;
      if (state.highlight && state.highlight.pathId === p.id) li.classList.add("active");
      li.innerHTML = `<span class="line-hl"></span><span class="name" title="${esc(p.description)}">${esc(p.name)}</span>` +
        `<span class="meta">${p.node_ids.length} steps</span>${readOnly ? "" : '<button class="icon-btn" title="Delete path">✕</button>'}`;
      li.onclick = () => highlightPath(p);
      const del = li.querySelector(".icon-btn");
      if (del) del.onclick = async (ev) => {
        ev.stopPropagation();
        if (!confirm(`Delete path "${p.name}"?`)) return;
        await api(`/api/paths/${p.id}`, { method: "DELETE" });
        if (state.highlight && state.highlight.pathId === p.id) state.highlight = null;
        await refreshFlow();
      };
      ul.appendChild(li);
    }
  }

  function renderSubflows() {
    const ul = $("#subflow-list");
    ul.innerHTML = "";
    const subs = state.flow ? state.flow.subflows : [];
    $("#subflow-empty").hidden = subs.length > 0;
    for (const s of subs) {
      const li = document.createElement("li");
      const node = state.flow.nodes.find((n) => n.id === s.parent_node_id);
      li.innerHTML = `<span class="name">${esc(s.name)}</span>` + (node ? `<span class="meta">↳ ${esc(node.name)}</span>` : "");
      li.onclick = () => loadFlow(s.id);
      ul.appendChild(li);
    }
  }

  function renderOwnerFilter() {
    const sel = $("#owner-filter");
    const owners = state.flow ? state.flow.owners : [];
    sel.innerHTML = '<option value="">All owners</option>' +
      owners.map((o) => `<option value="${esc(o)}" ${o === state.ownerFilter ? "selected" : ""}>${esc(o)}</option>`).join("");
  }

  function visibleNodes() {
    if (!state.flow) return [];
    return state.flow.nodes.filter((n) => !state.hiddenTypes.has(groupKey(n.system_type)));
  }

  function ownerMatchesNode(n, edgesByNode) {
    if (!state.ownerFilter) return true;
    if ((n.owner || "") === state.ownerFilter) return true;
    return (edgesByNode.get(n.id) || []).some((e) => (e.owner || "") === state.ownerFilter);
  }

  // Display coordinates: in swimlane view nodes are laid out into lane rows without
  // changing their saved x/y.
  function DX(n) { return state.swimlanes && n._dx !== undefined ? n._dx : n.x; }
  function DY(n) { return state.swimlanes && n._dy !== undefined ? n._dy : n.y; }

  const LANE_ORDER = ["Front Office", "Data Platform", "Finance & Risk", "External / Client"];
  const LANE_HEADER_W = 170, LANE_MIN_H = 130, LANE_PAD = 30;

  function computeLaneLayout() {
    const all = state.flow ? state.flow.nodes : [];
    const laneOf = (n) => (n.swimlane || "").trim();
    const lanes = [];
    for (const l of LANE_ORDER) if (all.some((n) => laneOf(n) === l)) lanes.push(l);
    for (const n of all) { const l = laneOf(n); if (l && !lanes.includes(l)) lanes.push(l); }
    lanes.sort((a, b) => {
      const ia = LANE_ORDER.indexOf(a), ib = LANE_ORDER.indexOf(b);
      if (ia >= 0 && ib >= 0) return ia - ib;
      if (ia >= 0) return -1;
      if (ib >= 0) return 1;
      return a.localeCompare(b);
    });
    if (all.some((n) => !laneOf(n))) lanes.push("");

    const minX = all.length ? Math.min(...all.map((n) => n.x)) : 0;
    const maxX = all.length ? Math.max(...all.map((n) => n.x + NODE_W)) : 800;
    const bands = [];
    let top = 0;
    for (const lane of lanes) {
      const members = all.filter((n) => laneOf(n) === lane).sort((a, b) => a.x - b.x || a.id - b.id);
      // Stack nodes that would overlap horizontally onto extra rows inside the lane.
      const rowEnds = [];
      for (const n of members) {
        const x = n.x - minX + LANE_HEADER_W + 40;
        let row = rowEnds.findIndex((end) => x >= end + 24);
        if (row < 0) { row = rowEnds.length; rowEnds.push(-Infinity); }
        rowEnds[row] = x + NODE_W;
        n._dx = x;
        n._row = row;
      }
      const rows = Math.max(1, rowEnds.length);
      const h = Math.max(LANE_MIN_H, LANE_PAD * 2 + rows * NODE_H + (rows - 1) * 24);
      for (const n of members) {
        const used = rowEnds.length * NODE_H + (rowEnds.length - 1) * 24;
        const startY = top + (h - used) / 2;
        n._dy = startY + n._row * (NODE_H + 24);
      }
      bands.push({ lane, label: lane || "Unassigned", top, height: h, count: members.length });
      top += h;
    }
    state.laneLayout = {
      bands,
      left: 0,
      right: Math.max(maxX - minX + LANE_HEADER_W + 120, 900),
      bottom: top,
    };
  }

  function laneAtY(y) {
    if (!state.laneLayout) return null;
    const bands = state.laneLayout.bands;
    for (const b of bands) if (y >= b.top && y < b.top + b.height) return b;
    return y < 0 ? bands[0] : bands[bands.length - 1];
  }

  function nodeCenter(n) { return { x: DX(n) + NODE_W / 2, y: DY(n) + NODE_H / 2 }; }

  // Point where the line from node center toward (tx, ty) exits the node rectangle.
  function borderPoint(n, tx, ty) {
    const c = nodeCenter(n);
    const dx = tx - c.x, dy = ty - c.y;
    if (dx === 0 && dy === 0) return c;
    const sx = dx !== 0 ? (NODE_W / 2 + 2) / Math.abs(dx) : Infinity;
    const sy = dy !== 0 ? (NODE_H / 2 + 2) / Math.abs(dy) : Infinity;
    const s = Math.min(sx, sy);
    return { x: c.x + dx * s, y: c.y + dy * s };
  }

  function renderGraph() {
    const gGroups = $("#layer-groups"), gEdges = $("#layer-edges"), gNodes = $("#layer-nodes");
    gGroups.innerHTML = ""; gEdges.innerHTML = ""; gNodes.innerHTML = "";
    applyView();
    if (!state.flow) return;

    if (state.swimlanes) computeLaneLayout();
    const nodes = visibleNodes();
    // Keep nodes that belong to the highlighted path visible even if their group is hidden.
    if (state.highlight) {
      for (const n of state.flow.nodes) {
        if (state.highlight.node_ids.includes(n.id) && !nodes.includes(n)) nodes.push(n);
      }
    }
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const edges = state.flow.edges.filter((e) => byId.has(e.source_id) && byId.has(e.target_id));
    const edgesByNode = new Map();
    for (const e of state.flow.edges) {
      for (const id of [e.source_id, e.target_id]) {
        if (!edgesByNode.has(id)) edgesByNode.set(id, []);
        edgesByNode.get(id).push(e);
      }
    }
    const hl = state.highlight;
    const hlNodes = new Set(hl ? hl.node_ids : []);
    const hlEdges = new Set(hl ? hl.edge_ids : []);
    const draftNodes = new Set(state.mode === "path" ? state.pathDraft.nodes : []);
    const draftEdges = new Set(state.mode === "path" ? state.pathDraft.edges : []);

    // Swimlane bands
    if (state.swimlanes && state.laneLayout) {
      const L = state.laneLayout;
      L.bands.forEach((b, i) => {
        const g = el("g", { class: "lane" + (b.lane ? "" : " unassigned") });
        g.appendChild(el("rect", { class: "lane-band" + (i % 2 ? " alt" : ""), x: L.left, y: b.top, width: L.right - L.left, height: b.height }));
        g.appendChild(el("rect", { class: "lane-header-bg", x: L.left, y: b.top, width: LANE_HEADER_W, height: b.height }));
        const words = b.label.split(" ");
        // Wrap long lane names onto two lines.
        const lines = b.label.length > 16 && words.length > 1
          ? [words.slice(0, Math.ceil(words.length / 2)).join(" "), words.slice(Math.ceil(words.length / 2)).join(" ")]
          : [b.label];
        const midY = b.top + b.height / 2;
        lines.forEach((ln, j) => {
          g.appendChild(el("text", { class: "lane-header", x: L.left + 16, y: midY + (j - (lines.length - 1) / 2) * 17 + 5 }, ln));
        });
        g.appendChild(el("text", { class: "lane-count", x: L.left + 16, y: midY + (lines.length - 1) * 8.5 + 24 }, b.count + (b.count === 1 ? " node" : " nodes")));
        gGroups.appendChild(g);
      });
    }

    // Group backdrops per system type
    for (const type of state.swimlanes ? [] : flowGroups()) {
      const members = nodes.filter((n) => groupKey(n.system_type) === type);
      if (!members.length) continue;
      const pad = 26;
      const minX = Math.min(...members.map((n) => DX(n))) - pad;
      const minY = Math.min(...members.map((n) => DY(n))) - pad - 12;
      const maxX = Math.max(...members.map((n) => DX(n) + NODE_W)) + pad;
      const maxY = Math.max(...members.map((n) => DY(n) + NODE_H)) + pad;
      const g = el("g", { class: "group" });
      const bg = el("rect", { class: `group-bg ${isStandard(type) ? type : "custom"}`, x: minX, y: minY, width: maxX - minX, height: maxY - minY, rx: 18 });
      const gl = el("text", { class: `group-label ${isStandard(type) ? type : "custom"}`, x: minX + 12, y: minY + 16 },
        `${isStandard(type) ? TYPE_LABEL[type] + "s" : type} · ${members.length}`);
      if (!isStandard(type)) { const c = groupColor(type); bg.style.stroke = c; gl.style.fill = c; }
      g.appendChild(bg);
      g.appendChild(gl);
      if (hl) g.classList.add("dim");
      gGroups.appendChild(g);
    }

    // Count parallel edges between the same pair to offset curves
    const pairCount = new Map();
    const pairIndex = new Map();
    for (const e of edges) {
      const key = [e.source_id, e.target_id].sort((a, b) => a - b).join("-");
      pairCount.set(key, (pairCount.get(key) || 0) + 1);
    }

    for (const e of edges) {
      const a = byId.get(e.source_id), b = byId.get(e.target_id);
      const key = [e.source_id, e.target_id].sort((x, y) => x - y).join("-");
      const idx = pairIndex.get(key) || 0;
      pairIndex.set(key, idx + 1);
      const total = pairCount.get(key);
      const ca = nodeCenter(a), cb = nodeCenter(b);
      let mx = (ca.x + cb.x) / 2, my = (ca.y + cb.y) / 2;
      const dx = cb.x - ca.x, dy = cb.y - ca.y;
      const len = Math.hypot(dx, dy) || 1;
      const bend = (idx - (total - 1) / 2) * 50 + (Math.abs(dy) > Math.abs(dx) * 0.6 ? 40 : 0);
      mx += (-dy / len) * bend; my += (dx / len) * bend;
      const p1 = borderPoint(a, mx, my), p2 = borderPoint(b, mx, my);
      const d = `M ${p1.x} ${p1.y} Q ${mx} ${my} ${p2.x} ${p2.y}`;

      const isHl = hlEdges.has(e.id);
      const isSel = state.selection && state.selection.kind === "edge" && state.selection.id === e.id;
      const inDraft = draftEdges.has(e.id);
      const cls = ["edge"];
      if (isSel) cls.push("selected");
      if (isHl || inDraft) cls.push("hl");
      const g = el("g", { class: "edge-group", "data-edge-id": e.id });
      if (hl && !isHl) g.classList.add("dim");
      if (state.ownerFilter && (e.owner || "") !== state.ownerFilter) g.classList.add("owner-dim");
      const marker = isHl || inDraft ? "arrow-hl" : isSel ? "arrow-sel" : "arrow";
      g.appendChild(el("path", { class: cls.join(" "), d, "marker-end": `url(#${marker})` }));
      const hit = el("path", { class: "edge-hit", d });
      hit.addEventListener("pointerdown", (ev) => ev.stopPropagation());
      hit.addEventListener("click", (ev) => { ev.stopPropagation(); onEdgeClick(e); });
      g.appendChild(hit);
      // Label at the curve midpoint (t = 0.5), offset perpendicular to the edge so it
      // doesn't collide with neighbouring edges or node bodies.
      let lx = 0.25 * p1.x + 0.5 * mx + 0.25 * p2.x, ly = 0.25 * p1.y + 0.5 * my + 0.25 * p2.y;
      const tx = p2.x - p1.x, ty = p2.y - p1.y, tl = Math.hypot(tx, ty) || 1;
      let nx = -ty / tl, ny = tx / tl;
      if (ny > 0.3 || (Math.abs(ny) <= 0.3 && nx < 0)) { nx = -nx; ny = -ny; }  // prefer above / right
      // Horizontal edges: lift the label clear above the node bodies (half node height + margin).
      const horiz = Math.abs(tx) >= Math.abs(ty);
      const off = horiz ? NODE_H / 2 + 12 : 14;
      lx += nx * off; ly += ny * off;
      if (e.name) {
        g.appendChild(el("text", { class: "edge-label" + (isHl ? " hl" : isSel ? " selected" : ""), x: lx, y: ly + 4, "text-anchor": "middle" }, e.name));
      }
      gEdges.appendChild(g);
    }

    for (const n of nodes) {
      const isHl = hlNodes.has(n.id);
      const isSel = state.selection && state.selection.kind === "node" && state.selection.id === n.id;
      const gk = groupKey(n.system_type);
      const cls = ["node", isStandard(gk) ? gk : "custom"];
      if (isSel) cls.push("selected");
      if (isHl) cls.push("hl");
      if (draftNodes.has(n.id)) cls.push("in-path-build");
      if (state.mode === "connect" && state.connectFrom === n.id) cls.push("connect-src");
      const g = el("g", { class: cls.join(" "), transform: `translate(${DX(n)} ${DY(n)})`, "data-node-id": n.id });
      if (hl && !isHl) g.classList.add("dim");
      if (!ownerMatchesNode(n, edgesByNode)) g.classList.add("owner-dim");
      g.appendChild(el("rect", { class: "body", width: NODE_W, height: NODE_H }));
      g.appendChild(el("rect", { class: "accent-bar", x: 0, y: 12, width: 5, height: NODE_H - 24 }));
      const typeText = el("text", { class: "type", x: 16, y: 18 }, typeLabel(gk).length > 24 ? typeLabel(gk).slice(0, 23) + "…" : typeLabel(gk));
      g.appendChild(typeText);
      if (!isStandard(gk)) {
        const c = groupColor(gk);
        typeText.style.fill = c;
        g.querySelector(".accent-bar").style.fill = c;
      }
      g.appendChild(el("text", { class: "title", x: 16, y: 38 }, n.name.length > 21 ? n.name.slice(0, 20) + "…" : n.name));
      if (n.owner) g.appendChild(el("text", { class: "owner", x: 16, y: 56 }, "👤 " + (n.owner.length > 22 ? n.owner.slice(0, 21) + "…" : n.owner)));
      if (n.subflow_id) {
        const badge = el("g", { class: "subflow-badge", transform: `translate(${NODE_W - 62} ${-10})` });
        badge.appendChild(el("rect", { width: 66, height: 18 }));
        badge.appendChild(el("text", { x: 33, y: 13, "text-anchor": "middle" }, "sub-flow ↗"));
        badge.addEventListener("pointerdown", (ev) => ev.stopPropagation());
        badge.addEventListener("click", (ev) => { ev.stopPropagation(); loadFlow(n.subflow_id); });
        g.appendChild(badge);
      }
      if (isHl) {
        const step = hl.node_ids.indexOf(n.id) + 1;
        const b = el("g", { class: "step-badge", transform: "translate(0 0)" });
        b.appendChild(el("circle", { r: 11 }));
        b.appendChild(el("text", { "text-anchor": "middle", y: 4 }, String(step)));
        g.appendChild(b);
      }
      g.addEventListener("pointerdown", (ev) => onNodePointerDown(ev, n, g));
      gNodes.appendChild(g);
    }
  }

  function applyView() {
    const { x, y, k } = state.view;
    viewport.setAttribute("transform", `translate(${x} ${y}) scale(${k})`);
    $("#zoom-level").textContent = Math.round(k * 100) + "%";
    const grid = $("#grid");
    grid.setAttribute("patternTransform", `translate(${x} ${y}) scale(${k})`);
  }

  function fitView() {
    const nodes = visibleNodes();
    const rect = svg.getBoundingClientRect();
    if (!nodes.length || !rect.width) { state.view = { x: 0, y: 0, k: 1 }; applyView(); return; }
    const pad = 70;
    let minX = Math.min(...nodes.map((n) => DX(n))) - pad, minY = Math.min(...nodes.map((n) => DY(n))) - pad;
    let maxX = Math.max(...nodes.map((n) => DX(n) + NODE_W)) + pad, maxY = Math.max(...nodes.map((n) => DY(n) + NODE_H)) + pad;
    if (state.swimlanes && state.laneLayout) {
      minX = Math.min(minX, state.laneLayout.left - 10);
      minY = Math.min(minY, state.laneLayout.bands[0]?.top ?? minY) - 10;
      maxY = Math.max(maxY, state.laneLayout.bottom + 10);
    }
    const topInset = 70;
    const k = Math.min(1.25, Math.max(0.2, Math.min(rect.width / (maxX - minX), (rect.height - topInset - 50) / (maxY - minY))));
    state.view = {
      k,
      x: (rect.width - (maxX - minX) * k) / 2 - minX * k,
      y: topInset + (rect.height - topInset - (maxY - minY) * k) / 2 - minY * k,
    };
    applyView();
  }

  function zoomAt(factor, cx, cy) {
    const rect = svg.getBoundingClientRect();
    if (cx === undefined) { cx = rect.width / 2; cy = rect.height / 2; }
    const v = state.view;
    const k2 = Math.min(3, Math.max(0.15, v.k * factor));
    const wx = (cx - v.x) / v.k, wy = (cy - v.y) / v.k;
    state.view = { k: k2, x: cx - wx * k2, y: cy - wy * k2 };
    applyView();
  }

  // ------------------------------------------------------------ inspector
  function renderInspector() {
    const empty = $("#inspector-empty"), nBox = $("#inspector-node"), eBox = $("#inspector-edge");
    nBox.hidden = true; eBox.hidden = true; empty.hidden = false;
    if (!state.flow) return;
    const f = state.flow;
    $("#flow-meta").innerHTML = `<dt>Flow</dt><dd>${esc(f.name)}</dd>` +
      (f.description ? `<dt>Description</dt><dd>${esc(f.description)}</dd>` : "") +
      `<dt>Nodes / connections</dt><dd>${f.nodes.length} / ${f.edges.length}</dd>` +
      `<dt>Saved paths</dt><dd>${f.paths.length}</dd>` +
      (f.parent_flow_id ? `<dt>Parent</dt><dd><a href="#" id="goto-parent" style="color:var(--accent-2)">${esc(f.breadcrumbs[f.breadcrumbs.length - 2]?.name || "")}</a></dd>` : "");
    const gp = $("#goto-parent");
    if (gp) gp.onclick = (ev) => { ev.preventDefault(); loadFlow(f.parent_flow_id); };

    const sel = state.selection;
    if (!sel) return;
    if (sel.kind === "node") {
      const n = f.nodes.find((x) => x.id === sel.id);
      if (!n) { state.selection = null; return; }
      empty.hidden = true; nBox.hidden = false;
      if (readOnly) {
        nBox.innerHTML = `<span class="badge"><i class="dot" style="background:${groupColor(n.system_type)}"></i>${esc(typeLabel(n.system_type))} node</span>
          <h3 style="margin:8px 0 4px">${esc(n.name)}</h3>
          <dl class="flow-meta">
            ${n.swimlane ? `<dt>Swimlane</dt><dd>${esc(n.swimlane)}</dd>` : ""}
            ${n.owner ? `<dt>Owner</dt><dd>${esc(n.owner)}</dd>` : ""}
            ${n.narration ? `<dt>Narration</dt><dd>${esc(n.narration)}</dd>` : ""}
            ${n.description ? `<dt>Description</dt><dd>${esc(n.description)}</dd>` : ""}
          </dl>
          ${n.subflow_id ? '<div class="inspector-actions"><button class="btn" id="n-subflow">Open sub-flow ↗</button></div>' : ""}`;
        const sb = $("#n-subflow");
        if (sb) sb.onclick = () => loadFlow(n.subflow_id);
        return;
      }
      nBox.innerHTML = `
        <span class="badge"><i class="dot" style="background:${groupColor(n.system_type)}"></i>${esc(typeLabel(n.system_type))} node</span>
        <div class="form-row"><label>Name</label><input id="n-name" value="${esc(n.name)}"></div>
        <div class="form-row"><label for="n-type">Group (system type)</label><input id="n-type" list="group-options" value="${esc(typeLabel(n.system_type))}" placeholder="Pick a group or type a new one" autocomplete="off">
          <datalist id="group-options">${groupChoices().map((g) => `<option value="${esc(g)}">`).join("")}</datalist>
          <p class="small muted field-hint">Choose a standard group or type any new group name.</p></div>
        <div class="form-row"><label>Swimlane</label><input id="n-swimlane" list="swimlane-options" value="${esc(n.swimlane || "")}" placeholder="e.g. Front Office">
          <datalist id="swimlane-options">${[...new Set([...(f.swimlanes || []), "Front Office", "Data Platform", "Finance & Risk", "External / Client"])].map((o) => `<option value="${esc(o)}">`).join("")}</datalist></div>
        <div class="form-row"><label>Owner (team member)</label><input id="n-owner" list="owner-options" value="${esc(n.owner)}" placeholder="e.g. Lena (Data Eng)">
          <datalist id="owner-options">${f.owners.map((o) => `<option value="${esc(o)}">`).join("")}</datalist></div>
        <div class="form-row"><label>Narration (GPS view)</label><input id="n-narration" value="${esc(n.narration)}" placeholder="e.g. Investment order is getting booked"></div>
        <div class="form-row"><label>Description</label><textarea id="n-desc">${esc(n.description)}</textarea></div>
        <div class="inspector-actions">
          <button class="btn accent" id="n-save">Save</button>
          <button class="btn" id="n-connect">⇢ Connect from here</button>
          <button class="btn" id="n-subflow">${n.subflow_id ? "Open sub-flow ↗" : "+ Create sub-flow"}</button>
          <button class="btn danger" id="n-delete">Delete node</button>
        </div>`;
      $("#n-save").onclick = async () => {
        try {
          await api(`/api/nodes/${n.id}`, { method: "PATCH", body: {
            name: $("#n-name").value, system_type: $("#n-type").value, owner: $("#n-owner").value,
            swimlane: $("#n-swimlane").value,
            narration: $("#n-narration").value, description: $("#n-desc").value } });
          await refreshFlow(); toast("Node saved");
        } catch (e) { toast(e.message, true); }
      };
      $("#n-connect").onclick = () => { setMode("connect"); state.connectFrom = n.id; updateBanner(); renderGraph(); };
      $("#n-subflow").onclick = () => openOrCreateSubflow(n);
      $("#n-delete").onclick = async () => {
        if (!confirm(`Delete node "${n.name}" and its connections?`)) return;
        await api(`/api/nodes/${n.id}`, { method: "DELETE" });
        state.selection = null; await refreshFlow();
      };
    } else if (sel.kind === "edge") {
      const e = f.edges.find((x) => x.id === sel.id);
      if (!e) { state.selection = null; return; }
      const s = f.nodes.find((n) => n.id === e.source_id), t = f.nodes.find((n) => n.id === e.target_id);
      empty.hidden = true; eBox.hidden = false;
      if (readOnly) {
        eBox.innerHTML = `<span class="badge">Connection</span><h3 style="margin:8px 0 4px">${esc(s?.name)} → ${esc(t?.name)}</h3>` +
          (e.name ? `<dl class="flow-meta"><dt>Name</dt><dd>${esc(e.name)}</dd></dl>` : "") +
          (e.owner ? `<dl class="flow-meta"><dt>Owner</dt><dd>${esc(e.owner)}</dd></dl>` : "");
        return;
      }
      eBox.innerHTML = `
        <span class="badge">Connection</span>
        <p class="muted" style="margin-top:0">${esc(s?.name)} → ${esc(t?.name)}</p>
        <div class="form-row"><label>Connection name</label><input id="e-name" value="${esc(e.name)}"></div>
        <div class="form-row"><label>Owner (team member)</label><input id="e-owner" value="${esc(e.owner)}"></div>
        <div class="inspector-actions">
          <button class="btn accent" id="e-save">Save</button>
          ${state.mode === "path" ? '<button class="btn" id="e-addpath">Add to path</button>' : ""}
          <button class="btn danger" id="e-delete">Delete connection</button>
        </div>`;
      $("#e-save").onclick = async () => {
        await api(`/api/edges/${e.id}`, { method: "PATCH", body: { name: $("#e-name").value, owner: $("#e-owner").value } });
        await refreshFlow(); toast("Connection saved");
      };
      $("#e-delete").onclick = async () => {
        if (!confirm("Delete this connection?")) return;
        await api(`/api/edges/${e.id}`, { method: "DELETE" });
        state.selection = null; await refreshFlow();
      };
      const add = $("#e-addpath");
      if (add) add.onclick = () => onEdgeClick(e);
    }
  }

  async function openOrCreateSubflow(n) {
    if (n.subflow_id) return loadFlow(n.subflow_id);
    const res = await modal({ title: `Create sub-flow for "${n.name}"`, okText: "Create",
      fields: [{ label: "Sub-flow name", value: `${n.name} (sub-flow)` }] });
    if (!res) return;
    const sub = await api(`/api/nodes/${n.id}/subflow`, { method: "POST", body: { name: res[0] } });
    await loadFlows();
    loadFlow(sub.id);
  }

  // ------------------------------------------------------------ interactions
  function onNodeClick(n) {
    if (state.mode === "connect") return handleConnectClick(n);
    if (state.mode === "path") return handlePathNodeClick(n);
    state.selection = { kind: "node", id: n.id };
    renderGraph(); renderInspector();
  }

  function onEdgeClick(e) {
    if (state.mode === "path") return handlePathEdgeClick(e);
    state.selection = { kind: "edge", id: e.id };
    renderGraph(); renderInspector();
  }

  async function handleConnectClick(n) {
    if (state.connectFrom === null) {
      state.connectFrom = n.id; updateBanner(); renderGraph(); return;
    }
    if (state.connectFrom === n.id) { state.connectFrom = null; updateBanner(); renderGraph(); return; }
    const from = state.flow.nodes.find((x) => x.id === state.connectFrom);
    const res = await modal({ title: `Connect ${from.name} → ${n.name}`, okText: "Create",
      fields: [{ label: "Connection name", placeholder: "e.g. Daily pull" }, { label: "Owner (optional)" }] });
    state.connectFrom = null;
    if (res) {
      try {
        await api(`/api/flows/${state.flow.id}/edges`, { method: "POST", body: { source_id: from.id, target_id: n.id, name: res[0], owner: res[1] } });
        await refreshFlow();
      } catch (e) { toast(e.message, true); }
    }
    updateBanner(); renderGraph();
  }

  function handlePathNodeClick(n) {
    const d = state.pathDraft;
    if (d.nodes.length && d.nodes[d.nodes.length - 1] === n.id) { d.nodes.pop(); updateBanner(); renderGraph(); return; }
    d.nodes.push(n.id);
    updateBanner(); renderGraph();
  }

  function handlePathEdgeClick(e) {
    const d = state.pathDraft;
    const i = d.edges.indexOf(e.id);
    if (i >= 0) d.edges.splice(i, 1); else d.edges.push(e.id);
    updateBanner(); renderGraph();
  }

  function setMode(mode) {
    state.mode = mode;
    state.connectFrom = null;
    if (mode === "path") { state.pathDraft = { nodes: [], edges: [] }; state.highlight = null; }
    $("#btn-connect")?.classList.toggle("active", mode === "connect");
    $("#btn-new-path")?.classList.toggle("active", mode === "path");
    updateBanner();
  }

  function updateBanner() {
    const b = $("#mode-banner");
    if (!state.mode) { b.hidden = true; return; }
    b.hidden = false;
    if (state.mode === "connect") {
      const from = state.flow?.nodes.find((x) => x.id === state.connectFrom);
      b.innerHTML = `<span>${from ? `Connecting from <b>${esc(from.name)}</b>. Click the target node.` : "Connect: click the source node, then the target node."}</span><button class="btn" data-cancel>Done</button>`;
    } else if (state.mode === "path") {
      const d = state.pathDraft;
      const names = d.nodes.map((id) => state.flow.nodes.find((n) => n.id === id)?.name).filter(Boolean);
      b.innerHTML = `<span>Build path: click nodes in order${names.length ? " — <b>" + names.map(esc).join(" → ") + "</b>" : ""}${d.edges.length ? ` (+${d.edges.length} edges)` : ""}</span>` +
        `<button class="btn accent" data-save ${d.nodes.length >= 2 || d.edges.length ? "" : "disabled"}>Save path</button><button class="btn" data-cancel>Cancel</button>`;
      const save = b.querySelector("[data-save]");
      if (save) save.onclick = savePathDraft;
    }
    b.querySelector("[data-cancel]").onclick = () => { setMode(null); renderGraph(); renderPaths(); };
  }

  async function savePathDraft() {
    const d = state.pathDraft;
    const res = await modal({ title: "Save path", okText: "Save",
      fields: [{ label: "Path name", placeholder: "e.g. Order booking to custodian settlement" }, { label: "Description (optional)", type: "textarea" }] });
    if (!res) return;
    const body = { name: res[0], description: res[1] };
    if (d.nodes.length >= 2) body.node_ids = d.nodes; else body.edge_ids = d.edges;
    try {
      const p = await api(`/api/flows/${state.flow.id}/paths`, { method: "POST", body });
      setMode(null);
      await refreshFlow();
      highlightPath(p);
      toast(`Saved path "${p.name}"`);
    } catch (e) { toast(e.message, true); }
  }

  async function autoRoute() {
    if (!SHARED) {
      try {
        const r = await api(`/api/flows/${state.flow.id}/route`);
        if (r && r.node_ids && r.node_ids.length >= 2) return { name: "Auto route", node_ids: r.node_ids, edge_ids: r.edge_ids || [] };
      } catch (e) { /* ignore */ }
    }
    return clientLongestRoute();
  }

  function clientLongestRoute() {
    const f = state.flow;
    const out = new Map(f.nodes.map((n) => [n.id, []]));
    f.edges.forEach((e) => out.get(e.source_id)?.push(e));
    let best = [];
    const dfs = (id, chain, seen) => {
      if (chain.length > best.length) best = chain.slice();
      for (const e of out.get(id) || []) {
        if (seen.has(e.target_id)) continue;
        seen.add(e.target_id); chain.push(e.target_id);
        dfs(e.target_id, chain, seen);
        chain.pop(); seen.delete(e.target_id);
      }
    };
    const targets = new Set(f.edges.map((e) => e.target_id));
    for (const n of f.nodes) if (!targets.has(n.id)) dfs(n.id, [n.id], new Set([n.id]));
    if (best.length < 2) return null;
    const ids = new Set();
    for (let i = 0; i < best.length - 1; i++) {
      const e = f.edges.find((x) => x.source_id === best[i] && x.target_id === best[i + 1]);
      if (e) ids.add(e.id);
    }
    return { name: "Auto route", node_ids: best, edge_ids: [...ids] };
  }

  function highlightPath(p) {
    if (state.mode) setMode(null);
    if (state.highlight && state.highlight.pathId === p.id) { state.highlight = null; }
    else state.highlight = { ...p, pathId: p.id };
    // Make sure nodes on the path are visible.
    if (state.highlight) {
      for (const id of p.node_ids) {
        const n = state.flow.nodes.find((x) => x.id === id);
        if (n) state.hiddenTypes.delete(groupKey(n.system_type));
      }
      syncGroupToggles();
    }
    renderGraph(); renderPaths(); updatePathButtons();
  }

  function updatePathButtons() {
    $("#btn-clear-path").hidden = !state.highlight;
    $("#btn-path").classList.toggle("active", !!state.highlight);
  }

  function syncGroupToggles() {
    document.querySelectorAll("#group-toggles .toggle").forEach((b) => b.classList.toggle("on", !state.hiddenTypes.has(b.dataset.type)));
  }

  // Rebuild the group show/hide chips and the legend from the groups used in this flow
  // (standard groups plus any custom groups the user typed).
  let groupSignature = null;
  function renderGroupControls() {
    const box = $("#group-toggles");
    if (!box) return;
    const groups = flowGroups();
    const sig = groups.join("\u0000");
    if (sig !== groupSignature) {
      groupSignature = sig;
      box.innerHTML = '<span class="tool-label">Groups</span>' + groups.map((g) =>
        '<button class="chip toggle on" data-type="' + esc(g) + '" title="Show or hide the ' + esc(typeLabel(g)) + ' group">' +
        '<i class="dot" style="background:' + groupColor(g) + '"></i>' + esc(isStandard(g) ? TYPE_LABEL[g] + "s" : g) + "</button>").join("");
      const legend = $("#legend");
      if (legend) {
        legend.innerHTML = groups.map((g) => '<span><i class="dot" style="background:' + groupColor(g) + '"></i>' + esc(typeLabel(g)) + "</span>").join("") +
          '<span><i class="line-hl"></i>Highlighted path</span>';
      }
    }
    syncGroupToggles();
  }

  // Node drag
  let drag = null;
  function clientToWorld(ev) {
    const rect = svg.getBoundingClientRect();
    return { x: (ev.clientX - rect.left - state.view.x) / state.view.k, y: (ev.clientY - rect.top - state.view.y) / state.view.k };
  }

  function onNodePointerDown(ev, n, g) {
    if (ev.button !== 0) return;
    if (readOnly) {
      ev.stopPropagation();
      drag = { node: n, g, dx: 0, dy: 0, startX: ev.clientX, startY: ev.clientY, moved: false, laneMode: false, locked: true };
      return;
    }
    ev.stopPropagation();
    const w = clientToWorld(ev);
    drag = { node: n, g, dx: w.x - DX(n), dy: w.y - DY(n), startX: ev.clientX, startY: ev.clientY, moved: false,
             laneMode: state.swimlanes };
    g.setPointerCapture?.(ev.pointerId);
  }

  window.addEventListener("pointermove", (ev) => {
    if (!drag) return;
    if (Math.hypot(ev.clientX - drag.startX, ev.clientY - drag.startY) > 3) drag.moved = true;
    if (!drag.moved) return;
    const w = clientToWorld(ev);
    if (drag.laneMode) {
      // Horizontal position is saved; vertical position only decides the lane on drop.
      const minX = Math.min(...state.flow.nodes.map((m) => m.x));
      drag.node._dx = Math.round(w.x - drag.dx);
      drag.node._dy = Math.round(w.y - drag.dy);
      drag.node._pendingX = Math.round(drag.node._dx - LANE_HEADER_W - 40 + minX);
      drag.dropY = drag.node._dy + NODE_H / 2;
      updateDragVisual(drag);
    } else {
      drag.node.x = Math.round(w.x - drag.dx);
      drag.node.y = Math.round(w.y - drag.dy);
      renderGraph();
    }
  });

  function updateDragVisual(d) {
    const g = document.querySelector(`.node[data-node-id="${d.node.id}"]`);
    if (g) g.setAttribute("transform", `translate(${d.node._dx} ${d.node._dy})`);
    const band = laneAtY(d.node._dy + NODE_H / 2);
    document.querySelectorAll(".lane-band").forEach((r, i) => {
      r.classList.toggle("drop-target", !!band && state.laneLayout.bands[i] === band);
    });
  }

  window.addEventListener("pointerup", async () => {
    if (!drag) return;
    const d = drag; drag = null;
    if (d.locked) { onNodeClick(d.node); return; }
    if (d.moved && d.laneMode) {
      const band = laneAtY(d.dropY ?? (d.node._dy + NODE_H / 2));
      const body = { x: d.node._pendingX ?? d.node.x };
      if (band && (band.lane || "") !== (d.node.swimlane || "")) body.swimlane = band.lane;
      try {
        await api(`/api/nodes/${d.node.id}`, { method: "PATCH", body });
        if (body.swimlane !== undefined) toast(`Moved "${d.node.name}" to ${band.label}`);
        await refreshFlow();
      } catch (e) { toast("Could not save position", true); }
    } else if (d.moved) {
      try { await api(`/api/nodes/${d.node.id}`, { method: "PATCH", body: { x: d.node.x, y: d.node.y } }); }
      catch (e) { toast("Could not save position", true); }
    } else {
      onNodeClick(d.node);
    }
  });

  // Pan
  let pan = null;
  svg.addEventListener("pointerdown", (ev) => {
    if (ev.button !== 0 && ev.button !== 1) return;
    pan = { x: ev.clientX, y: ev.clientY, vx: state.view.x, vy: state.view.y, moved: false };
    svg.classList.add("panning");
  });
  window.addEventListener("pointermove", (ev) => {
    if (!pan) return;
    const dx = ev.clientX - pan.x, dy = ev.clientY - pan.y;
    if (Math.hypot(dx, dy) > 3) pan.moved = true;
    state.view.x = pan.vx + dx; state.view.y = pan.vy + dy;
    applyView();
  });
  window.addEventListener("pointerup", () => {
    if (pan && !pan.moved) {
      // click on empty canvas: clear selection
      if (state.selection) { state.selection = null; renderGraph(); renderInspector(); }
    }
    pan = null;
    svg.classList.remove("panning");
  });

  svg.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    const rect = svg.getBoundingClientRect();
    zoomAt(Math.exp(-ev.deltaY * 0.0015), ev.clientX - rect.left, ev.clientY - rect.top);
  }, { passive: false });

  // ------------------------------------------------------------ toolbar wiring
  $("#btn-zoom-in").onclick = () => zoomAt(1.2);
  $("#btn-zoom-out").onclick = () => zoomAt(1 / 1.2);
  $("#btn-zoom-fit").onclick = fitView;

  if ($("#group-toggles")) $("#group-toggles").addEventListener("click", (ev) => {
    const b = ev.target.closest(".toggle");
    if (!b) return;
    (() => {
      const t = b.dataset.type;
      if (state.hiddenTypes.has(t)) state.hiddenTypes.delete(t); else state.hiddenTypes.add(t);
      syncGroupToggles(); renderGraph();
    })();
  });

  $("#btn-swimlanes").onclick = () => {
    state.swimlanes = !state.swimlanes;
    $("#btn-swimlanes").classList.toggle("active", state.swimlanes);
    $("#btn-swimlanes").setAttribute("aria-pressed", String(state.swimlanes));
    renderGraph();
    fitView();
  };

  if ($("#owner-filter")) $("#owner-filter").onchange =(ev) => { state.ownerFilter = ev.target.value; renderGraph(); };

  $("#btn-path").onclick = async () => {
    if (!state.flow) return;
    if (state.highlight) { state.highlight = null; renderGraph(); renderPaths(); updatePathButtons(); return; }
    if (state.flow.paths.length) { highlightPath(state.flow.paths[0]); return; }
    const route = await autoRoute();
    if (route) { highlightPath(route); return; }
    if (readOnly) return toast("No paths in this flow.");
    setMode("path"); renderGraph();
    toast("No saved paths yet — click nodes in order to build one.");
  };
  $("#btn-clear-path").onclick = () => { state.highlight = null; renderGraph(); renderPaths(); updatePathButtons(); };
  if ($("#btn-new-path")) $("#btn-new-path").onclick =() => { if (!state.flow) return; setMode(state.mode === "path" ? null : "path"); renderGraph(); renderPaths(); };
  if ($("#btn-connect")) $("#btn-connect").onclick =() => { if (!state.flow) return; setMode(state.mode === "connect" ? null : "connect"); renderGraph(); };

  if ($("#btn-add-node")) $("#btn-add-node").onclick =async () => {
    if (!state.flow) return;
    const res = await modal({ title: "Add node", okText: "Add", fields: [
      { label: "Name", placeholder: "e.g. Settlement System" },
      { label: "Group (system type)", type: "datalist", value: "Source", options: groupChoices(),
        placeholder: "Pick a group or type a new one", hint: "Choose a standard group (Source, Vendor, Warehouse, Downstream) or type any new group name." },
      { label: "Owner (optional)" },
      { label: "Swimlane (optional)", placeholder: "e.g. Front Office" },
      { label: "Narration (optional, GPS view)", placeholder: "e.g. Investment order is getting booked" },
    ] });
    if (!res || !res[0].trim()) return;
    const rect = svg.getBoundingClientRect();
    const x = Math.round((rect.width / 2 - state.view.x) / state.view.k - NODE_W / 2);
    const y = Math.round((rect.height / 2 - state.view.y) / state.view.k - NODE_H / 2);
    try {
      const n = await api(`/api/flows/${state.flow.id}/nodes`, { method: "POST",
        body: { name: res[0], system_type: res[1], owner: res[2], swimlane: res[3], narration: res[4], x, y } });
      state.selection = { kind: "node", id: n.id };
      await refreshFlow();
    } catch (e) { toast(e.message, true); }
  };

  if ($("#btn-new-flow")) $("#btn-new-flow").onclick =async () => {
    const res = await modal({ title: "New flow", okText: "Create", fields: [
      { label: "Flow name", placeholder: "e.g. Payments Settlement" }, { label: "Description (optional)", type: "textarea" }] });
    if (!res || !res[0].trim()) return;
    const f = await api("/api/flows", { method: "POST", body: { name: res[0], description: res[1] } });
    await loadFlows();
    loadFlow(f.id);
  };

  // Export (standalone interactive HTML)
  if ($("#btn-export")) $("#btn-export").onclick = () => {
    if (!state.flow) return;
    const url = `/api/flows/${state.flow.id}/export/html`;
    // Download the self-contained interactive HTML file directly.
    const a = document.createElement("a");
    a.href = url + "?download=1";
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
    toast("Downloading interactive HTML export…");
    // Offer to open it as well (read-only view, works offline, can be shared or attached in Jira).
    modal({ title: "Export as interactive HTML", okText: "Close", fields: [{ type: "html", html:
      `<p>The interactive HTML export of <b>${esc(state.flow.name)}</b> is downloading.</p>
       <p class="muted">It is a single self-contained file: the diagram, swimlanes, groups, saved paths and sub-flows, with pan/zoom, group show/hide, path highlighting and sub-flow drill-down. It works offline and can be shared or attached to a Jira issue.</p>
       <p><a href="${url}" target="_blank" rel="noopener" style="color:var(--accent-2)">Open export in a new tab ↗</a> ·
       <a href="${url}?download=1" download style="color:var(--accent-2)">Download again</a></p>` }] });
  };

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && state.mode) { setMode(null); renderGraph(); }
    if ((ev.key === "Delete" || ev.key === "Backspace") && state.selection && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) {
      const btn = state.selection.kind === "node" ? $("#n-delete") : $("#e-delete");
      if (btn) btn.click();
    }
  });

  // ------------------------------------------------------------ import / AI build
  async function openImportModal(tab = "vsdx") {
    const backdrop = $("#import-backdrop");
    backdrop.hidden = false;
    setImportTab(tab);
    $("#import-error").hidden = true;
    try {
      const st = await api("/api/flows/generate/status");
      $("#llm-status").textContent = st.llm_configured
        ? `LLM configured (${st.llm_model}). Untick "Use LLM" to use the free local parser instead.`
        : "No LLM configured — the free built-in local parser will be used. Set LLM_API_KEY (and optionally LLM_API_BASE / LLM_MODEL) to use an LLM.";
      $("#gen-use-llm").checked = !!st.llm_configured;
      $("#gen-use-llm").disabled = !st.llm_configured;
      $("#repo-llm-status").textContent = st.llm_configured
        ? `LLM configured (${st.llm_model}). Tick the box to let it refine the architecture.`
        : "No LLM configured — the free built-in repo analyzer will be used.";
      $("#repo-use-llm").checked = false;
      $("#repo-use-llm").disabled = !st.llm_configured;
    } catch (e) { /* ignore */ }
  }

  function setImportTab(tab) {
    document.querySelectorAll(".import-tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    $("#import-vsdx").hidden = tab !== "vsdx";
    $("#import-text").hidden = tab !== "text";
    $("#import-repo").hidden = tab !== "repo";
  }

  function importError(msg) {
    const e = $("#import-error");
    e.textContent = msg;
    e.hidden = false;
  }

  async function afterImport(flow) {
    state.generatorBadge[flow.id] = flow.generator;
    $("#import-backdrop").hidden = true;
    await loadFlows();
    await loadFlow(flow.id);
    const gen = { llm: "Generated with the configured LLM", local: "Generated with the free local parser",
                  "local-fallback": "LLM unavailable — generated with the free local parser", vsdx: "Imported from Visio",
                  "repo-local": "Built from the GitHub repo with the free local analyzer",
                  "repo-llm": "Built from the GitHub repo with the configured LLM",
                  "repo-local-fallback": "LLM unavailable — built from the GitHub repo with the free local analyzer" }[flow.generator] || "";
    toast(`Created "${flow.name}" · ${flow.nodes.length} nodes, ${flow.edges.length} connections. ${gen}`);
  }

  if (SHARED) {
    // Read-only public page: none of the editing / import / share controls exist.
  } else {
  $("#btn-import").onclick = () => openImportModal("vsdx");
  $("#btn-import-side").onclick = () => openImportModal("vsdx");
  $("#import-close").onclick = () => { $("#import-backdrop").hidden = true; };
  $("#import-backdrop").addEventListener("click", (ev) => { if (ev.target.id === "import-backdrop") $("#import-backdrop").hidden = true; });
  document.querySelectorAll(".import-tab").forEach((b) => { b.onclick = () => setImportTab(b.dataset.tab); });

  $("#vsdx-submit").onclick = async () => {
    const file = $("#vsdx-file").files[0];
    if (!file) return importError("Choose a .vsdx file first.");
    const fd = new FormData();
    fd.append("file", file);
    if ($("#vsdx-name").value.trim()) fd.append("name", $("#vsdx-name").value.trim());
    $("#vsdx-submit").disabled = true;
    try {
      const res = await fetch("/api/flows/import/vsdx", { method: "POST", body: fd, credentials: "same-origin" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Import failed");
      await afterImport(data);
    } catch (e) { importError(e.message); }
    finally { $("#vsdx-submit").disabled = false; }
  };

  $("#gen-submit").onclick = async () => {
    const prompt = $("#gen-prompt").value.trim();
    if (!prompt) return importError("Describe the flow or paste arrow notation first.");
    $("#gen-submit").disabled = true;
    try {
      const flow = await api("/api/flows/generate", { method: "POST", body: {
        name: $("#gen-name").value.trim(), prompt, use_llm: $("#gen-use-llm").checked } });
      await afterImport(flow);
    } catch (e) { importError(e.message); }
    finally { $("#gen-submit").disabled = false; }
  };

  $("#repo-submit").onclick = async () => {
    const repo_url = $("#repo-url").value.trim();
    if (!repo_url) return importError("Enter a GitHub repository URL or owner/repo first.");
    $("#repo-submit").disabled = true;
    $("#repo-submit").textContent = "Analyzing repo…";
    try {
      const flow = await api("/api/flows/import/repo", { method: "POST", body: {
        repo_url, name: $("#repo-name").value.trim(), use_llm: $("#repo-use-llm").checked } });
      await afterImport(flow);
    } catch (e) { importError(e.message); }
    finally { $("#repo-submit").disabled = false; $("#repo-submit").textContent = "Build from repo"; }
  };
  $("#repo-url").addEventListener("keydown", (ev) => { if (ev.key === "Enter") $("#repo-submit").click(); });

  // ------------------------------------------------------------ share dialog
  const shareState = { type: null, id: null };
  async function openShareDialog(type, id) {
    shareState.type = type; shareState.id = id;
    $("#share-backdrop").hidden = false;
    await renderShareDialog();
  }
  async function renderShareDialog(note = "") {
    const { type, id } = shareState;
    const body = $("#share-body");
    let st;
    try { st = await api(`/api/shares/${type}/${id}`); }
    catch (e) { body.innerHTML = `<p class="flash">${esc(e.message)}</p>`; return; }
    $("#share-title").textContent = `Share ${type} “${st.name}”`;
    const url = st.share_url ? location.origin + st.share_url : "";
    body.innerHTML = `
      <h4 class="share-h">Shareable read-only link</h4>
      <p class="muted small">Anyone with the link can open this ${type} in a browser without signing in. They can highlight paths, toggle swimlanes, and zoom or pan, but cannot edit.</p>
      <label class="checkbox small"><input type="checkbox" id="share-link-toggle" ${st.is_shared ? "checked" : ""}> Enable read-only link</label>
      <div class="share-link-row" ${st.is_shared ? "" : "hidden"}>
        <input id="share-link" type="text" readonly value="${esc(url)}">
        <button class="btn" id="share-copy">Copy</button>
        <a class="btn" id="share-open" href="${esc(st.share_url || "#")}" target="_blank" rel="noopener">Open</a>
        <button class="btn ghost" id="share-regen" title="Generate a new link and invalidate the old one">↻ New link</button>
      </div>
      <h4 class="share-h">Invite by email</h4>
      <p class="muted small">Invited teammates see this ${type} under <b>Shared with me</b> on their Homepage when they sign in with this email.</p>
      <div class="share-invite-row">
        <input id="share-email" type="email" placeholder="teammate@example.com">
        <select id="share-role"><option value="viewer">Viewer</option><option value="editor">Editor</option></select>
        <button class="btn accent" id="share-invite">Invite</button>
      </div>
      <ul class="list share-invites" id="share-invites">${st.invites.map((i) => '<li><span class="name">' + esc(i.email) + '</span><span class="meta">' + esc(i.role) + '</span><button class="icon-btn" data-remove="' + i.id + '" title="Remove">✕</button></li>').join("") || '<li class="muted small">No invites yet.</li>'}</ul>
      <div class="flash" id="share-note" ${note ? "" : "hidden"}>${esc(note)}</div>`;
    $("#share-link-toggle").onchange = async (ev) => {
      await api(`/api/shares/${type}/${id}/link`, { method: "POST", body: { enabled: ev.target.checked } });
      renderShareDialog(ev.target.checked ? "Read-only link enabled." : "Read-only link disabled.");
    };
    const copy = $("#share-copy");
    if (copy) copy.onclick = async () => {
      try { await navigator.clipboard.writeText(url); toast("Link copied"); }
      catch (e) { $("#share-link").select(); document.execCommand("copy"); toast("Link copied"); }
    };
    const regen = $("#share-regen");
    if (regen) regen.onclick = async () => {
      await api(`/api/shares/${type}/${id}/link`, { method: "POST", body: { enabled: true, regenerate: true } });
      renderShareDialog("New link generated. The previous link no longer works.");
    };
    $("#share-invite").onclick = async () => {
      const email = $("#share-email").value.trim();
      try {
        await api(`/api/shares/${type}/${id}/invites`, { method: "POST", body: { email, role: $("#share-role").value } });
        renderShareDialog(`Invited ${email}.`);
      } catch (e) { renderShareDialog(e.message); }
    };
    $("#share-email").addEventListener("keydown", (ev) => { if (ev.key === "Enter") $("#share-invite").click(); });
    body.querySelectorAll("[data-remove]").forEach((b) => {
      b.onclick = async () => { await api(`/api/shares/invites/${b.dataset.remove}`, { method: "DELETE" }); renderShareDialog("Invite removed."); };
    });
  }
  if ($("#share-close")) $("#share-close").onclick = () => { $("#share-backdrop").hidden = true; };
  if ($("#share-backdrop")) $("#share-backdrop").addEventListener("click", (ev) => { if (ev.target.id === "share-backdrop") $("#share-backdrop").hidden = true; });
  $("#btn-share-flow").onclick = () => {
    if (!state.flow) return toast("Open a flow first", true);
    if (state.flow.access && state.flow.access !== "owner") return toast("Only the owner can share this flow", true);
    openShareDialog("flow", state.flow.breadcrumbs[0]?.id || state.flow.id);
  };

  document.querySelectorAll(".example-chip").forEach((b) => {
    b.onclick = () => { $("#gen-prompt").value = b.dataset.example; };
  });

  }

  // ------------------------------------------------------------ viewpoints
  document.querySelectorAll(".view-switch .tab").forEach((tab) => {
    tab.onclick = () => {
      state.viewpoint = tab.dataset.view;
      document.querySelectorAll(".view-switch .tab").forEach((t) => t.classList.toggle("active", t === tab));
      $("#gps-view").hidden = state.viewpoint !== "gps";
      if (state.viewpoint === "gps") renderGps();
      else gpsStop();
    };
  });

  // ------------------------------------------------------------ GPS windshield view
  // A perspective "windshield" drive along a saved path, drawn with the 2D canvas API
  // (works without WebGL). Stops are landmarks beside the road; the camera drives
  // forward between stops when playing or stepping, and the narration shows at each stop.
  const gps = { index: 0, pos: 0, timer: null, raf: null, anim: null, pathId: null, driving: false, lastTs: 0, scroll: 0, ready: false };
  const GPS_TRAVEL_MS = 1700, GPS_DWELL_MS = 1500, GPS_STOP_GAP = 70, GPS_CAM_BACK = 34;

  function gpsCanvas() { return $("#gps-canvas"); }
  function gpsCtx() {
    const c = gpsCanvas();
    if (!c) return null;
    try { return c.getContext("2d"); } catch (e) { return null; }
  }

  function renderGps() {
    const sel = $("#gps-path");
    const paths = state.flow ? state.flow.paths : [];
    const keep = gps.pathId && paths.some((p) => p.id === gps.pathId) ? String(gps.pathId) : null;
    sel.innerHTML = paths.map((p) => '<option value="' + p.id + '">' + esc(p.name) + "</option>").join("") || '<option value="">No saved paths</option>';
    if (keep) sel.value = keep;
    else if (state.highlight?.pathId) sel.value = String(state.highlight.pathId);
    gpsStop();
    gpsCancelAnim();
    gps.index = 0; gps.pos = 0;
    gps.pathId = Number(sel.value) || null;
    drawGpsStep();
    gpsStartLoop();
  }
  function gpsPath() {
    const id = Number($("#gps-path").value);
    return state.flow?.paths.find((p) => p.id === id) || null;
  }
  function gpsStops(p) {
    return p ? p.node_ids.map((id) => state.flow.nodes.find((x) => x.id === id)).filter(Boolean) : [];
  }

  function drawGpsStep() {
    const p = gpsPath();
    const narration = $("#gps-narration");
    const hud = $("#gps-hud");
    const stops = gpsStops(p);
    if (!p || !stops.length) {
      narration.textContent = "Save a path to start the journey.";
      if (hud) hud.hidden = true;
      gps.index = 0; gps.pos = 0;
      gpsDraw();
      return;
    }
    gps.index = Math.max(0, Math.min(gps.index, stops.length - 1));
    gps.pos = gps.index;
    gpsUpdateCaption();
    gpsDraw();
    drawGpsFallback();
  }

  function gpsUpdateCaption() {
    const p = gpsPath();
    const stops = gpsStops(p);
    const narration = $("#gps-narration");
    const hud = $("#gps-hud");
    if (!stops.length) return;
    const cur = stops[gps.driving ? Math.min(stops.length - 1, Math.floor(gps.pos + 0.0001)) : gps.index];
    if (gps.driving) {
      const a = gps.anim;
      const forward = !a || a.to >= a.from;
      const next = stops[Math.max(0, Math.min(stops.length - 1, forward ? Math.ceil(gps.pos - 0.0001) : Math.floor(gps.pos + 0.0001)))];
      narration.textContent = next ? (forward ? "Driving to " : "Returning to ") + next.name + "…" : "";
    } else {
      narration.textContent = cur ? (cur.narration || "Now at " + cur.name) : "";
    }
    if (hud) {
      hud.hidden = false;
      const at = gps.driving ? stops[Math.max(0, Math.min(stops.length - 1, Math.round(gps.pos)))] : stops[Math.max(0, Math.min(gps.index, stops.length - 1))];
      hud.innerHTML = '<span class="gps-hud-step">Stop ' + (gps.index + 1) + " / " + stops.length + "</span>" +
        '<span class="gps-hud-name"><i class="dot" style="background:' + groupColor(at.system_type) + '"></i>' + esc(at.name) + "</span>" +
        '<span class="gps-hud-path">' + esc(p.name) + "</span>";
    }
  }

  // ---- animation between stops
  function gpsCancelAnim() {
    gps.anim = null;
    gps.driving = false;
  }
  function gpsGoTo(target, { animate = true } = {}) {
    const stops = gpsStops(gpsPath());
    if (!stops.length) return;
    target = Math.max(0, Math.min(target, stops.length - 1));
    const from = gps.pos;
    gps.index = target;
    if (!animate || Math.abs(target - from) < 0.001 || !gps.ready) {
      gpsCancelAnim();
      gps.pos = target;
      gpsUpdateCaption();
      gpsDraw();
      return gpsArrive();
    }
    gps.driving = true;
    gps.anim = { from, to: target, start: performance.now(), dur: GPS_TRAVEL_MS * Math.min(2, Math.max(0.6, Math.abs(target - from))) };
    gpsUpdateCaption();
  }
  function gpsArrive() {
    if (gps.timer) {
      // playing: dwell at the stop, then continue
      clearTimeout(gps.dwell);
      gps.dwell = setTimeout(() => {
        if (!gps.timer) return;
        const stops = gpsStops(gpsPath());
        if (gps.index >= stops.length - 1) return gpsStop();
        gpsGoTo(gps.index + 1);
      }, GPS_DWELL_MS);
    }
  }
  function gpsTickAnim(ts) {
    if (!gps.anim) return;
    const a = gps.anim;
    let t = Math.min(1, (ts - a.start) / a.dur);
    const e = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;  // ease in-out
    gps.pos = a.from + (a.to - a.from) * e;
    if (t >= 1) {
      gps.pos = a.to;
      gps.anim = null;
      gps.driving = false;
      gpsUpdateCaption();
      gpsArrive();
    } else if (Math.floor(ts / 250) !== Math.floor((gps._capTs || 0) / 250)) {
      gps._capTs = ts;
      gpsUpdateCaption();
    }
  }

  function gpsStartLoop() {
    if (gps.raf || !gps.ready) return;
    const loop = (ts) => {
      gps.raf = null;
      if (state.viewpoint !== "gps") return;
      const dt = gps.lastTs ? Math.min(64, ts - gps.lastTs) : 16;
      gps.lastTs = ts;
      gpsTickAnim(ts);
      if (gps.driving) gps.scroll += dt * 0.02;
      gpsDraw(ts);
      gps.raf = requestAnimationFrame(loop);
    };
    gps.raf = requestAnimationFrame(loop);
  }

  // ---- drawing
  function gpsRoundRect(ctx, x, y, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  function gpsDraw(ts = performance.now()) {
    const canvas = gpsCanvas();
    const ctx = gpsCtx();
    const stage = $("#gps-stage");
    if (!canvas || !ctx || !stage) return;
    const rect = stage.getBoundingClientRect();
    const W = Math.max(320, Math.round(rect.width)), H = Math.max(240, Math.round(rect.height));
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    if (canvas.width !== W * dpr || canvas.height !== H * dpr) {
      canvas.width = W * dpr; canvas.height = H * dpr;
      canvas.style.width = W + "px"; canvas.style.height = H + "px";
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const horizon = H * 0.40;
    const camH = 3.2;          // camera height above the road (world units)
    const focal = H * 0.95;
    const roadHalf = 5.2;
    const camZ = gps.pos * GPS_STOP_GAP - GPS_CAM_BACK;
    const project = (x, z, y = 0) => {
      const dz = Math.max(0.6, z - camZ);
      const s = focal / dz;
      return { x: W / 2 + x * s, y: horizon + (camH - y) * s, s, dz };
    };

    // Sky
    const sky = ctx.createLinearGradient(0, 0, 0, horizon + 40);
    sky.addColorStop(0, "#070a1f");
    sky.addColorStop(0.6, "#1b1a4a");
    sky.addColorStop(1, "#4a3b7a");
    ctx.fillStyle = sky;
    ctx.fillRect(0, 0, W, H);
    // Stars
    ctx.fillStyle = "#ffffffaa";
    for (let i = 0; i < 60; i++) {
      const sx = ((i * 97.13) % 1 * 0 + ((i * 7919) % 1000) / 1000) * W;
      const sy = (((i * 104729) % 1000) / 1000) * horizon * 0.8;
      ctx.fillRect(sx, sy, 1.4, 1.4);
    }
    // Distant skyline / hills on the horizon for depth
    ctx.fillStyle = "#151538";
    ctx.beginPath();
    ctx.moveTo(0, horizon + 2);
    for (let i = 0; i <= 24; i++) {
      const x = (i / 24) * W;
      const h = 10 + ((i * 37) % 5) * 9 + (i % 3) * 6;
      ctx.lineTo(x, horizon - h);
      ctx.lineTo(x + W / 48, horizon - h);
    }
    ctx.lineTo(W, horizon + 2);
    ctx.closePath();
    ctx.fill();
    // Horizon glow
    const glow = ctx.createRadialGradient(W / 2, horizon, 0, W / 2, horizon, W * 0.45);
    glow.addColorStop(0, "#f59e0b33");
    glow.addColorStop(1, "#f59e0b00");
    ctx.fillStyle = glow;
    ctx.fillRect(0, horizon - 120, W, 160);

    // Ground
    const ground = ctx.createLinearGradient(0, horizon, 0, H);
    ground.addColorStop(0, "#1a2338");
    ground.addColorStop(1, "#0a0f1c");
    ctx.fillStyle = ground;
    ctx.fillRect(0, horizon, W, H - horizon);

    const far = camZ + 900;
    const near = camZ + 0.8;
    const quad = (x1, x2, zNear, zFar, color) => {
      const a = project(x1, zFar), b = project(x2, zFar), c = project(x2, zNear), d = project(x1, zNear);
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.lineTo(c.x, c.y); ctx.lineTo(d.x, d.y);
      ctx.closePath();
      ctx.fill();
    };
    // Shoulders and road, receding to the vanishing point
    quad(-roadHalf - 2.2, -roadHalf, near, far, "#2b3448");
    quad(roadHalf, roadHalf + 2.2, near, far, "#2b3448");
    quad(-roadHalf, roadHalf, near, far, "#262c3b");

    // Edge lines
    const line = (x, color, width) => {
      const a = project(x, far), b = project(x, near);
      ctx.strokeStyle = color; ctx.lineWidth = width;
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
    };
    line(-roadHalf + 0.35, "#e2e8f0cc", 2);
    line(roadHalf - 0.35, "#e2e8f0cc", 2);

    // Dashed centre line (dashes move toward the viewer while driving)
    const dashLen = 7, gap = 7, period = dashLen + gap;
    const offset = ((gps.scroll * 30) % period + period) % period;
    let z = camZ - period + offset;
    const zEnd = camZ + 700;
    ctx.fillStyle = "#fbbf24dd";
    while (z < zEnd) {
      const z0 = Math.max(z, near), z1 = Math.min(z + dashLen, zEnd);
      if (z1 > z0 && z + dashLen > camZ) {
        const a = project(-0.14, z1), b = project(0.14, z1), c = project(0.14, z0), d = project(-0.14, z0);
        ctx.beginPath();
        ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.lineTo(c.x, c.y); ctx.lineTo(d.x, d.y);
        ctx.closePath(); ctx.fill();
      }
      z += period;
    }

    // Roadside posts for a sense of speed and depth
    for (let k = Math.floor(camZ / 20) * 20; k < camZ + 600; k += 20) {
      if (k < near) continue;
      for (const side of [-1, 1]) {
        const base = project(side * (roadHalf + 3.2), k);
        const top = project(side * (roadHalf + 3.2), k, 1.6);
        ctx.strokeStyle = "#94a3b8aa";
        ctx.lineWidth = Math.max(1, 0.12 * base.s);
        ctx.beginPath(); ctx.moveTo(base.x, base.y); ctx.lineTo(top.x, top.y); ctx.stroke();
        ctx.fillStyle = "#fde68acc";
        ctx.fillRect(top.x - 0.15 * base.s, top.y, 0.3 * base.s, 0.25 * base.s);
      }
    }

    // Landmarks: one per stop, alternating sides of the road, drawn far-to-near
    const stops = gpsStops(gpsPath());
    const order = stops.map((n, i) => i).sort((a, b) => b - a);
    const currentIdx = gps.driving ? -1 : gps.index;
    for (const i of order) {
      const node = stops[i];
      const zStop = i * GPS_STOP_GAP;
      if (zStop < camZ + 2) continue;           // already passed behind the vehicle
      const side = i % 2 === 0 ? 1 : -1;
      const color = groupColor(node.system_type);
      const isCurrent = i === currentIdx;
      const passed = i < gps.pos - 0.05;

      // Marker stripe across the road at the stop
      const m0 = project(-roadHalf, zStop - 0.8), m1 = project(roadHalf, zStop - 0.8);
      const m2 = project(roadHalf, zStop + 0.8), m3 = project(-roadHalf, zStop + 0.8);
      ctx.fillStyle = isCurrent ? "#fbbf2488" : "#ffffff22";
      ctx.beginPath(); ctx.moveTo(m0.x, m0.y); ctx.lineTo(m1.x, m1.y); ctx.lineTo(m2.x, m2.y); ctx.lineTo(m3.x, m3.y);
      ctx.closePath(); ctx.fill();

      // Building block set back from the road
      const bx0 = side * (roadHalf + 3.5), bx1 = side * (roadHalf + 13);
      const height = 9 + (i % 3) * 2.5;
      const face = [project(bx0, zStop - 6, 0), project(bx1, zStop - 6, 0), project(bx1, zStop - 6, height), project(bx0, zStop - 6, height)];
      const back = [project(bx0, zStop + 8, 0), project(bx1, zStop + 8, 0), project(bx1, zStop + 8, height), project(bx0, zStop + 8, height)];
      ctx.fillStyle = passed ? "#1b2336" : "#222c45";
      ctx.beginPath(); ctx.moveTo(face[3].x, face[3].y); ctx.lineTo(back[3].x, back[3].y); ctx.lineTo(back[2].x, back[2].y); ctx.lineTo(face[2].x, face[2].y);
      ctx.closePath(); ctx.fill();
      ctx.fillStyle = passed ? "#161d2e" : "#1a2238";
      ctx.beginPath(); ctx.moveTo(face[1].x, face[1].y); ctx.lineTo(back[1].x, back[1].y); ctx.lineTo(back[2].x, back[2].y); ctx.lineTo(face[2].x, face[2].y);
      ctx.closePath(); ctx.fill();
      ctx.fillStyle = passed ? "#1e2638" : "#26314d";
      ctx.beginPath(); ctx.moveTo(face[0].x, face[0].y); ctx.lineTo(face[1].x, face[1].y); ctx.lineTo(face[2].x, face[2].y); ctx.lineTo(face[3].x, face[3].y);
      ctx.closePath(); ctx.fill();
      ctx.strokeStyle = color; ctx.globalAlpha = passed ? 0.45 : 0.9;
      ctx.lineWidth = Math.max(1, 0.12 * face[0].s);
      ctx.stroke();
      ctx.globalAlpha = 1;
      // Windows
      const fs = face[0].s;
      ctx.fillStyle = isCurrent ? "#fde68acc" : "#93c5fd55";
      const cols = 4, rows = 3;
      for (let c = 0; c < cols; c++) {
        for (let r = 0; r < rows; r++) {
          const wx = bx0 + (bx1 - bx0) * (0.14 + c * 0.22);
          const wy = 1.8 + r * 2.4;
          const wp = project(wx, zStop - 6, wy);
          const ww = Math.abs(bx1 - bx0) * 0.12 * fs, wh = 1.3 * fs;
          if (ww > 0.7) ctx.fillRect(wp.x - ww / 2, wp.y - wh, ww, wh);
        }
      }

      // Road sign on a pole at the roadside, facing the driver
      const poleX = side * (roadHalf + 1.6);
      const poleBase = project(poleX, zStop);
      const signBottom = 3.6, signH = 3.0, signW = 11;
      const sb = project(poleX, zStop, signBottom);
      ctx.strokeStyle = "#cbd5e1";
      ctx.lineWidth = Math.max(1, 0.18 * poleBase.s);
      ctx.beginPath(); ctx.moveTo(poleBase.x, poleBase.y); ctx.lineTo(sb.x, sb.y); ctx.stroke();
      const cx = poleX + side * (signW / 2 - 0.6);
      const c = project(cx, zStop, signBottom + signH / 2);
      const w = signW * c.s, h = signH * c.s;
      if (w < 6) continue;
      ctx.save();
      if (isCurrent) { ctx.shadowColor = "#fbbf24"; ctx.shadowBlur = 26; }
      gpsRoundRect(ctx, c.x - w / 2, c.y - h / 2, w, h, Math.min(10, h * 0.2));
      ctx.fillStyle = isCurrent ? "#1c2a1a" : "#0f3d2e";
      if (!isCurrent) ctx.fillStyle = "#0b3b2c";
      ctx.fill();
      ctx.shadowBlur = 0;
      ctx.lineWidth = Math.max(1.5, 0.16 * c.s);
      ctx.strokeStyle = isCurrent ? "#fbbf24" : "#e2e8f0cc";
      ctx.stroke();
      // step badge
      const r = h * 0.3;
      ctx.beginPath(); ctx.arc(c.x - w / 2 + r + h * 0.15, c.y, r, 0, Math.PI * 2);
      ctx.fillStyle = color; ctx.fill();
      ctx.fillStyle = "#0b1020";
      ctx.font = "700 " + Math.max(6, r * 1.2) + "px system-ui, sans-serif";
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(String(i + 1), c.x - w / 2 + r + h * 0.15, c.y + 1);
      // name + group
      const tx = c.x - w / 2 + r * 2 + h * 0.35;
      const maxW = c.x + w / 2 - tx - h * 0.2;
      ctx.textAlign = "left";
      ctx.fillStyle = "#f8fafc";
      let fsName = Math.max(6, h * 0.36);
      ctx.font = "700 " + fsName + "px system-ui, sans-serif";
      let name = node.name;
      while (ctx.measureText(name).width > maxW && name.length > 2) name = name.slice(0, -2) + "…";
      ctx.fillText(name, tx, c.y - h * 0.14);
      if (h > 26) {
        ctx.fillStyle = color;
        ctx.font = "600 " + Math.max(5, h * 0.22) + "px system-ui, sans-serif";
        let grp = typeLabel(node.system_type).toUpperCase();
        while (ctx.measureText(grp).width > maxW && grp.length > 2) grp = grp.slice(0, -2) + "…";
        ctx.fillText(grp, tx, c.y + h * 0.25);
      }
      ctx.restore();
    }

    // Headlight glow on the road ahead while driving
    if (gps.driving) {
      const hg = ctx.createRadialGradient(W / 2, H * 0.8, 10, W / 2, H * 0.8, W * 0.35);
      hg.addColorStop(0, "#fef3c722");
      hg.addColorStop(1, "#fef3c700");
      ctx.fillStyle = hg;
      ctx.fillRect(0, horizon, W, H - horizon);
    }

    // Windshield tint at the edges (glass vignette)
    const vig = ctx.createRadialGradient(W / 2, H * 0.55, H * 0.35, W / 2, H * 0.55, W * 0.75);
    vig.addColorStop(0, "#00000000");
    vig.addColorStop(1, "#00000066");
    ctx.fillStyle = vig;
    ctx.fillRect(0, 0, W, H);
    void ts;
  }

  function gpsInitCanvas() {
    const ctx = gpsCtx();
    const road = $("#gps-road");
    if (ctx) {
      gps.ready = true;
      if (road) road.hidden = true;
    } else {
      // Canvas unavailable: fall back to the simple 2D storyboard of stops.
      gps.ready = false;
      if (road) road.hidden = false;
      const c = gpsCanvas();
      if (c) c.hidden = true;
      $("#gps-stage")?.classList.add("fallback");
    }
  }

  function drawGpsFallback() {
    const road = $("#gps-road");
    if (!road || gps.ready) return;
    road.innerHTML = "";
    const stops = gpsStops(gpsPath());
    const n = stops.length;
    stops.forEach((node, i) => {
      const stop = document.createElement("div");
      stop.className = "gps-stop" + (i === gps.index ? " current" : "") + (i < gps.index ? " passed" : "");
      stop.style.left = (n === 1 ? 50 : 10 + (80 * i) / (n - 1)) + "%";
      stop.style.top = "40%";
      const num = document.createElement("span");
      num.className = "gps-num";
      num.style.borderColor = groupColor(node.system_type);
      num.textContent = String(i + 1);
      const label = document.createElement("span");
      label.textContent = node.name;
      stop.append(num, label);
      road.appendChild(stop);
    });
  }

  function gpsStop() {
    if (gps.anim) {
      // Pause mid-drive: freeze where the vehicle is; Next/Prev/Play continue from here.
      gps.anim = null;
      gps.driving = false;
    }
    if (gps.timer) clearInterval(gps.timer);
    gps.timer = null;
    clearTimeout(gps.dwell);
    $("#gps-play").textContent = "▶ Play";
  }

  $("#gps-play").onclick = () => {
    if (gps.timer) { gpsStop(); return; }
    const stops = gpsStops(gpsPath());
    if (stops.length < 2) return;
    $("#gps-play").textContent = "❚❚ Pause";
    gps.timer = 1;  // marks "playing"; advancement is driven by arrival + dwell
    if (!gps.ready) {
      gps.timer = setInterval(() => {
        if (gps.index >= stops.length - 1) return gpsStop();
        gps.index += 1; drawGpsStep();
      }, 1800);
      return;
    }
    gpsStartLoop();
    if (gps.index >= stops.length - 1) { gps.index = 0; gps.pos = 0; }
    if (gps.anim) return;
    gps.dwell = setTimeout(() => {
      if (!gps.timer) return;
      if (gps.index >= stops.length - 1) return gpsStop();
      gpsGoTo(gps.index + 1);
    }, 700);
  };
  $("#gps-next").onclick = () => {
    gpsStop();
    const stops = gpsStops(gpsPath());
    if (!stops.length) return;
    if (!gps.ready) { gps.index += 1; return drawGpsStep(); }
    gps.index = Math.min(stops.length - 1, (gps.driving ? Math.floor(gps.pos + 0.001) : gps.index) + 1);
    gpsGoTo(gps.index);
    gpsStartLoop();
  };
  $("#gps-prev").onclick = () => {
    gpsStop();
    if (!gps.ready) { gps.index -= 1; return drawGpsStep(); }
    gps.index = Math.max(0, (gps.driving ? Math.ceil(gps.pos - 0.001) : gps.index) - 1);
    gpsGoTo(gps.index);
    gpsStartLoop();
  };
  $("#gps-path").onchange = () => {
    gpsStop(); gpsCancelAnim();
    gps.pathId = Number($("#gps-path").value) || null;
    gps.index = 0; gps.pos = 0;
    drawGpsStep();
    gpsStartLoop();
  };
  window.addEventListener("resize", () => { if (state.viewpoint === "gps") gpsDraw(); });
  gpsInitCanvas();

  // ------------------------------------------------------------ telemetry banner
  async function initTelemetry() {
    try {
      const s = await api("/api/telemetry/status");
      if (s.consent === "unset" && !s.env_opt_in) $("#telemetry-banner").hidden = false;
    } catch (e) { /* ignore */ }
  }
  if (!SHARED) {
  $("#telemetry-yes").onclick = async () => { await api("/api/telemetry/consent", { method: "POST", body: { granted: true } }); $("#telemetry-banner").hidden = true; toast("Thanks! Anonymous telemetry enabled."); };
  $("#telemetry-no").onclick = async () => { await api("/api/telemetry/consent", { method: "POST", body: { granted: false } }); $("#telemetry-banner").hidden = true; };

  }

  // ------------------------------------------------------------ boot
  async function bootShared() {
    applyReadOnly();
    try {
      if (SHARED.kind === "folder") {
        const folder = await api(`/api/shared/folder/${encodeURIComponent(SHARED.token)}`);
        $("#shared-folder-section").hidden = false;
        $("#shared-folder-name").textContent = folder.name;
        $("#shared-folder-desc").textContent = folder.description || `${folder.flows.length} flow(s)`;
        const ul = $("#shared-flow-list");
        const renderList = () => {
          ul.innerHTML = "";
          folder.flows.forEach((f) => {
            const li = document.createElement("li");
            li.dataset.id = f.id;
            if (state.flow && state.flow.breadcrumbs[0]?.id === f.id) li.classList.add("active");
            li.innerHTML = `<span class="name">${esc(f.name)}</span><span class="meta">${f.node_count} nodes</span>`;
            li.onclick = async () => { await loadFlow(f.id); renderList(); };
            ul.appendChild(li);
          });
          if (!folder.flows.length) ul.innerHTML = '<li class="muted small">This folder is empty.</li>';
        };
        if (folder.flows.length) await loadFlow(folder.flows[0].id); else renderAll();
        renderList();
        window.addEventListener("dataflow:loaded", renderList);
      } else {
        const flow = await api(`/api/shared/flow/${encodeURIComponent(SHARED.token)}`);
        SHARED.rootId = flow.id;
        await loadFlow(flow.id);
      }
    } catch (e) {
      $("#canvas-wrap").insertAdjacentHTML("afterbegin",
        `<div class="shared-missing"><h2>This share link is not available</h2><p class="muted">The owner may have turned sharing off, or the link is incorrect.</p></div>`);
    }
  }

  async function boot() {
    if (SHARED) return bootShared();
    applyReadOnly();
    await loadFlows();
    const hash = /flow=(\d+)/.exec(location.hash);
    const wanted = hash ? Number(hash[1]) : Number(localStorage.getItem("dataflow:lastFlow"));
    const exists = state.flows.some((f) => f.id === wanted);
    const first = exists ? wanted : (state.flows.find((f) => !f.parent_flow_id) || state.flows[0])?.id;
    if (first) await loadFlow(first); else renderAll();
    initTelemetry();
    // Deep links from the Homepage guide / quick actions.
    const imp = params.get("import");
    if (imp) openImportModal(imp === "repo" ? "repo" : imp === "text" ? "text" : "vsdx");
    if (params.get("lanes") === "1" && state.flow && !state.swimlanes) $("#btn-swimlanes").click();
    if (params.get("path") === "1" && state.flow && state.flow.paths.length) highlightPath(state.flow.paths[0]);
    if (params.get("share") === "1" && state.flow) openShareDialog("flow", state.flow.breadcrumbs[0]?.id || state.flow.id);
    if (imp || params.get("lanes") || params.get("path") || params.get("share")) history.replaceState(null, "", location.pathname + location.hash);
  }
  window.addEventListener("resize", () => applyView());
  boot();

  // Exposed for debugging / automated screenshots.
  window.DataFlow = { state, loadFlow, highlightPath, fitView };
})();
