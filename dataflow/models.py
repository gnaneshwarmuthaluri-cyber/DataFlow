"""Database models for DataFlow."""
from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db

SYSTEM_TYPES = ("source", "vendor", "warehouse", "downstream")
# Nodes may also use any custom group name typed by the user (see api.normalize_group).
GROUP_MAX_LEN = 120


def utcnow():
    return datetime.now(timezone.utc)


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False, default="")
    password_hash = db.Column(db.String(255), nullable=True)  # null for OAuth-only users
    github_id = db.Column(db.String(64), unique=True, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return bool(self.password_hash) and check_password_hash(self.password_hash, password)

    def to_dict(self):
        return {"id": self.id, "email": self.email, "name": self.name}


class Flow(db.Model):
    """A data flow: a graph of nodes and edges.

    A flow may be a sub-flow of another flow, attached to a parent node
    (parent_node_id) so users can drill down from that node.
    """

    __tablename__ = "flows"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default="")
    owner_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    folder_id = db.Column(db.Integer, db.ForeignKey("folders.id", ondelete="SET NULL"), nullable=True)
    share_token = db.Column(db.String(64), unique=True, nullable=True)
    is_shared = db.Column(db.Boolean, default=False)
    parent_flow_id = db.Column(db.Integer, db.ForeignKey("flows.id", ondelete="CASCADE"), nullable=True)
    parent_node_id = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    nodes = db.relationship("Node", backref="flow", cascade="all, delete-orphan",
                            foreign_keys="Node.flow_id", lazy="selectin")
    edges = db.relationship("Edge", backref="flow", cascade="all, delete-orphan", lazy="selectin")
    paths = db.relationship("Path", backref="flow", cascade="all, delete-orphan", lazy="selectin")
    owner = db.relationship("User", foreign_keys=[owner_id])
    children = db.relationship("Flow", backref=db.backref("parent", remote_side=[id]),
                               cascade="all, delete-orphan", foreign_keys=[parent_flow_id])

    def breadcrumbs(self):
        chain, cur, guard = [], self, 0
        while cur is not None and guard < 50:
            chain.append({"id": cur.id, "name": cur.name})
            cur = cur.parent
            guard += 1
        return list(reversed(chain))

    def to_dict(self, full=False):
        data = {
            "id": self.id,
            "name": self.name,
            "description": self.description or "",
            "parent_flow_id": self.parent_flow_id,
            "parent_node_id": self.parent_node_id,
            "folder_id": self.folder_id,
            "is_shared": bool(self.is_shared),
            "share_token": self.share_token if self.is_shared else None,
        }
        if full:
            subflows_by_node = {c.parent_node_id: c.id for c in self.children if c.parent_node_id}
            data["nodes"] = [n.to_dict(subflows_by_node.get(n.id)) for n in sorted(self.nodes, key=lambda n: n.id)]
            data["edges"] = [e.to_dict() for e in sorted(self.edges, key=lambda e: e.id)]
            data["paths"] = [p.to_dict() for p in sorted(self.paths, key=lambda p: p.id)]
            data["subflows"] = [
                {"id": c.id, "name": c.name, "parent_node_id": c.parent_node_id}
                for c in sorted(self.children, key=lambda c: c.id)
            ]
            data["breadcrumbs"] = self.breadcrumbs()
            owners = {n.owner for n in self.nodes if n.owner} | {e.owner for e in self.edges if e.owner}
            data["owners"] = sorted(owners)
            data["swimlanes"] = sorted({n.swimlane for n in self.nodes if n.swimlane})
        return data


