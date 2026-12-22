/* DataFlow Homepage / Workspace Hub */
(() => {
  "use strict";
  const $ = (sel) => document.querySelector(sel);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  async function api(url, options = {}) {
    const opts = { headers: {}, credentials: "same-origin", ...options };
    if (opts.body !== undefined && typeof opts.body !== "string") {
      opts.body = JSON.stringify(opts.body);
      opts.headers["Content-Type"] = "application/json";
    }
    const res = await fetch(url, opts);
    if (res.status === 401) { window.location.href = "/login"; throw new Error("auth"); }
    const ct = res.headers.get("content-type") || "";
    const data = ct.includes("json") ? await res.json() : await res.text();
    if (!res.ok) throw new Error((data && data.error) || "Request failed (" + res.status + ")");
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

  const state = { data: null, filter: "all" }; // filter: all | unfiled | <folder id>

  const builderUrl = (flowId, extra = "") => "/builder" + extra + "#flow=" + flowId;

  function fmtDate(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (isNaN(d)) return iso;
    return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  }

  // ------------------------------------------------------------ rendering
  function folderName(id) {
    const f = state.data.folders.find((x) => x.id === id);
    return f ? f.name : "";
  }

  function renderStats() {
    const d = state.data;
    $("#hero-stats").innerHTML =
      '<div class="stat"><b>' + d.folders.length + '</b><span>Folders</span></div>' +
      '<div class="stat"><b>' + d.flows.length + '</b><span>Flows</span></div>' +
      '<div class="stat"><b>' + d.shared_with_me.length + '</b><span>Shared with me</span></div>';
  }

  function renderFolderTabs() {
    const d = state.data;
    const unfiled = d.flows.filter((f) => !f.folder_id).length;
    const tabs = [['all', 'All flows', d.flows.length], ['unfiled', 'Unfiled', unfiled]]
      .concat(d.folders.map((f) => [String(f.id), '📁 ' + f.name, f.flow_count]));
    $("#folder-tabs").innerHTML = tabs.map(([id, label, count]) =>
      '<button class="chip folder-tab' + (String(state.filter) === id ? " on" : "") + '" data-filter="' + esc(id) + '" role="tab">' +
      esc(label) + ' <span class="count">' + count + "</span></button>").join("");
    $("#folder-tabs").querySelectorAll("[data-filter]").forEach((b) => {
      b.onclick = () => { state.filter = b.dataset.filter; render(); };
    });

    const bar = $("#folder-bar");
    const folder = d.folders.find((f) => String(f.id) === String(state.filter));
    if (!folder) { bar.hidden = true; bar.innerHTML = ""; return; }
    bar.hidden = false;
    bar.innerHTML = '<div class="folder-info"><b>📁 ' + esc(folder.name) + "</b>" +
      (folder.description ? '<span class="muted small">' + esc(folder.description) + "</span>" : "") +
      (folder.is_shared ? '<span class="pill shared-pill">🔗 link on</span>' : "") + "</div>" +
      '<div class="card-actions">' +
      '<button class="btn small accent" data-folder-new>+ New flow here</button>' +
      '<button class="btn small" data-folder-share>⤴ Share</button>' +
      '<button class="btn small" data-folder-rename>Rename</button>' +
      '<button class="btn small danger" data-folder-delete>Delete</button></div>';
    bar.querySelector("[data-folder-new]").onclick = () => newFlow(folder.id);
    bar.querySelector("[data-folder-share]").onclick = () => openShareDialog("folder", folder.id);
    bar.querySelector("[data-folder-rename]").onclick = async () => {
      const name = prompt("Rename folder", folder.name);
      if (!name || !name.trim()) return;
      await api("/api/folders/" + folder.id, { method: "PATCH", body: { name: name.trim() } });
      await load(); toast("Folder renamed");
    };
    bar.querySelector("[data-folder-delete]").onclick = async () => {
      if (!confirm('Delete folder "' + folder.name + '"? Its flows are kept and become unfiled.')) return;
      await api("/api/folders/" + folder.id, { method: "DELETE" });
      state.filter = "all";
      await load(); toast("Folder deleted");
    };
  }

  function flowCard(f, opts = {}) {
    const lanes = (f.swimlanes || []).slice(0, 3);
    const folder = f.folder_id ? folderName(f.folder_id) : "";
    const href = builderUrl(f.id);
    const viewHref = builderUrl(f.id, "?mode=view");
    const editHref = builderUrl(f.id, "?mode=edit");
    // A viewer (shared as viewer) never gets an Edit mode option.
    const canEdit = !opts.role || opts.role !== "viewer";
    const modeButtons = '<a class="btn small" data-mode="view" href="' + viewHref + '" title="Open read-only">👁 View only</a>' +
      (canEdit ? '<a class="btn small accent" data-mode="edit" href="' + editHref + '" title="Open in the editable builder">✎ Edit mode</a>' : "");
    const moveOptions = ['<option value="">Unfiled</option>'].concat(state.data.folders.map((fo) =>
      '<option value="' + fo.id + '"' + (fo.id === f.folder_id ? " selected" : "") + ">" + esc(fo.name) + "</option>")).join("");
    return '<article class="flow-card" data-flow="' + f.id + '">' +
      '<a class="flow-card-link" href="' + (canEdit ? href : viewHref) + '" title="Open in Graph Builder">' +
      '<div class="flow-card-top"><span class="flow-icon">⇄</span>' +
      (f.is_shared ? '<span class="pill shared-pill" title="Read-only link enabled">🔗 shared</span>' : "") +
      (opts.role ? '<span class="pill role-pill">' + esc(opts.role) + "</span>" : "") + "</div>" +
      '<h3>' + esc(f.name) + "</h3>" +
      '<p class="muted small">' + (f.description ? esc(f.description) : "&nbsp;") + "</p>" +
      '<div class="flow-meta-row"><span>' + f.node_count + " nodes</span><span>" + f.edge_count + " connections</span><span>" + f.path_count + " paths</span></div>" +
      (lanes.length ? '<div class="lane-chips">' + lanes.map((l) => '<span class="lane-chip">▤ ' + esc(l) + "</span>").join("") + "</div>" : "") +
      (opts.sharedBy ? '<div class="muted small">Shared by ' + esc(opts.sharedBy) + "</div>" : (folder && state.filter === "all" ? '<div class="muted small">📁 ' + esc(folder) + "</div>" : "")) +
      "</a>" +
      (opts.readOnlyActions ? '<div class="flow-card-actions">' + modeButtons + "</div>" :
        '<div class="flow-card-actions">' +
        modeButtons +
        '<button class="btn small" data-share-flow="' + f.id + '">⤴ Share</button>' +
        '<label class="move-label small muted">Move <select data-move-flow="' + f.id + '">' + moveOptions + "</select></label>" +
        '<button class="icon-btn" data-del-flow="' + f.id + '" title="Delete flow">✕</button>' +
        "</div>") +
      "</article>";
  }

  function renderFlows() {
    const d = state.data;
    let flows = d.flows;
    if (state.filter === "unfiled") flows = flows.filter((f) => !f.folder_id);
    else if (state.filter !== "all") flows = flows.filter((f) => String(f.folder_id) === String(state.filter));
    const box = $("#flow-cards");
    box.innerHTML = flows.map((f) => flowCard(f)).join("") ||
      '<div class="empty-state"><p>No flows here yet.</p><button class="btn small accent" data-empty-new>+ Create a flow</button></div>';
    const emptyNew = box.querySelector("[data-empty-new]");
    if (emptyNew) emptyNew.onclick = () => newFlow(currentFolderId());
    box.querySelectorAll("[data-share-flow]").forEach((b) => { b.onclick = () => openShareDialog("flow", Number(b.dataset.shareFlow)); });
    box.querySelectorAll("[data-move-flow]").forEach((sel) => {
      sel.onchange = async () => {
        const fid = sel.value ? Number(sel.value) : null;
        try {
          await api("/api/flows/" + sel.dataset.moveFlow, { method: "PATCH", body: { folder_id: fid } });
          await load();
          toast(fid ? "Moved to " + folderName(fid) : "Moved to Unfiled");
        } catch (e) { toast(e.message, true); }
      };
    });
    box.querySelectorAll("[data-del-flow]").forEach((b) => {
      b.onclick = async () => {
        const f = d.flows.find((x) => String(x.id) === b.dataset.delFlow);
        if (!confirm('Delete flow "' + (f ? f.name : "") + '" and its sub-flows?')) return;
        try { await api("/api/flows/" + b.dataset.delFlow, { method: "DELETE" }); await load(); toast("Flow deleted"); }
        catch (e) { toast(e.message, true); }
      };
    });
  }

  function renderShared() {
    const items = state.data.shared_with_me;
    const box = $("#shared-cards");
    if (!items.length) {
      box.innerHTML = '<p class="muted small empty-note">Nothing shared with you yet. When a teammate invites <b>' +
        esc(document.body.dataset.userEmail) + "</b>, their folders and flows appear here.</p>";
      return;
    }
    box.innerHTML = items.map((it) => {
      if (it.kind === "folder") {
        return '<article class="flow-card folder-card"><div class="flow-card-top"><span class="flow-icon">📁</span><span class="pill role-pill">' + esc(it.role) + "</span></div>" +
          "<h3>" + esc(it.name) + "</h3><p class=\"muted small\">Shared by " + esc(it.shared_by || "") + " · " + it.flows.length + " flow(s)</p>" +
          '<ul class="shared-folder-flows">' + it.flows.map((f) => '<li><a href="' + builderUrl(f.id, it.role === "viewer" ? "?mode=view" : "") + '">⇄ ' + esc(f.name) + "</a>" +
            '<span class="shared-folder-modes"><a class="btn small" data-mode="view" href="' + builderUrl(f.id, "?mode=view") + '">👁 View only</a>' +
            (it.role === "viewer" ? "" : '<a class="btn small accent" data-mode="edit" href="' + builderUrl(f.id, "?mode=edit") + '">✎ Edit mode</a>') + "</span></li>").join("") + "</ul></article>";
      }
      return flowCard(it, { role: it.role, sharedBy: it.shared_by, readOnlyActions: true });
    }).join("");
  }

  function render() {
    renderStats();
    renderFolderTabs();
    renderFlows();
    renderShared();
  }

  async function load() {
    state.data = await api("/api/workspace");
    if (state.filter !== "all" && state.filter !== "unfiled" && !state.data.folders.some((f) => String(f.id) === String(state.filter))) state.filter = "all";
    render();
    wireSampleLinks();
  }

  function currentFolderId() {
    return /^\d+$/.test(String(state.filter)) ? Number(state.filter) : null;
  }

  function sampleFlowId() {
    const flows = state.data ? state.data.flows : [];
    const demo = flows.find((f) => f.name === "Investments DataFlow") || flows[0];
    return demo ? demo.id : null;
  }

  function wireSampleLinks() {
    const id = sampleFlowId();
    document.querySelectorAll("[data-sample]").forEach((a) => { a.href = id ? builderUrl(id) : "/builder"; });
    document.querySelectorAll("[data-sample-lanes]").forEach((a) => { a.href = id ? builderUrl(id, "?lanes=1") : "/builder?lanes=1"; });
    document.querySelectorAll("[data-sample-path]").forEach((a) => { a.href = id ? builderUrl(id, "?path=1") : "/builder?path=1"; });
    document.querySelectorAll("[data-sample-share]").forEach((a) => { a.href = id ? builderUrl(id, "?share=1") : "/builder?share=1"; });
  }

  // ------------------------------------------------------------ actions
  async function newFolder() {
    const name = prompt("New folder name", "");
    if (!name || !name.trim()) return;
    const f = await api("/api/folders", { method: "POST", body: { name: name.trim() } });
    state.filter = String(f.id);
    await load(); toast('Folder "' + f.name + '" created');
  }

  async function newFlow(folderId) {
    const name = prompt("New flow name", "");
    if (!name || !name.trim()) return;
    const body = { name: name.trim() };
    if (folderId) body.folder_id = folderId;
    const f = await api("/api/flows", { method: "POST", body });
    window.location.href = builderUrl(f.id);
  }

  $("#btn-new-folder").onclick = newFolder;
  $("#hero-new-folder").onclick = newFolder;
  $("#btn-new-flow").onclick = () => newFlow(currentFolderId());
  $("#hero-new-flow").onclick = () => newFlow(null);
  $("#guide-share-folder").onclick = () => {
    const folders = state.data.folders;
    const folder = folders.find((f) => String(f.id) === String(state.filter)) || folders[0];
    if (!folder) return toast("Create a folder first", true);
    openShareDialog("folder", folder.id);
  };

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
    try { st = await api("/api/shares/" + type + "/" + id); }
    catch (e) { body.innerHTML = '<p class="flash">' + esc(e.message) + "</p>"; return; }
    $("#share-title").textContent = "Share " + type + " “" + st.name + "”";
    const url = st.share_url ? location.origin + st.share_url : "";
    body.innerHTML =
      '<h4 class="share-h">Shareable read-only link</h4>' +
      '<p class="muted small">Anyone with the link can open this ' + type + " in a browser without signing in" +
      (type === "flow" ? ". They can highlight paths, toggle swimlanes, and zoom or pan, but cannot edit." : " and browse its flows as interactive read-only graphs.") + "</p>" +
      '<label class="checkbox small"><input type="checkbox" id="share-link-toggle"' + (st.is_shared ? " checked" : "") + "> Enable read-only link</label>" +
      '<div class="share-link-row"' + (st.is_shared ? "" : " hidden") + ">" +
      '<input id="share-link" type="text" readonly value="' + esc(url) + '">' +
      '<button class="btn" id="share-copy">Copy</button>' +
      '<a class="btn" id="share-open" href="' + esc(st.share_url || "#") + '" target="_blank" rel="noopener">Open</a>' +
      '<button class="btn ghost" id="share-regen" title="Generate a new link and invalidate the old one">↻ New link</button></div>' +
      '<h4 class="share-h">Invite by email</h4>' +
      '<p class="muted small">Invited teammates see this ' + type + " under <b>Shared with me</b> on their Homepage when they sign in with this email.</p>" +
      '<div class="share-invite-row"><input id="share-email" type="email" placeholder="teammate@example.com">' +
      '<select id="share-role"><option value="viewer">Viewer</option><option value="editor">Editor</option></select>' +
      '<button class="btn accent" id="share-invite">Invite</button></div>' +
      '<ul class="list share-invites" id="share-invites">' + (st.invites.map((i) =>
        '<li><span class="name">' + esc(i.email) + '</span><span class="meta">' + esc(i.role) + '</span><button class="icon-btn" data-remove="' + i.id + '" title="Remove">✕</button></li>').join("") ||
        '<li class="muted small">No invites yet.</li>') + "</ul>" +
      '<div class="flash" id="share-note"' + (note ? "" : " hidden") + ">" + esc(note) + "</div>";
    $("#share-link-toggle").onchange = async (ev) => {
      await api("/api/shares/" + type + "/" + id + "/link", { method: "POST", body: { enabled: ev.target.checked } });
      await renderShareDialog(ev.target.checked ? "Read-only link enabled." : "Read-only link disabled.");
      load();
    };
    const copy = $("#share-copy");
    if (copy) copy.onclick = async () => {
      try { await navigator.clipboard.writeText(url); toast("Link copied"); }
      catch (e) { $("#share-link").select(); document.execCommand("copy"); toast("Link copied"); }
    };
    const regen = $("#share-regen");
    if (regen) regen.onclick = async () => {
      await api("/api/shares/" + type + "/" + id + "/link", { method: "POST", body: { enabled: true, regenerate: true } });
      renderShareDialog("New link generated. The previous link no longer works.");
    };
    $("#share-invite").onclick = async () => {
      const email = $("#share-email").value.trim();
      try {
        await api("/api/shares/" + type + "/" + id + "/invites", { method: "POST", body: { email, role: $("#share-role").value } });
        renderShareDialog("Invited " + email + ".");
      } catch (e) { renderShareDialog(e.message); }
    };
    $("#share-email").addEventListener("keydown", (ev) => { if (ev.key === "Enter") $("#share-invite").click(); });
    body.querySelectorAll("[data-remove]").forEach((b) => {
      b.onclick = async () => { await api("/api/shares/invites/" + b.dataset.remove, { method: "DELETE" }); renderShareDialog("Invite removed."); };
    });
  }
  $("#share-close").onclick = () => { $("#share-backdrop").hidden = true; };
  $("#share-backdrop").addEventListener("click", (ev) => { if (ev.target.id === "share-backdrop") $("#share-backdrop").hidden = true; });

  // ------------------------------------------------------------ what's new
  async function loadWhatsNew() {
    const ol = $("#whats-new");
    try {
      const data = await api("/api/whats-new");
      $("#whats-new-source").textContent = data.source === "git" ? "from git history" : "from changelog";
      ol.innerHTML = data.items.map((it, i) =>
        '<li class="' + (i === 0 ? "latest" : "") + '"><div class="wn-title">' + esc(it.title) + (i === 0 ? ' <span class="pill">latest</span>' : "") + "</div>" +
        '<div class="wn-meta muted small">' + esc(fmtDate(it.date)) + (it.hash ? " · <code>" + esc(it.hash) + "</code>" : "") + "</div>" +
        (it.body ? '<div class="wn-body muted small">' + esc(it.body).replace(/\n/g, "<br>") + "</div>" : "") + "</li>").join("") ||
        '<li class="muted small">No updates yet.</li>';
    } catch (e) {
      ol.innerHTML = '<li class="muted small">Could not load updates.</li>';
    }
  }

  load().catch((e) => toast(e.message, true));
  loadWhatsNew();
  window.DataFlowHome = { state, load, openShareDialog };
})();
