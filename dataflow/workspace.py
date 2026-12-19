"""Homepage / workspace hub: folders, sharing (links + email invites), what's new."""
import json
import os
import re
import secrets
import subprocess

from flask import Blueprint, abort, current_app, jsonify, request
from flask_login import current_user, login_required

from . import access
from .extensions import db
from .models import Flow, Folder, ShareInvite, User

workspace_bp = Blueprint("workspace", __name__, url_prefix="/api")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _body():
    return request.get_json(silent=True) or {}


def _error(message, status=400):
    return jsonify({"error": message}), status


def _new_token():
    return secrets.token_urlsafe(12)


def _flow_card(flow, role):
    d = flow.to_dict()
    d["node_count"] = len(flow.nodes)
    d["edge_count"] = len(flow.edges)
    d["path_count"] = len(flow.paths)
    d["swimlanes"] = sorted({n.swimlane for n in flow.nodes if n.swimlane})
    d["access"] = role
    d["owner_email"] = flow.owner.email if flow.owner else None
    return d


def _top_flows(folder_id=None, owner_id=None):
    q = Flow.query.filter(Flow.parent_flow_id.is_(None))
    if owner_id is not None:
        q = q.filter_by(owner_id=owner_id)
    if folder_id is not None:
        q = q.filter_by(folder_id=folder_id)
    return q.order_by(Flow.id).all()


# ------------------------------------------------------------------- folders
def _get_folder(folder_id, write=False, owner_only=False):
    folder = db.session.get(Folder, folder_id)
    role = access.folder_role(folder) if folder else None
    if folder is None or not access.can_read(role):
        abort(404)
    if owner_only and role != "owner":
        abort(403, description="Only the folder owner can do that")
    if write and not access.can_write(role):
        abort(403, description="You have view-only access to this folder")
    return folder, role


@workspace_bp.get("/folders")
@login_required
def list_folders():
    own = Folder.query.filter_by(owner_id=current_user.id).order_by(Folder.id).all()
    out = []
    for f in own:
        d = f.to_dict()
        d["access"] = "owner"
        out.append(d)
    return jsonify(out)


@workspace_bp.post("/folders")
@login_required
def create_folder():
    data = _body()
    name = (data.get("name") or "").strip()
    if not name:
        return _error("Folder name is required")
    folder = Folder(name=name[:200], description=(data.get("description") or "").strip(),
                    owner_id=current_user.id)
    db.session.add(folder)
    db.session.commit()
    d = folder.to_dict()
    d["access"] = "owner"
    return jsonify(d), 201


@workspace_bp.get("/folders/<int:folder_id>")
@login_required
def get_folder(folder_id):
    folder, role = _get_folder(folder_id)
    d = folder.to_dict()
    d["access"] = role
    d["flows"] = [_flow_card(f, access.flow_role(f)) for f in _top_flows(folder.id)]
    return jsonify(d)


@workspace_bp.route("/folders/<int:folder_id>", methods=["PUT", "PATCH"])
@login_required
def update_folder(folder_id):
    folder, role = _get_folder(folder_id, write=True)
    data = _body()
    if "name" in data:
        name = (data.get("name") or "").strip()
        if not name:
            return _error("Folder name cannot be empty")
        folder.name = name[:200]
    if "description" in data:
        folder.description = (data.get("description") or "").strip()
    db.session.commit()
    d = folder.to_dict()
    d["access"] = role
    return jsonify(d)


@workspace_bp.delete("/folders/<int:folder_id>")
@login_required
def delete_folder(folder_id):
    folder, _ = _get_folder(folder_id, owner_only=True)
    # Flows are kept and become unfiled.
    for flow in Flow.query.filter_by(folder_id=folder.id).all():
        flow.folder_id = None
    ShareInvite.query.filter_by(target_type="folder", target_id=folder.id).delete()
    db.session.delete(folder)
    db.session.commit()
    return jsonify({"ok": True})