class Node(db.Model):
    __tablename__ = "nodes"

    id = db.Column(db.Integer, primary_key=True)
    flow_id = db.Column(db.Integer, db.ForeignKey("flows.id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    system_type = db.Column(db.String(GROUP_MAX_LEN), nullable=False, default="source")  # group name (standard or custom)
    description = db.Column(db.Text, default="")
    # Narration shown while the cinematic "GPS" view walks through this node.
    narration = db.Column(db.String(300), default="")
    # Team member responsible for this node (sub-flow assignment).
    owner = db.Column(db.String(120), default="")
    # Horizontal swimlane (team / domain row) this node belongs to, e.g. "Front Office".
    swimlane = db.Column(db.String(120), default="")
    x = db.Column(db.Float, default=0.0)
    y = db.Column(db.Float, default=0.0)

    def to_dict(self, subflow_id=None):
        return {
            "id": self.id,
            "flow_id": self.flow_id,
            "name": self.name,
            "system_type": self.system_type,
            "description": self.description or "",
            "narration": self.narration or "",
            "owner": self.owner or "",
            "swimlane": self.swimlane or "",
            "x": self.x,
            "y": self.y,
            "subflow_id": subflow_id,
        }


class Edge(db.Model):
    __tablename__ = "edges"

    id = db.Column(db.Integer, primary_key=True)
    flow_id = db.Column(db.Integer, db.ForeignKey("flows.id", ondelete="CASCADE"), nullable=False)
    source_id = db.Column(db.Integer, db.ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False)
    target_id = db.Column(db.Integer, db.ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(200), default="")
    owner = db.Column(db.String(120), default="")

    def to_dict(self):
        return {
            "id": self.id,
            "flow_id": self.flow_id,
            "source_id": self.source_id,
            "target_id": self.target_id,
            "name": self.name or "",
            "owner": self.owner or "",
        }


class Path(db.Model):
    """A named, saved end-to-end route through a flow."""

    __tablename__ = "paths"

    id = db.Column(db.Integer, primary_key=True)
    flow_id = db.Column(db.Integer, db.ForeignKey("flows.id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default="")
    node_ids = db.Column(db.JSON, default=list)
    edge_ids = db.Column(db.JSON, default=list)

    def to_dict(self):
        return {
            "id": self.id,
            "flow_id": self.flow_id,
            "name": self.name,
            "description": self.description or "",
            "node_ids": list(self.node_ids or []),
            "edge_ids": list(self.edge_ids or []),
        }


class Setting(db.Model):
    """Small key/value store (telemetry consent, install id, ...)."""

    __tablename__ = "settings"

    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.String(255))


class TelemetryEvent(db.Model):
    """Events received by the local reference telemetry endpoint. No PII."""

    __tablename__ = "telemetry_events"

    id = db.Column(db.Integer, primary_key=True)
    event = db.Column(db.String(64), nullable=False)
    app_version = db.Column(db.String(32))
    install_id = db.Column(db.String(64))
    received_at = db.Column(db.DateTime, default=utcnow)

    def to_dict(self):
        return {
            "event": self.event,
            "app_version": self.app_version,
            "install_id": self.install_id,
            "received_at": self.received_at.isoformat() if self.received_at else None,
        }


class Folder(db.Model):
    """A workspace folder that groups flows on the Homepage."""

    __tablename__ = "folders"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default="")
    owner_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    share_token = db.Column(db.String(64), unique=True, nullable=True)
    is_shared = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    owner = db.relationship("User")
    flows = db.relationship("Flow", backref="folder", foreign_keys="Flow.folder_id")

    def to_dict(self):
        top = [f for f in self.flows if not f.parent_flow_id]
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description or "",
            "owner_id": self.owner_id,
            "is_shared": bool(self.is_shared),
            "share_token": self.share_token if self.is_shared else None,
            "flow_count": len(top),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class ShareInvite(db.Model):
    """Share a folder or flow with a teammate by email (viewer or editor)."""

    __tablename__ = "share_invites"

    id = db.Column(db.Integer, primary_key=True)
    target_type = db.Column(db.String(10), nullable=False)  # "folder" | "flow"
    target_id = db.Column(db.Integer, nullable=False)
    email = db.Column(db.String(255), nullable=False, index=True)
    role = db.Column(db.String(10), nullable=False, default="viewer")  # "viewer" | "editor"
    invited_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "target_type": self.target_type,
            "target_id": self.target_id,
            "email": self.email,
            "role": self.role,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
