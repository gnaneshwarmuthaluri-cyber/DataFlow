"""Tests for the Homepage / Workspace Hub, sharing, What's New and the GitHub repo builder."""
import json
import os
import sqlite3

import pytest

from dataflow import create_app, importers
from dataflow.extensions import db
from dataflow.models import Flow, Folder


def _register(app, email):
    c = app.test_client()
    res = c.post("/register", json={"email": email, "password": "password123", "name": email.split("@")[0]})
    assert res.status_code in (200, 201, 302)
    return c


# ------------------------------------------------------------------- homepage
def test_home_is_default_landing_and_builder_moved(demo):
    res = demo.get("/")
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert "Folders &amp; Flows" in html and "What's New" in html and "How it works" in html
    assert "Shared with me" in html
    assert demo.get("/builder").status_code == 200
    assert 'id="canvas"' in demo.get("/builder").get_data(as_text=True)


def test_login_redirects_to_home(client):
    res = client.post("/login", data={"email": "demo@dataflow.dev", "password": "dataflow123"})
    assert res.status_code in (302, 303)
    assert res.headers["Location"].endswith("/")


def test_home_requires_login(client):
    res = client.get("/")
    assert res.status_code == 302 and "/login" in res.headers["Location"]


# -------------------------------------------------------------------- folders
def test_default_folder_seeded(app, demo):
    folders = demo.get("/api/folders").get_json()
    assert [f["name"] for f in folders] == ["Investments Demo"]
    with app.app_context():
        flow = Flow.query.filter_by(name="Investments DataFlow", parent_flow_id=None).first()
        assert flow.folder_id == folders[0]["id"]
    ws = demo.get("/api/workspace").get_json()
    assert ws["folders"][0]["flow_count"] == 1
    assert ws["flows"][0]["folder_id"] == folders[0]["id"]


def test_folder_crud(demo):
    res = demo.post("/api/folders", json={"name": "Reporting", "description": "Monthly reports"})
    assert res.status_code == 201
    fid = res.get_json()["id"]
    assert demo.post("/api/folders", json={"name": "  "}).status_code == 400

    res = demo.patch(f"/api/folders/{fid}", json={"name": "Reporting v2"})
    assert res.status_code == 200 and res.get_json()["name"] == "Reporting v2"
    assert demo.get(f"/api/folders/{fid}").get_json()["description"] == "Monthly reports"

    # create a flow directly inside the folder
    flow = demo.post("/api/flows", json={"name": "Report flow", "folder_id": fid}).get_json()
    assert flow["folder_id"] == fid
    detail = demo.get(f"/api/folders/{fid}").get_json()
    assert [f["name"] for f in detail["flows"]] == ["Report flow"]

    # deleting a folder keeps its flows (they become unfiled)
    assert demo.delete(f"/api/folders/{fid}").status_code == 200
    assert demo.get(f"/api/folders/{fid}").status_code == 404
    assert demo.get(f"/api/flows/{flow['id']}").get_json()["folder_id"] is None


def test_move_flow_between_folders(demo, main_flow):
    fid = demo.post("/api/folders", json={"name": "Archive"}).get_json()["id"]
    res = demo.patch(f"/api/flows/{main_flow['id']}", json={"folder_id": fid})
    assert res.status_code == 200 and res.get_json()["folder_id"] == fid
    res = demo.patch(f"/api/flows/{main_flow['id']}", json={"folder_id": None})
    assert res.get_json()["folder_id"] is None
    assert demo.patch(f"/api/flows/{main_flow['id']}", json={"folder_id": 9999}).status_code == 404


def test_folders_are_private(app, demo):
    fid = demo.get("/api/folders").get_json()[0]["id"]
    other = _register(app, "stranger@example.com")
    assert other.get("/api/folders").get_json() == []
    assert other.get(f"/api/folders/{fid}").status_code == 404
    assert other.patch(f"/api/folders/{fid}", json={"name": "x"}).status_code == 404