# ------------------------------------------------------------------ overview
@workspace_bp.get("/workspace")
@login_required
def workspace_overview():
    """Everything the Homepage needs in one call."""
    folders = []
    for f in Folder.query.filter_by(owner_id=current_user.id).order_by(Folder.id).all():
        d = f.to_dict()
        d["access"] = "owner"
        folders.append(d)
    flows = [_flow_card(f, "owner") for f in _top_flows(owner_id=current_user.id)]

    email = (current_user.email or "").lower()
    shared = []
    seen = set()
    for inv in ShareInvite.query.filter_by(email=email).order_by(ShareInvite.id).all():
        key = (inv.target_type, inv.target_id)
        if key in seen:
            continue
        seen.add(key)
        if inv.target_type == "folder":
            folder = db.session.get(Folder, inv.target_id)
            if folder is None or folder.owner_id == current_user.id:
                continue
            d = folder.to_dict()
            d.update({"kind": "folder", "role": inv.role, "shared_by": folder.owner.email if folder.owner else None,
                      "flows": [_flow_card(f, inv.role) for f in _top_flows(folder.id)]})
            shared.append(d)
        else:
            flow = db.session.get(Flow, inv.target_id)
            if flow is None or flow.owner_id == current_user.id:
                continue
            d = _flow_card(flow, inv.role)
            d.update({"kind": "flow", "role": inv.role, "shared_by": flow.owner.email if flow.owner else None})
            shared.append(d)
    return jsonify({"folders": folders, "flows": flows, "shared_with_me": shared,
                    "user": {"email": current_user.email, "name": current_user.name or current_user.email}})


# -------------------------------------------------------------------- shares
def _share_target(target_type, target_id):
    """Only owners manage sharing."""
    if target_type == "folder":
        obj = db.session.get(Folder, target_id)
    elif target_type == "flow":
        obj = db.session.get(Flow, target_id)
    else:
        return None
    if obj is None or obj.owner_id != current_user.id:
        return None
    return obj


def _share_state(target_type, obj):
    invites = ShareInvite.query.filter_by(target_type=target_type, target_id=obj.id).order_by(ShareInvite.id).all()
    return {
        "target_type": target_type,
        "target_id": obj.id,
        "name": obj.name,
        "is_shared": bool(obj.is_shared),
        "share_token": obj.share_token if obj.is_shared else None,
        "share_url": ("/shared/%s/%s" % (target_type, obj.share_token)) if obj.is_shared and obj.share_token else None,
        "invites": [i.to_dict() for i in invites],
    }


@workspace_bp.get("/shares/<target_type>/<int:target_id>")
@login_required
def get_share(target_type, target_id):
    obj = _share_target(target_type, target_id)
    if obj is None:
        return _error("Not found", 404)
    return jsonify(_share_state(target_type, obj))


@workspace_bp.post("/shares/<target_type>/<int:target_id>/link")
@login_required
def toggle_share_link(target_type, target_id):
    obj = _share_target(target_type, target_id)
    if obj is None:
        return _error("Not found", 404)
    data = _body()
    enabled = data.get("enabled", not obj.is_shared)
    if enabled:
        if not obj.share_token or data.get("regenerate"):
            obj.share_token = _new_token()
        obj.is_shared = True
    else:
        obj.is_shared = False
    db.session.commit()
    return jsonify(_share_state(target_type, obj))


@workspace_bp.post("/shares/<target_type>/<int:target_id>/invites")
@login_required
def add_invite(target_type, target_id):
    obj = _share_target(target_type, target_id)
    if obj is None:
        return _error("Not found", 404)
    data = _body()
    email = (data.get("email") or "").strip().lower()
    role = (data.get("role") or "viewer").strip().lower()
    if not EMAIL_RE.match(email):
        return _error("Enter a valid email address")
    if role not in ("viewer", "editor"):
        return _error("Role must be viewer or editor")
    if email == (current_user.email or "").lower():
        return _error("You already own this %s" % target_type)
    inv = ShareInvite.query.filter_by(target_type=target_type, target_id=target_id, email=email).first()
    if inv is None:
        inv = ShareInvite(target_type=target_type, target_id=target_id, email=email, role=role,
                          invited_by=current_user.id)
        db.session.add(inv)
    else:
        inv.role = role
    db.session.commit()
    state = _share_state(target_type, obj)
    state["invitee_registered"] = User.query.filter(db.func.lower(User.email) == email).first() is not None
    return jsonify(state), 201


