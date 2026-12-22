"""JSON API for flows, nodes, edges, paths, sub-flows, export and telemetry."""
import html
import json
import os
import re
from collections import deque

from flask import Blueprint, Response, abort, current_app, jsonify, request
from flask_login import current_user, login_required

from . import importers, telemetry
from .extensions import db
from . import access
from .models import GROUP_MAX_LEN, SYSTEM_TYPES, Edge, Flow, Folder, Node, Path, TelemetryEvent

api_bp = Blueprint("api", __name__, url_prefix="/api")


# ------------------------------------------------------------------ helpers
def _body():
    return request.get_json(silent=True) or {}


def _error(message, status=400):
    return jsonify({"error": message}), status


WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class ViewModeError(Exception):
    """A write was attempted while the builder is open in View only mode."""


@api_bp.errorhandler(ViewModeError)
def _view_mode_error(_exc):
    return _error("This flow is open in view-only mode; switch to Edit mode to make changes", 403)


def _check(flow, write=None):
    role = access.flow_role(flow)
    if not access.can_read(role):
        abort(404)
    if write is None:
        write = request.method in WRITE_METHODS and not (request.endpoint or "").endswith("export_html")
    if write and not access.can_write(role):
        abort(403, description="You have view-only access to this flow")
    if write and view_mode_requested():
        raise ViewModeError()
    return role


def view_mode_requested():
    """True when the builder was opened in View only mode (?mode=view sends X-DataFlow-Mode: view)."""
    return (request.headers.get("X-DataFlow-Mode") or "").strip().lower() == "view"


def _get_flow(flow_id, write=None):
    flow = db.session.get(Flow, flow_id)
    if flow is None:
        abort(404)
    _check(flow, write)
    return flow


def _get_node(node_id):
    node = db.session.get(Node, node_id)
    if node is None:
        abort(404)
    _check(node.flow)
    return node


def _get_edge(edge_id):
    edge = db.session.get(Edge, edge_id)
    if edge is None:
        abort(404)
    _check(edge.flow)
    return edge


def _get_path(path_id):
    path = db.session.get(Path, path_id)
    if path is None:
        abort(404)
    _check(path.flow)
    return path


def _node_dict(node):
    sub = Flow.query.filter_by(parent_node_id=node.id, parent_flow_id=node.flow_id).first()
    return node.to_dict(sub.id if sub else None)


def normalize_group(value, default="source"):
    """Validate a node group (system_type). Standard groups are matched case-insensitively;
    any other non-empty name up to GROUP_MAX_LEN characters is accepted as a custom group.
    Returns (group, error_message)."""
    if value is None:
        return default, None
    name = " ".join(str(value).split())
    if not name:
        return default, None
    for std in SYSTEM_TYPES:
        if name.lower() == std:
            return std, None
    if len(name) > GROUP_MAX_LEN:
        return None, f"Group name must be {GROUP_MAX_LEN} characters or fewer"
    return name, None


def _float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _find_edge_between(flow_id, a, b):
    return Edge.query.filter(
        Edge.flow_id == flow_id,
        db.or_(
            db.and_(Edge.source_id == a, Edge.target_id == b),
            db.and_(Edge.source_id == b, Edge.target_id == a),
        ),
    ).first()


def _shortest_path_edges(flow_id, a, b):
    """BFS over undirected edges; returns list of edge ids from a to b or None."""
    adj = {}
    for e in Edge.query.filter_by(flow_id=flow_id):
        adj.setdefault(e.source_id, []).append((e.target_id, e.id))
        adj.setdefault(e.target_id, []).append((e.source_id, e.id))
    prev = {a: None}
    queue = deque([a])
    while queue:
        cur = queue.popleft()
        if cur == b:
            break
        for nxt, eid in adj.get(cur, []):
            if nxt not in prev:
                prev[nxt] = (cur, eid)
                queue.append(nxt)
    if b not in prev:
        return None
    edges, cur = [], b
    while prev[cur] is not None:
        cur, eid = prev[cur]
        edges.append(eid)
    return list(reversed(edges))


