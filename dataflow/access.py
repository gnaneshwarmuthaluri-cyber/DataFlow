"""Access control: owners, plus teammates invited by email (viewer / editor)."""
from flask_login import current_user

from .models import Flow, Folder, ShareInvite

RANK = {None: 0, "viewer": 1, "editor": 2, "owner": 3}


def _invite_role(target_type, target_id, email):
    inv = ShareInvite.query.filter_by(target_type=target_type, target_id=target_id, email=email).first()
    return inv.role if inv else None


def _best(*roles):
    return max(roles, key=lambda r: RANK.get(r, 0))


def folder_role(folder, user=None):
    user = user or current_user
    if folder is None or not getattr(user, "is_authenticated", False):
        return None
    if folder.owner_id == user.id:
        return "owner"
    return _invite_role("folder", folder.id, (user.email or "").lower())


def flow_role(flow, user=None):
    """Owner, direct flow invite, or invite on the folder of the flow (or of its root flow)."""
    user = user or current_user
    if flow is None or not getattr(user, "is_authenticated", False):
        return None
    if flow.owner_id == user.id:
        return "owner"
    email = (user.email or "").lower()
    role = _invite_role("flow", flow.id, email)
    root = flow
    seen = set()
    while root.parent_flow_id and root.id not in seen:
        seen.add(root.id)
        parent = db_get_flow(root.parent_flow_id)
        if parent is None:
            break
        root = parent
    if root.id != flow.id:
        role = _best(role, _invite_role("flow", root.id, email))
    folder_id = flow.folder_id or root.folder_id
    if folder_id:
        role = _best(role, _invite_role("folder", folder_id, email))
    return role


def db_get_flow(flow_id):
    from .extensions import db

    return db.session.get(Flow, flow_id)


def can_read(role):
    return RANK.get(role, 0) >= RANK["viewer"]


def can_write(role):
    return RANK.get(role, 0) >= RANK["editor"]
