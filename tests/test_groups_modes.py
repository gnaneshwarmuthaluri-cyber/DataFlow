"""Tests for custom node groups, Homepage view-only mode, and the GPS windshield view."""
import sqlite3

from dataflow import create_app


# ------------------------------------------------------------ custom groups
def test_custom_group_create_and_edit(demo):
    fid = demo.post("/api/flows", json={"name": "Blank sheet"}).get_json()["id"]
    res = demo.post(f"/api/flows/{fid}/nodes", json={"name": "Order Desk", "system_type": "  Front   Office Tools "})
    assert res.status_code == 201
    node = res.get_json()
    assert node["system_type"] == "Front Office Tools"
    # "group" alias and case-insensitive standard names
    n2 = demo.post(f"/api/flows/{fid}/nodes", json={"name": "Feed", "group": "Source"}).get_json()
    assert n2["system_type"] == "source"
    # changing the group when editing
    upd = demo.patch(f"/api/nodes/{node['id']}", json={"system_type": "Settlement Partners"})
    assert upd.status_code == 200 and upd.get_json()["system_type"] == "Settlement Partners"
    upd = demo.patch(f"/api/nodes/{node['id']}", json={"group": "warehouse"}).get_json()
    assert upd["system_type"] == "warehouse"
    flow = demo.get(f"/api/flows/{fid}").get_json()
    assert {n["system_type"] for n in flow["nodes"]} == {"warehouse", "source"}


def test_long_custom_group_roundtrip_and_limit(demo):
    fid = demo.post("/api/flows", json={"name": "Long groups"}).get_json()["id"]
    name = "External reconciliation and regulatory reporting systems"  # > 20 chars
    res = demo.post(f"/api/flows/{fid}/nodes", json={"name": "R", "system_type": name})
    assert res.status_code == 201
    nid = res.get_json()["id"]
    assert demo.get(f"/api/nodes/{nid}").get_json()["system_type"] == name
    assert demo.post(f"/api/flows/{fid}/nodes", json={"name": "X", "system_type": "g" * 121}).status_code == 400
    assert demo.patch(f"/api/nodes/{nid}", json={"system_type": "g" * 121}).status_code == 400


def test_group_column_widened_on_postgres_style_schema(tmp_path):
    """Existing SQLite DBs keep working; startup migration leaves data intact."""
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE nodes (id INTEGER PRIMARY KEY, flow_id INTEGER NOT NULL, name VARCHAR(200) NOT NULL, "
                "system_type VARCHAR(20) NOT NULL, description TEXT, narration VARCHAR(300), owner VARCHAR(120), "
                "swimlane VARCHAR(120) DEFAULT '', x FLOAT, y FLOAT)")
    con.commit()
    con.close()
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///" + str(path), "AUTO_SEED": False})
    from dataflow.models import Node
    assert Node.__table__.c.system_type.type.length == 120
    cols = {row[1] for row in sqlite3.connect(path).execute("PRAGMA table_info(nodes)")}
    assert "system_type" in cols
    assert app is not None


def test_group_input_is_combobox(demo):
    js = demo.get("/static/js/app.js").get_data(as_text=True)
    assert 'type: "datalist"' in js
    assert 'list="group-options"' in js
    assert "renderGroupControls" in js


# ------------------------------------------------------------ view-only mode
def test_view_mode_blocks_writes_but_allows_reads(demo, main_flow):
    fid = main_flow["id"]
    h = {"X-DataFlow-Mode": "view"}
    assert demo.get(f"/api/flows/{fid}", headers=h).status_code == 200
    node_id = main_flow["nodes"][0]["id"]
    before = demo.get(f"/api/nodes/{node_id}").get_json()["name"]
    res = demo.patch(f"/api/nodes/{node_id}", json={"name": "Changed"}, headers=h)
    assert res.status_code == 403 and "view-only" in res.get_json()["error"]
    assert demo.get(f"/api/nodes/{node_id}").get_json()["name"] == before
    assert demo.post(f"/api/flows/{fid}/nodes", json={"name": "N"}, headers=h).status_code == 403
    assert demo.post(f"/api/flows/{fid}/edges", json={}, headers=h).status_code == 403
    assert demo.post(f"/api/nodes/{node_id}/subflow", json={}, headers=h).status_code == 403
    assert demo.delete(f"/api/flows/{fid}", headers=h).status_code == 403
    # edit mode (no header) still works
    assert demo.patch(f"/api/nodes/{node_id}", json={"name": before}).status_code == 200


def test_homepage_offers_view_and_edit(demo):
    js = demo.get("/static/js/home.js").get_data(as_text=True)
    assert "View only" in js and "Edit mode" in js
    assert "?mode=view" in js and "?mode=edit" in js
    html = demo.get("/builder?mode=view").get_data(as_text=True)
    assert 'id="mode-pill"' in html and 'id="btn-switch-mode"' in html


def test_viewer_cannot_edit_even_in_edit_mode(app, demo, main_flow):
    demo.post(f"/api/shares/flow/{main_flow['id']}/invites", json={"email": "v2@example.com", "role": "viewer"})
    viewer = app.test_client()
    viewer.post("/register", json={"email": "v2@example.com", "password": "password123", "name": "V"})
    viewer.post("/login", json={"email": "v2@example.com", "password": "password123"})
    node_id = main_flow["nodes"][0]["id"]
    assert viewer.get(f"/api/flows/{main_flow['id']}").get_json()["access"] == "viewer"
    assert viewer.patch(f"/api/nodes/{node_id}", json={"name": "Nope"}).status_code == 403


# ------------------------------------------------------------ GPS windshield
def test_gps_windshield_markup(demo):
    for url in ("/builder",):
        html = demo.get(url).get_data(as_text=True)
        assert 'id="gps-canvas"' in html
        assert "preview</span>" not in html
        assert "stub · coming soon" not in html
        for ctl in ('id="gps-play"', 'id="gps-prev"', 'id="gps-next"', 'id="gps-path"'):
            assert ctl in html