def _resolve_path(flow, node_ids, edge_ids):
    """Validate/complete a path definition. Returns (node_ids, edge_ids) or raises ValueError."""
    flow_nodes = {n.id for n in flow.nodes}
    flow_edges = {e.id: e for e in flow.edges}

    node_ids = [int(n) for n in (node_ids or [])]
    edge_ids = [int(e) for e in (edge_ids or [])]

    if edge_ids and not node_ids:
        # Build node order by walking the selected edges.
        ordered_nodes = []
        prev_target = None
        for eid in edge_ids:
            e = flow_edges.get(eid)
            if e is None:
                raise ValueError(f"Edge {eid} is not in this flow")
            if not ordered_nodes:
                if len(edge_ids) > 1:
                    nxt = flow_edges.get(edge_ids[1])
                    # The route runs backwards along the first edge only if the next edge
                    # touches its source but not its target.
                    starts_at_target = bool(nxt) and e.source_id in (nxt.source_id, nxt.target_id) \
                        and e.target_id not in (nxt.source_id, nxt.target_id)
                    ordered_nodes = [e.source_id, e.target_id] if not starts_at_target else [e.target_id, e.source_id]
                else:
                    ordered_nodes = [e.source_id, e.target_id]
            else:
                last = ordered_nodes[-1]
                if e.source_id == last:
                    ordered_nodes.append(e.target_id)
                elif e.target_id == last:
                    ordered_nodes.append(e.source_id)
                else:
                    raise ValueError("Selected edges do not form a continuous route")
            prev_target = e
        node_ids = ordered_nodes

    if len(node_ids) < 2:
        raise ValueError("A path needs at least two nodes")
    missing = [n for n in node_ids if n not in flow_nodes]
    if missing:
        raise ValueError(f"Nodes not in this flow: {missing}")

    if not edge_ids:
        for a, b in zip(node_ids, node_ids[1:]):
            direct = _find_edge_between(flow.id, a, b)
            if direct is not None:
                edge_ids.append(direct.id)
                continue
            route = _shortest_path_edges(flow.id, a, b)
            if route is None:
                raise ValueError(f"No connection between nodes {a} and {b}")
            edge_ids.extend(route)
    else:
        bad = [e for e in edge_ids if e not in flow_edges]
        if bad:
            raise ValueError(f"Edges not in this flow: {bad}")
    return node_ids, edge_ids


def _prune_paths(flow_id, removed_nodes=(), removed_edges=()):
    removed_nodes, removed_edges = set(removed_nodes), set(removed_edges)
    for p in Path.query.filter_by(flow_id=flow_id):
        if removed_nodes & set(p.node_ids or []) or removed_edges & set(p.edge_ids or []):
            db.session.delete(p)


# -------------------------------------------------------------------- flows
@api_bp.get("/flows")
@login_required
def list_flows():
    flows = Flow.query.filter_by(owner_id=current_user.id).order_by(Flow.id).all()
    result = []
    for f in flows:
        d = f.to_dict()
        d["node_count"] = len(f.nodes)
        d["edge_count"] = len(f.edges)
        result.append(d)
    return jsonify(result)