@workspace_bp.delete("/shares/invites/<int:invite_id>")
@login_required
def remove_invite(invite_id):
    inv = db.session.get(ShareInvite, invite_id)
    if inv is None or _share_target(inv.target_type, inv.target_id) is None:
        return _error("Not found", 404)
    db.session.delete(inv)
    db.session.commit()
    return jsonify({"ok": True})


# ------------------------------------------------------------- public shares
def _public_flow(token):
    return Flow.query.filter_by(share_token=token, is_shared=True).first()


def _public_folder(token):
    return Folder.query.filter_by(share_token=token, is_shared=True).first()


def _public_payload(flow):
    d = flow.to_dict(full=True)
    d["access"] = "public"
    d["read_only"] = True
    d.pop("share_token", None)
    # Sub-flow links are only usable inside the app; keep names for display.
    return d


@workspace_bp.get("/shared/flow/<token>")
def shared_flow(token):
    flow = _public_flow(token)
    if flow is None:
        return _error("This share link is not available", 404)
    return jsonify(_public_payload(flow))


@workspace_bp.get("/shared/flow/<token>/subflows/<int:sub_id>")
def shared_subflow(token, sub_id):
    root = _public_flow(token)
    if root is None:
        return _error("This share link is not available", 404)
    sub = db.session.get(Flow, sub_id)
    cur = sub
    while cur is not None and cur.id != root.id and cur.parent_flow_id:
        cur = db.session.get(Flow, cur.parent_flow_id)
    if sub is None or cur is None or cur.id != root.id:
        return _error("Not found", 404)
    return jsonify(_public_payload(sub))


@workspace_bp.get("/shared/folder/<token>")
def shared_folder(token):
    folder = _public_folder(token)
    if folder is None:
        return _error("This share link is not available", 404)
    flows = []
    for f in _top_flows(folder.id):
        d = _flow_card(f, "public")
        d.pop("share_token", None)
        d.pop("owner_email", None)
        flows.append(d)
    return jsonify({"id": folder.id, "name": folder.name, "description": folder.description or "",
                    "read_only": True, "flows": flows})


@workspace_bp.get("/shared/folder/<token>/flows/<int:flow_id>")
def shared_folder_flow(token, flow_id):
    folder = _public_folder(token)
    if folder is None:
        return _error("This share link is not available", 404)
    flow = db.session.get(Flow, flow_id)
    root = flow
    while root is not None and root.parent_flow_id:
        root = db.session.get(Flow, root.parent_flow_id)
    if flow is None or root is None or root.folder_id != folder.id:
        return _error("Not found", 404)
    return jsonify(_public_payload(flow))


# ----------------------------------------------------------------- whats new
STATIC_CHANGELOG = [
    {"title": "Add swimlanes, Visio (.vsdx) import, and AI/Text flow builder", "date": "2026-12-18"},
    {"title": "Add generic Investments DataFlow example", "date": "2026-12-18"},
    {"title": "Initial DataFlow scaffold", "date": "2026-12-18"},
]


def _changelog_fallback(root):
    path = os.path.join(root, "CHANGELOG.json")
    try:
        with open(path, encoding="utf-8") as fh:
            items = json.load(fh)
        if isinstance(items, list) and items:
            return items, "changelog"
    except (OSError, ValueError):
        pass
    return STATIC_CHANGELOG, "static"


def whats_new(limit=10):
    root = os.path.dirname(current_app.root_path)
    if os.path.exists(os.path.join(root, ".git")):
        try:
            out = subprocess.run(
                ["git", "log", "-n", str(limit), "--pretty=format:%h%x1f%ad%x1f%s%x1f%b%x1e", "--date=iso-strict"],
                cwd=root, capture_output=True, text=True, timeout=5, check=True,
            ).stdout
            items = []
            for rec in out.split("\x1e"):
                rec = rec.strip("\n")
                if not rec.strip():
                    continue
                parts = rec.split("\x1f")
                if len(parts) < 3:
                    continue
                items.append({"hash": parts[0], "date": parts[1], "title": parts[2].strip(),
                              "body": (parts[3] if len(parts) > 3 else "").strip()})
            if items:
                return items, "git"
        except (OSError, subprocess.SubprocessError):
            pass
    return _changelog_fallback(root)


@workspace_bp.get("/whats-new")
def whats_new_endpoint():
    items, source = whats_new()
    return jsonify({"source": source, "items": items})