def test_startup_migration_adds_folder_columns(tmp_path):
    """A database created by the previous version (flows without folder/share columns) upgrades on startup."""
    path = tmp_path / "legacy.db"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(255) NOT NULL, name VARCHAR(120) NOT NULL,
            password_hash VARCHAR(255), github_id VARCHAR(64), created_at DATETIME);
        CREATE TABLE flows (id INTEGER PRIMARY KEY, name VARCHAR(200) NOT NULL, description TEXT,
            owner_id INTEGER NOT NULL, parent_flow_id INTEGER, parent_node_id INTEGER, created_at DATETIME,
            updated_at DATETIME);
    """)
    con.commit()
    con.close()
    create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{path}", "AUTO_SEED": True})
    con = sqlite3.connect(path)
    cols = {r[1] for r in con.execute("PRAGMA table_info(flows)")}
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    assert {"folder_id", "share_token", "is_shared"} <= cols
    assert {"folders", "share_invites"} <= tables


# -------------------------------------------------------------------- sharing
def test_public_flow_share_link_without_login(app, demo, main_flow):
    fid = main_flow["id"]
    assert demo.get(f"/api/shares/flow/{fid}").get_json()["is_shared"] is False
    st = demo.post(f"/api/shares/flow/{fid}/link", json={"enabled": True}).get_json()
    assert st["is_shared"] and st["share_url"].startswith("/shared/flow/")
    token = st["share_token"]

    anon = app.test_client()
    page = anon.get(f"/shared/flow/{token}")
    assert page.status_code == 200 and "Read-only shared view" in page.get_data(as_text=True)
    data = anon.get(f"/api/shared/flow/{token}").get_json()
    assert data["name"] == "Investments DataFlow" and len(data["nodes"]) == 9
    assert data["paths"] and data["swimlanes"] and data["read_only"] is True
    # sub-flows of the shared flow are viewable too
    sub = next(s for s in data["subflows"])
    assert anon.get(f"/api/shared/flow/{token}/subflows/{sub['id']}").status_code == 200
    assert anon.get(f"/api/shared/flow/{token}/subflows/99999").status_code == 404

    # turning sharing off invalidates the link
    demo.post(f"/api/shares/flow/{fid}/link", json={"enabled": False})
    assert anon.get(f"/api/shared/flow/{token}").status_code == 404
    assert anon.get(f"/shared/flow/{token}").status_code == 200  # page shows "not available" message
    # regenerating produces a new token
    new = demo.post(f"/api/shares/flow/{fid}/link", json={"enabled": True, "regenerate": True}).get_json()
    assert new["share_token"] != token
    assert anon.get(f"/api/shared/flow/{token}").status_code == 404
    assert anon.get(f"/api/shared/flow/{new['share_token']}").status_code == 200


def test_public_folder_share_link_without_login(app, demo):
    folder = demo.get("/api/folders").get_json()[0]
    st = demo.post(f"/api/shares/folder/{folder['id']}/link", json={"enabled": True}).get_json()
    token = st["share_token"]
    anon = app.test_client()
    assert anon.get(f"/shared/folder/{token}").status_code == 200
    data = anon.get(f"/api/shared/folder/{token}").get_json()
    assert data["name"] == "Investments Demo"
    assert [f["name"] for f in data["flows"]] == ["Investments DataFlow"]
    flow_id = data["flows"][0]["id"]
    g = anon.get(f"/api/shared/folder/{token}/flows/{flow_id}")
    assert g.status_code == 200 and len(g.get_json()["nodes"]) == 9
    other = demo.post("/api/flows", json={"name": "Not in folder"}).get_json()
    assert anon.get(f"/api/shared/folder/{token}/flows/{other['id']}").status_code == 404
    assert anon.get("/api/shared/folder/does-not-exist").status_code == 404


def test_only_owner_manages_sharing(app, demo, main_flow):
    other = _register(app, "nobody@example.com")
    assert other.get(f"/api/shares/flow/{main_flow['id']}").status_code == 404
    assert other.post(f"/api/shares/flow/{main_flow['id']}/link", json={"enabled": True}).status_code == 404


def test_email_invite_shows_in_shared_with_me(app, demo, main_flow):
    res = demo.post(f"/api/shares/flow/{main_flow['id']}/invites", json={"email": "Viewer@Example.com", "role": "viewer"})
    assert res.status_code == 201
    folder = demo.get("/api/folders").get_json()[0]
    assert demo.post(f"/api/shares/folder/{folder['id']}/invites",
                     json={"email": "editor@example.com", "role": "editor"}).status_code == 201
    assert demo.post(f"/api/shares/flow/{main_flow['id']}/invites", json={"email": "bad"}).status_code == 400
    assert demo.post(f"/api/shares/flow/{main_flow['id']}/invites",
                     json={"email": "a@example.com", "role": "admin"}).status_code == 400

    viewer = _register(app, "viewer@example.com")
    shared = viewer.get("/api/workspace").get_json()["shared_with_me"]
    assert len(shared) == 1 and shared[0]["kind"] == "flow" and shared[0]["role"] == "viewer"
    assert shared[0]["shared_by"] == "demo@dataflow.dev"
    # viewer can read but not modify
    assert viewer.get(f"/api/flows/{main_flow['id']}").get_json()["access"] == "viewer"
    node_id = main_flow["nodes"][0]["id"]
    assert viewer.patch(f"/api/nodes/{node_id}", json={"name": "Hacked"}).status_code == 403
    assert viewer.delete(f"/api/flows/{main_flow['id']}").status_code == 403

    editor = _register(app, "editor@example.com")
    shared = editor.get("/api/workspace").get_json()["shared_with_me"]
    assert len(shared) == 1 and shared[0]["kind"] == "folder"
    assert [f["name"] for f in shared[0]["flows"]] == ["Investments DataFlow"]
    assert editor.patch(f"/api/nodes/{node_id}", json={"narration": "Edited by teammate"}).status_code == 200
    # sub-flow reachable through folder invite
    sub = main_flow["subflows"][0]
    assert editor.get(f"/api/flows/{sub['id']}").status_code == 200

    # removing the invite revokes access
    inv = demo.get(f"/api/shares/flow/{main_flow['id']}").get_json()["invites"][0]
    assert demo.delete(f"/api/shares/invites/{inv['id']}").status_code == 200
    assert viewer.get(f"/api/flows/{main_flow['id']}").status_code == 404
    assert viewer.get("/api/workspace").get_json()["shared_with_me"] == []


# ------------------------------------------------------------------ whats new
def test_whats_new_reads_git_history(client):
    res = client.get("/api/whats-new")
    assert res.status_code == 200
    data = res.get_json()
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    if os.path.exists(os.path.join(root, ".git")):
        assert data["source"] == "git"
    assert 1 <= len(data["items"]) <= 10
    assert all(it["title"] and it["date"] for it in data["items"])


def test_whats_new_falls_back_without_git(app, tmp_path, monkeypatch):
    from dataflow import workspace

    fake_root = tmp_path / "deployed"
    (fake_root / "dataflow").mkdir(parents=True)
    (fake_root / "CHANGELOG.json").write_text(json.dumps([{"title": "Released homepage", "date": "2026-12-18"}]))
    monkeypatch.setattr(workspace, "current_app", type("A", (), {"root_path": str(fake_root / "dataflow")}))
    items, source = workspace.whats_new()
    assert source == "changelog" and items[0]["title"] == "Released homepage"
    (fake_root / "CHANGELOG.json").unlink()
    items, source = workspace.whats_new()
    assert source == "static" and items


# --------------------------------------------------------------- repo builder
TREE = [
    "README.md", "pyproject.toml", "docker-compose.yml", "Dockerfile", ".github/workflows/ci.yml",
    "frontend/package.json", "frontend/src/App.jsx",
    "backend/app.py", "backend/routes/orders.py", "backend/services/orders.py", "backend/models/order.py",
    "backend/workers/tasks.py", "backend/clients/market_data.py", "tests/test_app.py",
]
FILES = {
    "README.md": "# Orders service\nExample app.",
    "pyproject.toml": '[project]\ndependencies = ["flask", "sqlalchemy", "psycopg2-binary", "celery", "redis", "requests"]',
    "docker-compose.yml": "services:\n  db:\n    image: postgres:16\n  cache:\n    image: redis\n",
    "frontend/package.json": '{"dependencies": {"react": "^18.0.0"}}',
}


@pytest.fixture()
def mock_github(monkeypatch):
    calls = []

    class Resp:
        def __init__(self, status=200, payload=None, text=""):
            self.status_code = status
            self.ok = status < 400
            self._payload = payload
            self.text = text

        def json(self):
            return self._payload

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(url)
        if url == "https://api.github.com/repos/acme/orders":
            return Resp(payload={"full_name": "acme/orders", "description": "Order processing service",
                                 "language": "Python", "default_branch": "main",
                                 "html_url": "https://github.com/acme/orders", "topics": []})
        if url == "https://api.github.com/repos/acme/orders/git/trees/main":
            assert params == {"recursive": "1"}
            return Resp(payload={"tree": [{"path": p, "type": "blob"} for p in TREE]})
        if url.startswith("https://api.github.com/repos/acme/orders/contents/"):
            path = url.split("/contents/", 1)[1]
            return Resp(text=FILES.get(path, ""))
        return Resp(status=404, payload={"message": "Not Found"})

    monkeypatch.setattr(importers.requests, "get", fake_get)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    return calls


def test_parse_repo_url():
    assert importers.parse_repo_url("https://github.com/acme/orders") == ("acme", "orders")
    assert importers.parse_repo_url("acme/orders") == ("acme", "orders")
    assert importers.parse_repo_url("https://github.com/acme/orders.git/") == ("acme", "orders")
    for bad in ["", "not a repo", "https://gitlab.com/", "https://example.com/a/b/c/d"]:
        with pytest.raises(importers.ImportError_):
            importers.parse_repo_url(bad)


def test_repo_import_local_analyzer(demo, mock_github):
    res = demo.post("/api/flows/import/repo", json={"repo_url": "https://github.com/acme/orders"})
    assert res.status_code == 201, res.get_json()
    data = res.get_json()
    assert data["generator"] == "repo-local"
    assert data["name"] == "acme/orders DataFlow"
    names = {n["name"] for n in data["nodes"]}
    assert "React Frontend" in names
    assert any(n.startswith("Backend API") for n in names)
    assert "PostgreSQL Database" in names
    lanes = {n["swimlane"] for n in data["nodes"]}
    assert {"Client / UI", "Application", "Data & Storage", "External / Ops"} <= lanes
    assert len(data["edges"]) >= 5
    assert all(n["narration"] for n in data["nodes"])
    path = next(p for p in data["paths"] if p["name"] == "Main request / data path")
    by_id = {n["id"]: n["name"] for n in data["nodes"]}
    steps = [by_id[i] for i in path["node_ids"]]
    assert steps[0] == "React Frontend" and steps[1].startswith("Backend API")
    assert "PostgreSQL Database" in steps
    assert "https://api.github.com/repos/acme/orders" in mock_github


def test_repo_import_llm_and_fallback(demo, mock_github, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    llm_spec = {
        "nodes": [
            {"name": "React Frontend", "swimlane": "Client / UI"},
            {"name": "Orders API", "swimlane": "Application", "narration": "Handles orders"},
            {"name": "Orders DB", "swimlane": "Data & Storage"},
        ],
        "edges": [{"source": "React Frontend", "target": "Orders API"}, {"source": "Orders API", "target": "Orders DB"}],
        "paths": [{"name": "Main request / data path", "nodes": ["React Frontend", "Orders API", "Orders DB"]}],
    }
    monkeypatch.setattr(importers, "generate_with_llm", lambda prompt, timeout=60: llm_spec)
    res = demo.post("/api/flows/import/repo", json={"repo_url": "acme/orders", "use_llm": True, "name": "Orders (AI)"})
    assert res.status_code == 201
    data = res.get_json()
    assert data["generator"] == "repo-llm" and data["name"] == "Orders (AI)"
    assert {n["name"] for n in data["nodes"]} == {"React Frontend", "Orders API", "Orders DB"}

    def boom(prompt, timeout=60):
        raise importers.requests.RequestException("down")

    monkeypatch.setattr(importers, "generate_with_llm", boom)
    data = demo.post("/api/flows/import/repo", json={"repo_url": "acme/orders", "use_llm": True}).get_json()
    assert data["generator"] == "repo-local-fallback"
    assert any(n["name"] == "PostgreSQL Database" for n in data["nodes"])


def test_repo_import_errors(demo, mock_github):
    assert demo.post("/api/flows/import/repo", json={}).status_code == 400
    assert demo.post("/api/flows/import/repo", json={"repo_url": "not a repo"}).status_code == 400
    res = demo.post("/api/flows/import/repo", json={"repo_url": "acme/missing"})
    assert res.status_code == 400 and "not found" in res.get_json()["error"]


def test_repo_import_requires_login(client):
    assert client.post("/api/flows/import/repo", json={"repo_url": "acme/orders"}).status_code == 401


def test_repo_import_into_folder(demo, mock_github):
    fid = demo.post("/api/folders", json={"name": "Repos"}).get_json()["id"]
    data = demo.post("/api/flows/import/repo", json={"repo_url": "acme/orders", "folder_id": fid}).get_json()
    assert data["folder_id"] == fid