@api_bp.post("/flows")
@login_required
def create_flow():
    data = _body()
    name = (data.get("name") or "").strip()
    if not name:
        return _error("Flow name is required")
    parent_flow_id = data.get("parent_flow_id")
    parent_node_id = data.get("parent_node_id")
    if parent_node_id and not parent_flow_id:
        parent_flow_id = _get_node(int(parent_node_id)).flow_id
    if parent_flow_id:
        if view_mode_requested():
            raise ViewModeError()
        parent = _get_flow(int(parent_flow_id))
        parent_flow_id = parent.id
        if parent_node_id:
            node = _get_node(int(parent_node_id))
            if node.flow_id != parent.id:
                return _error("parent_node_id must belong to the parent flow")
            parent_node_id = node.id
    folder_id = data.get("folder_id") or None
    if folder_id:
        folder = db.session.get(Folder, int(folder_id))
        if folder is None or folder.owner_id != current_user.id:
            return _error("Folder not found", 404)
    flow = Flow(name=name, description=data.get("description") or "", owner_id=current_user.id,
                folder_id=int(folder_id) if folder_id else None,
                parent_flow_id=parent_flow_id, parent_node_id=parent_node_id)
    db.session.add(flow)
    db.session.commit()
    return jsonify(flow.to_dict(full=True)), 201


@api_bp.get("/flows/<int:flow_id>")
@login_required
def get_flow(flow_id):
    flow = _get_flow(flow_id)
    data = flow.to_dict(full=True)
    data["access"] = access.flow_role(flow)
    owner = request.args.get("owner")
    if owner:
        # Filter by assigned team member: keep owned nodes/edges and nodes touched by owned edges.
        owned_edges = [e for e in flow.edges if (e.owner or "") == owner]
        keep = {n.id for n in flow.nodes if (n.owner or "") == owner}
        for e in owned_edges:
            keep.update([e.source_id, e.target_id])
        data["nodes"] = [n for n in data["nodes"] if n["id"] in keep]
        data["edges"] = [e for e in data["edges"]
                         if e["source_id"] in keep and e["target_id"] in keep]
        data["filtered_by_owner"] = owner
    return jsonify(data)


@api_bp.route("/flows/<int:flow_id>", methods=["PUT", "PATCH"])
@login_required
def update_flow(flow_id):
    flow = _get_flow(flow_id)
    data = _body()
    if "name" in data:
        name = (data.get("name") or "").strip()
        if not name:
            return _error("Flow name cannot be empty")
        flow.name = name
    if "description" in data:
        flow.description = data.get("description") or ""
    if "folder_id" in data:
        if flow.owner_id != current_user.id:
            return _error("Only the flow owner can move it between folders", 403)
        fid = data.get("folder_id")
        if fid in (None, "", 0):
            flow.folder_id = None
        else:
            folder = db.session.get(Folder, int(fid))
            if folder is None or folder.owner_id != current_user.id:
                return _error("Folder not found", 404)
            flow.folder_id = folder.id
    db.session.commit()
    return jsonify(flow.to_dict(full=True))


def _delete_flow_tree(flow):
    for child in list(flow.children):
        _delete_flow_tree(child)
    # Detach sub-flows that point at this flow's nodes from other places is unnecessary:
    db.session.delete(flow)


@api_bp.delete("/flows/<int:flow_id>")
@login_required
def delete_flow(flow_id):
    flow = _get_flow(flow_id)
    if flow.owner_id != current_user.id:
        return _error("Only the flow owner can delete it", 403)
    _delete_flow_tree(flow)
    db.session.commit()
    return jsonify({"ok": True})


@api_bp.get("/flows/<int:flow_id>/subflows")
@login_required
def list_subflows(flow_id):
    flow = _get_flow(flow_id)
    return jsonify([c.to_dict() for c in flow.children])


# -------------------------------------------------------------------- nodes
@api_bp.post("/flows/<int:flow_id>/nodes")
@login_required
def create_node(flow_id):
    flow = _get_flow(flow_id)
    data = _body()
    name = (data.get("name") or "").strip()
    if not name:
        return _error("Node name is required")
    # "group" is accepted as an alias for system_type. Custom group names are allowed.
    system_type, err = normalize_group(data.get("system_type", data.get("group")))
    if err:
        return _error(err)
    count = len(flow.nodes)
    node = Node(
        flow_id=flow.id, name=name, system_type=system_type,
        description=data.get("description") or "",
        narration=data.get("narration") or "",
        owner=(data.get("owner") or "").strip(),
        swimlane=(data.get("swimlane") or "").strip(),
        x=_float(data.get("x"), 80 + (count % 5) * 220),
        y=_float(data.get("y"), 80 + (count // 5) * 160),
    )
    db.session.add(node)
    db.session.commit()
    return jsonify(_node_dict(node)), 201


@api_bp.get("/nodes/<int:node_id>")
@login_required
def get_node(node_id):
    return jsonify(_node_dict(_get_node(node_id)))


@api_bp.route("/nodes/<int:node_id>", methods=["PUT", "PATCH"])
@login_required
def update_node(node_id):
    node = _get_node(node_id)
    data = _body()
    if "name" in data:
        name = (data.get("name") or "").strip()
        if not name:
            return _error("Node name cannot be empty")
        node.name = name
    if "system_type" in data or "group" in data:
        system_type, err = normalize_group(data.get("system_type", data.get("group")))
        if err:
            return _error(err)
        node.system_type = system_type
    for field in ("description", "narration"):
        if field in data:
            setattr(node, field, data.get(field) or "")
    if "owner" in data:
        node.owner = (data.get("owner") or "").strip()
    if "swimlane" in data:
        node.swimlane = (data.get("swimlane") or "").strip()
    if "x" in data:
        node.x = _float(data["x"], node.x)
    if "y" in data:
        node.y = _float(data["y"], node.y)
    db.session.commit()
    return jsonify(_node_dict(node))


@api_bp.delete("/nodes/<int:node_id>")
@login_required
def delete_node(node_id):
    node = _get_node(node_id)
    flow_id = node.flow_id
    incident = Edge.query.filter(Edge.flow_id == flow_id,
                                 db.or_(Edge.source_id == node.id, Edge.target_id == node.id)).all()
    edge_ids = [e.id for e in incident]
    for e in incident:
        db.session.delete(e)
    for sub in Flow.query.filter_by(parent_flow_id=flow_id, parent_node_id=node.id).all():
        sub.parent_node_id = None  # keep the sub-flow, just detach it from the deleted node
    _prune_paths(flow_id, removed_nodes=[node.id], removed_edges=edge_ids)
    db.session.delete(node)
    db.session.commit()
    return jsonify({"ok": True})


@api_bp.route("/flows/<int:flow_id>/positions", methods=["PUT", "PATCH", "POST"])
@login_required
def save_positions(flow_id):
    """Bulk-save node positions: {"positions": [{"id": 1, "x": 10, "y": 20}, ...]}"""
    flow = _get_flow(flow_id)
    nodes = {n.id: n for n in flow.nodes}
    for item in _body().get("positions", []):
        node = nodes.get(item.get("id"))
        if node is not None:
            node.x = _float(item.get("x"), node.x)
            node.y = _float(item.get("y"), node.y)
    db.session.commit()
    return jsonify({"ok": True})


@api_bp.post("/nodes/<int:node_id>/subflow")
@login_required
def create_or_open_subflow(node_id):
    """Drill down: return the node's sub-flow, creating it if it doesn't exist."""
    node = _get_node(node_id)
    sub = Flow.query.filter_by(parent_flow_id=node.flow_id, parent_node_id=node.id).first()
    created = False
    if sub is None:
        name = (_body().get("name") or f"{node.name} (sub-flow)").strip()
        sub = Flow(name=name, owner_id=node.flow.owner_id, parent_flow_id=node.flow_id,
                   parent_node_id=node.id,
                   description=f"Sub-flow of {node.name}")
        db.session.add(sub)
        db.session.commit()
        created = True
    return jsonify(sub.to_dict(full=True)), 201 if created else 200


@api_bp.get("/nodes/<int:node_id>/subflow")
@login_required
def get_subflow(node_id):
    node = _get_node(node_id)
    sub = Flow.query.filter_by(parent_flow_id=node.flow_id, parent_node_id=node.id).first()
    if sub is None:
        return _error("This node has no sub-flow", 404)
    return jsonify(sub.to_dict(full=True))


# -------------------------------------------------------------------- edges
@api_bp.post("/flows/<int:flow_id>/edges")
@login_required
def create_edge(flow_id):
    flow = _get_flow(flow_id)
    data = _body()
    try:
        source_id, target_id = int(data.get("source_id")), int(data.get("target_id"))
    except (TypeError, ValueError):
        return _error("source_id and target_id are required")
    if source_id == target_id:
        return _error("An edge cannot connect a node to itself")
    ids = {n.id for n in flow.nodes}
    if source_id not in ids or target_id not in ids:
        return _error("Both nodes must belong to this flow")
    edge = Edge(flow_id=flow.id, source_id=source_id, target_id=target_id,
                name=(data.get("name") or "").strip(), owner=(data.get("owner") or "").strip())
    db.session.add(edge)
    db.session.commit()
    return jsonify(edge.to_dict()), 201


@api_bp.route("/edges/<int:edge_id>", methods=["PUT", "PATCH"])
@login_required
def update_edge(edge_id):
    edge = _get_edge(edge_id)
    data = _body()
    if "name" in data:
        edge.name = (data.get("name") or "").strip()
    if "owner" in data:
        edge.owner = (data.get("owner") or "").strip()
    ids = {n.id for n in edge.flow.nodes}
    for field in ("source_id", "target_id"):
        if field in data:
            try:
                value = int(data[field])
            except (TypeError, ValueError):
                return _error(f"{field} must be a node id")
            if value not in ids:
                return _error("Both nodes must belong to this flow")
            setattr(edge, field, value)
    if edge.source_id == edge.target_id:
        return _error("An edge cannot connect a node to itself")
    db.session.commit()
    return jsonify(edge.to_dict())


@api_bp.delete("/edges/<int:edge_id>")
@login_required
def delete_edge(edge_id):
    edge = _get_edge(edge_id)
    _prune_paths(edge.flow_id, removed_edges=[edge.id])
    db.session.delete(edge)
    db.session.commit()
    return jsonify({"ok": True})


# -------------------------------------------------------------------- paths
@api_bp.get("/flows/<int:flow_id>/paths")
@login_required
def list_paths(flow_id):
    flow = _get_flow(flow_id)
    return jsonify([p.to_dict() for p in sorted(flow.paths, key=lambda p: p.id)])


@api_bp.post("/flows/<int:flow_id>/paths")
@login_required
def create_path(flow_id):
    flow = _get_flow(flow_id)
    data = _body()
    name = (data.get("name") or "").strip()
    if not name:
        return _error("Path name is required")
    try:
        node_ids, edge_ids = _resolve_path(flow, data.get("node_ids"), data.get("edge_ids"))
    except (ValueError, TypeError) as exc:
        return _error(str(exc))
    path = Path(flow_id=flow.id, name=name, description=data.get("description") or "",
                node_ids=node_ids, edge_ids=edge_ids)
    db.session.add(path)
    db.session.commit()
    return jsonify(path.to_dict()), 201


@api_bp.get("/paths/<int:path_id>")
@login_required
def get_path(path_id):
    return jsonify(_get_path(path_id).to_dict())


@api_bp.route("/paths/<int:path_id>", methods=["PUT", "PATCH"])
@login_required
def update_path(path_id):
    path = _get_path(path_id)
    data = _body()
    if "name" in data:
        name = (data.get("name") or "").strip()
        if not name:
            return _error("Path name cannot be empty")
        path.name = name
    if "description" in data:
        path.description = data.get("description") or ""
    if "node_ids" in data or "edge_ids" in data:
        try:
            path.node_ids, path.edge_ids = _resolve_path(
                path.flow, data.get("node_ids"), data.get("edge_ids"))
        except (ValueError, TypeError) as exc:
            return _error(str(exc))
    db.session.commit()
    return jsonify(path.to_dict())


@api_bp.delete("/paths/<int:path_id>")
@login_required
def delete_path(path_id):
    path = _get_path(path_id)
    db.session.delete(path)
    db.session.commit()
    return jsonify({"ok": True})


@api_bp.get("/flows/<int:flow_id>/route")
@login_required
def auto_route(flow_id):
    """Suggest an end-to-end route: ?from=<node_id>&to=<node_id> (shortest path)."""
    flow = _get_flow(flow_id)
    try:
        a, b = int(request.args["from"]), int(request.args["to"])
    except (KeyError, ValueError):
        return _error("from and to node ids are required")
    edges = _shortest_path_edges(flow.id, a, b)
    if edges is None:
        return _error("No route between these nodes", 404)
    by_id = {e.id: e for e in flow.edges}
    nodes, cur = [a], a
    for eid in edges:
        e = by_id[eid]
        cur = e.target_id if e.source_id == cur else e.source_id
        nodes.append(cur)
    return jsonify({"node_ids": nodes, "edge_ids": edges})


# ------------------------------------------------------- export (standalone HTML)
def _export_tree(flow):
    """The flow plus all of its descendant sub-flows, keyed by id, as read-only payloads."""
    flows, stack, seen = {}, [flow], set()
    while stack:
        cur = stack.pop()
        if cur.id in seen:
            continue
        seen.add(cur.id)
        d = cur.to_dict(full=True)
        d["access"] = "public"
        d["read_only"] = True
        d.pop("share_token", None)
        flows[str(cur.id)] = d
        stack.extend(cur.children)
    return flows


def _safe_script(text):
    # Never allow embedded content to close the surrounding <script> element.
    return text.replace("</", "<\\/")


def build_export_html(flow):
    """Self-contained interactive, read-only HTML document for a flow (works offline)."""
    static = os.path.join(current_app.root_path, "static")
    templates = os.path.join(current_app.root_path, "templates")
    with open(os.path.join(templates, "shared.html"), encoding="utf-8") as fh:
        page = fh.read()
    css = ""
    for name in ("style.css", "home.css"):
        with open(os.path.join(static, "css", name), encoding="utf-8") as fh:
            css += fh.read() + "\n"
    with open(os.path.join(static, "js", "app.js"), encoding="utf-8") as fh:
        js = fh.read()

    # Drop template syntax and turn linked assets into inline ones.
    page = re.sub(r'\s*<link rel="stylesheet"[^>]*>', "", page)
    page = page.replace("<script src=\"{{ url_for('static', filename='js/app.js') }}\"></script>", "")
    page = page.replace("{{ version }}", "")
    page = re.sub(r"{{[^}]*}}", "", page)
    page = page.replace("<title>Shared · DataFlow</title>", f"<title>{html.escape(flow.name)} · DataFlow export</title>")
    page = page.replace(' data-shared-kind="{{ kind }}" data-shared-token="{{ token }}"', "")
    page = re.sub(r'data-shared-kind="[^"]*"\s*', '', page)
    page = re.sub(r'data-shared-token="[^"]*"\s*', '', page)
    page = page.replace('<span class="pill readonly-pill">Read-only shared view</span>',
                        '<span class="pill readonly-pill">Read-only export</span>')
    page = re.sub(r'\s*<a class="btn ghost" href="/login">Sign in to DataFlow</a>', "", page)
    page = page.replace("</head>", "<style>\n" + css.replace("</", "<\\/") + "</style>\n</head>", 1)

    payload = json.dumps({"root_id": flow.id, "flows": _export_tree(flow)}, ensure_ascii=False)
    payload = payload.replace("</", "<\\/").replace("<!--", "<\\!--")
    scripts = ("<script>window.DATAFLOW_EXPORT = " + payload + ";</script>\n"
               "<script>\n" + _safe_script(js) + "\n</script>\n")
    page = page.replace("</body>", scripts + "</body>", 1)
    return page


def _export_filename(flow):
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", flow.name).strip("-") or f"flow-{flow.id}"
    return f"{base[:80]}-dataflow.html"


@api_bp.get("/flows/<int:flow_id>/export/html")
@login_required
def export_html(flow_id):
    """Export a flow as a standalone interactive HTML file.

    The document embeds the flow JSON (nodes, edges, saved paths and all sub-flows),
    the read-only viewer (static/js/app.js + CSS) and makes no external network
    requests, so it works offline and can be attached to / embedded in Jira boards
    or shared as a standalone file. Anyone who can read the flow (owner, editor,
    viewer, including in View only mode) can export it.
    Add ?download=1 to download it as an attachment.
    """
    import re as _re  # noqa: F401 - re is imported at module level
    flow = _get_flow(flow_id, write=False)
    page = build_export_html(flow)
    headers = {}
    if request.args.get("download"):
        headers["Content-Disposition"] = f'attachment; filename="{_export_filename(flow)}"'
    return Response(page, mimetype="text/html", headers=headers)


# ---------------------------------------------------------------- telemetry
@api_bp.get("/telemetry/status")
@login_required
def telemetry_status():
    return jsonify(telemetry.status())


@api_bp.post("/telemetry/consent")
@login_required
def telemetry_consent():
    granted = bool(_body().get("granted"))
    telemetry.set_consent(granted)
    sent = telemetry.first_run_ping() if granted else None
    return jsonify({**telemetry.status(), "ping_sent": bool(sent)})


@api_bp.route("/telemetry", methods=["GET", "POST"])
def telemetry_endpoint():
    """Reference collector for anonymous usage events.

    Accepts only {event, app_version, install_id}; any other field is dropped.
    A hosted DataFlow project could run an equivalent endpoint elsewhere and
    point DATAFLOW_TELEMETRY_ENDPOINT at it.
    """
    if request.method == "GET":
        events = TelemetryEvent.query.order_by(TelemetryEvent.id).all()
        return jsonify({"count": len(events), "events": [e.to_dict() for e in events]})
    data = _body()
    event = str(data.get("event") or "").strip()[:64]
    if not event:
        return _error("event is required")
    row = TelemetryEvent(event=event,
                         app_version=str(data.get("app_version") or "")[:32],
                         install_id=str(data.get("install_id") or "")[:64])
    db.session.add(row)
    db.session.commit()
    return jsonify({"ok": True}), 201


@api_bp.post("/telemetry/ping")
@login_required
def telemetry_ping():
    payload = telemetry.send_event(_body().get("event") or "manual_ping")
    return jsonify({"sent": bool(payload), "payload": payload})


# ------------------------------------------------ import / AI flow builder
def _persist_spec(spec, name, description="", folder_id=None):
    """Create a Flow (with nodes, edges and paths) from a normalized import spec."""
    if folder_id:
        folder = db.session.get(Folder, int(folder_id))
        folder_id = folder.id if folder is not None and folder.owner_id == current_user.id else None
    flow = Flow(name=name, description=description, owner_id=current_user.id, folder_id=folder_id)
    db.session.add(flow)
    db.session.flush()
    by_name = {}
    for n in spec["nodes"]:
        node = Node(flow_id=flow.id, name=n["name"], system_type=n["system_type"],
                    swimlane=n.get("swimlane") or "", owner=n.get("owner") or "",
                    narration=n.get("narration") or "", description=n.get("description") or "",
                    x=n["x"], y=n["y"])
        db.session.add(node)
        db.session.flush()
        by_name[node.name] = node
    edge_lookup = {}
    for e in spec["edges"]:
        edge = Edge(flow_id=flow.id, source_id=by_name[e["source"]].id,
                    target_id=by_name[e["target"]].id, name=e.get("label") or "")
        db.session.add(edge)
        db.session.flush()
        edge_lookup[(edge.source_id, edge.target_id)] = edge
    for p in spec.get("paths", []):
        ids = [by_name[n].id for n in p["nodes"] if n in by_name]
        if len(ids) < 2:
            continue
        try:
            node_ids, edge_ids = _resolve_path(flow, ids, None)
        except (ValueError, TypeError):
            continue
        db.session.add(Path(flow_id=flow.id, name=p.get("name") or "Main path",
                            node_ids=node_ids, edge_ids=edge_ids))
    db.session.commit()
    return flow


@api_bp.post("/flows/import/vsdx")
@login_required
def import_vsdx():
    """Create a flow from an uploaded Visio (.vsdx) file (multipart field "file")."""
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return _error("Please attach a .vsdx file in the 'file' field")
    if not upload.filename.lower().endswith(".vsdx"):
        return _error("Only .vsdx (Visio) files are supported")
    data = upload.read()
    if len(data) > 20 * 1024 * 1024:
        return _error("File is too large (max 20 MB)", 413)
    try:
        spec = importers.parse_vsdx(data)
    except importers.ImportError_ as exc:
        return _error(str(exc))
    name = (request.form.get("name") or "").strip() or os.path.splitext(os.path.basename(upload.filename))[0]
    flow = _persist_spec(spec, name[:200], "Imported from Visio file " + os.path.basename(upload.filename))
    result = flow.to_dict(full=True)
    result["generator"] = "vsdx"
    return jsonify(result), 201


@api_bp.post("/flows/generate")
@login_required
def generate_flow():
    """Create a flow from text. Uses the configured LLM when available, else the local parser."""
    data = _body()
    prompt = (data.get("prompt") or "").strip()
    if not prompt:
        return _error("prompt is required")
    use_llm = data.get("use_llm", True)
    if isinstance(use_llm, str):
        use_llm = use_llm.strip().lower() in ("1", "true", "yes", "on")
    try:
        spec, generator = importers.generate_from_text(prompt, use_llm=bool(use_llm))
    except importers.ImportError_ as exc:
        return _error(str(exc))
    name = (data.get("name") or "").strip() or "Generated flow"
    flow = _persist_spec(spec, name[:200], "Generated from text")
    result = flow.to_dict(full=True)
    result["generator"] = generator
    return jsonify(result), 201


@api_bp.get("/flows/generate/status")
@login_required
def generate_status():
    cfg = importers.llm_config()
    return jsonify({"llm_configured": importers.llm_configured(),
                    "llm_model": cfg["model"] if importers.llm_configured() else None})


@api_bp.post("/flows/import/repo")
@login_required
def import_repo():
    """Build a flow from a public GitHub repository: {"repo_url", "name", "use_llm", "folder_id"}."""
    data = _body()
    repo_url = (data.get("repo_url") or "").strip()
    if not repo_url:
        return _error("repo_url is required")
    use_llm = data.get("use_llm", False)
    if isinstance(use_llm, str):
        use_llm = use_llm.strip().lower() in ("1", "true", "yes", "on")
    try:
        spec, generator, info = importers.analyze_github_repo(repo_url, use_llm=bool(use_llm))
    except importers.ImportError_ as exc:
        return _error(str(exc))
    name = (data.get("name") or "").strip() or ("%s DataFlow" % info["full_name"])
    flow = _persist_spec(spec, name[:200], spec.get("description") or ("Auto-generated from " + info["html_url"]),
                         folder_id=data.get("folder_id"))
    result = flow.to_dict(full=True)
    result["generator"] = generator
    result["repo"] = {k: info.get(k) for k in ("full_name", "description", "language", "default_branch", "html_url")}
    result["repo"]["file_count"] = len(info.get("files") or [])
    return jsonify(result), 201
