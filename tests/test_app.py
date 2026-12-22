"""End-to-end tests for the DataFlow API and pages."""
from dataflow.models import TelemetryEvent
from dataflow.seed import DEMO_EMAIL, DEMO_PASSWORD


# ------------------------------------------------------------------- pages
def test_health(client):
    assert client.get("/healthz").get_json()["status"] == "ok"


def test_index_requires_login(client):
    res = client.get("/")
    assert res.status_code == 302 and "/login" in res.headers["Location"]


def test_login_page_shows_github_setup_hint(client):
    html = client.get("/login").get_data(as_text=True)
    assert "GITHUB_CLIENT_ID" in html
    assert "entry id" not in html.lower()


def test_github_route_redirects_when_not_configured(client):
    res = client.get("/auth/github")
    assert res.status_code == 302 and "/login" in res.headers["Location"]


# -------------------------------------------------------------------- auth
def test_demo_login(client):
    res = client.post("/login", json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD})
    assert res.status_code == 200
    assert client.get("/api/auth/me").get_json()["user"]["email"] == DEMO_EMAIL
    assert client.get("/").status_code == 200


def test_bad_login(client):
    assert client.post("/login", json={"email": DEMO_EMAIL, "password": "wrong"}).status_code == 401


def test_register_login_logout(client):
    res = client.post("/register", json={"email": "New@Example.com", "password": "password123", "name": "New"})
    assert res.status_code == 201
    assert client.get("/api/auth/me").get_json()["user"]["email"] == "new@example.com"
    client.post("/logout", json={})
    assert client.get("/api/auth/me").status_code == 401
    assert client.post("/login", json={"email": "new@example.com", "password": "password123"}).status_code == 200


def test_register_validation(client):
    assert client.post("/register", json={"email": "bad", "password": "password123"}).status_code == 400
    assert client.post("/register", json={"email": "a@b.com", "password": "short"}).status_code == 400
    client.post("/register", json={"email": "a@b.com", "password": "password123"})
    client.post("/logout", json={})
    assert client.post("/register", json={"email": "a@b.com", "password": "password123"}).status_code == 400


def test_api_requires_auth(client):
    assert client.get("/api/flows").status_code == 401


def test_users_cannot_see_others_flows(client, main_flow):
    flow_id = main_flow["id"]
    other = client.application.test_client()
    other.post("/register", json={"email": "other@example.com", "password": "password123"})
    assert other.get("/api/flows").get_json() == []
    assert other.get(f"/api/flows/{flow_id}").status_code == 404


# -------------------------------------------------------------- seed data
def test_seed_flow(main_flow):
    names = [n["name"] for n in main_flow["nodes"]]
    for expected in ["Portfolio Ops", "Order Management", "Investments Warehouse", "Fund Accounting", "Custodian Bank",
                     "Market Data Feed", "Risk Analytics", "Compliance Archive", "Investor Portal"]:
        assert expected in names
    types = {n["system_type"] for n in main_flow["nodes"]}
    assert types == {"source", "vendor", "warehouse", "downstream"}
    narrations = {n["name"]: n["narration"] for n in main_flow["nodes"]}
    assert narrations["Portfolio Ops"] == "Investment order is getting booked"
    assert narrations["Custodian Bank"] == "Now entering Custodian Bank"
    assert any(e["name"] == "Daily pull" for e in main_flow["edges"])
    assert any(e["name"] == "Account returned" for e in main_flow["edges"])
    assert main_flow["paths"][0]["name"] == "Order booking to custodian settlement"
    assert len(main_flow["paths"][0]["node_ids"]) == 5
    assert len(main_flow["subflows"]) == 2


# ------------------------------------------------------------- flow CRUD
def test_flow_crud(demo):
    res = demo.post("/api/flows", json={"name": "Payments", "description": "desc"})
    assert res.status_code == 201
    fid = res.get_json()["id"]
    assert demo.get(f"/api/flows/{fid}").get_json()["name"] == "Payments"
    assert demo.patch(f"/api/flows/{fid}", json={"name": "Payments v2"}).get_json()["name"] == "Payments v2"
    assert demo.post("/api/flows", json={"name": ""}).status_code == 400
    assert demo.delete(f"/api/flows/{fid}").status_code == 200
    assert demo.get(f"/api/flows/{fid}").status_code == 404


# ------------------------------------------------------------- node CRUD
def test_node_crud_and_positions(demo):
    fid = demo.post("/api/flows", json={"name": "F"}).get_json()["id"]
    res = demo.post(f"/api/flows/{fid}/nodes", json={
        "name": "A", "system_type": "vendor", "owner": "Kim", "narration": "Hello", "x": 10, "y": 20})
    assert res.status_code == 201
    node = res.get_json()
    assert node["owner"] == "Kim" and node["narration"] == "Hello"
    # custom group names are allowed (groups are no longer limited to the standard four)
    custom = demo.post(f"/api/flows/{fid}/nodes", json={"name": "B", "system_type": "Reporting"})
    assert custom.status_code == 201 and custom.get_json()["system_type"] == "Reporting"
    assert demo.post(f"/api/flows/{fid}/nodes", json={"system_type": "source"}).status_code == 400

    upd = demo.patch(f"/api/nodes/{node['id']}", json={"name": "A2", "system_type": "warehouse", "owner": "Lee"}).get_json()
    assert (upd["name"], upd["system_type"], upd["owner"]) == ("A2", "warehouse", "Lee")

    demo.patch(f"/api/nodes/{node['id']}", json={"x": 123.5, "y": 77})
    got = demo.get(f"/api/nodes/{node['id']}").get_json()
    assert (got["x"], got["y"]) == (123.5, 77)

    n2 = demo.post(f"/api/flows/{fid}/nodes", json={"name": "C"}).get_json()
    demo.put(f"/api/flows/{fid}/positions", json={"positions": [{"id": n2["id"], "x": 5, "y": 6}]})
    assert demo.get(f"/api/nodes/{n2['id']}").get_json()["x"] == 5

    assert demo.delete(f"/api/nodes/{node['id']}").status_code == 200
    assert demo.get(f"/api/nodes/{node['id']}").status_code == 404


# ------------------------------------------------------------- edge CRUD
def test_edge_crud(demo):
    fid = demo.post("/api/flows", json={"name": "F"}).get_json()["id"]
    a = demo.post(f"/api/flows/{fid}/nodes", json={"name": "A"}).get_json()["id"]
    b = demo.post(f"/api/flows/{fid}/nodes", json={"name": "B", "system_type": "downstream"}).get_json()["id"]
    res = demo.post(f"/api/flows/{fid}/edges", json={"source_id": a, "target_id": b, "name": "feeds", "owner": "Kim"})
    assert res.status_code == 201
    eid = res.get_json()["id"]
    assert demo.post(f"/api/flows/{fid}/edges", json={"source_id": a, "target_id": a}).status_code == 400
    assert demo.post(f"/api/flows/{fid}/edges", json={"source_id": a, "target_id": 99999}).status_code == 400
    upd = demo.patch(f"/api/edges/{eid}", json={"name": "feeds daily", "owner": "Lee"}).get_json()
    assert upd["name"] == "feeds daily" and upd["owner"] == "Lee"
    # deleting a node removes incident edges
    demo.delete(f"/api/nodes/{b}")
    assert demo.get(f"/api/flows/{fid}").get_json()["edges"] == []

    c = demo.post(f"/api/flows/{fid}/nodes", json={"name": "C"}).get_json()["id"]
    e2 = demo.post(f"/api/flows/{fid}/edges", json={"source_id": a, "target_id": c}).get_json()["id"]
    assert demo.delete(f"/api/edges/{e2}").status_code == 200


# ------------------------------------------------- sub-flows & assignment
def test_subflow_drilldown(demo, main_flow):
    trading = next(n for n in main_flow["nodes"] if n["name"] == "Order Management")
    assert trading["subflow_id"] is not None
    sub = demo.get(f"/api/nodes/{trading['id']}/subflow").get_json()
    assert sub["id"] == trading["subflow_id"]
    assert [b["name"] for b in sub["breadcrumbs"]] == ["Investments DataFlow", "Order Management (internal)"]
    assert sub["parent_node_id"] == trading["id"]
    assert all(n["owner"] for n in sub["nodes"])  # owners assigned in sub-flow

    # Node without a sub-flow: create one, then opening returns the same one
    portal = next(n for n in main_flow["nodes"] if n["name"] == "Investor Portal")
    assert portal["subflow_id"] is None
    assert demo.get(f"/api/nodes/{portal['id']}/subflow").status_code == 404
    created = demo.post(f"/api/nodes/{portal['id']}/subflow", json={})
    assert created.status_code == 201
    again = demo.post(f"/api/nodes/{portal['id']}/subflow", json={})
    assert again.status_code == 200 and again.get_json()["id"] == created.get_json()["id"]
    parent = demo.get(f"/api/flows/{main_flow['id']}").get_json()
    assert len(parent["subflows"]) == 3


def test_create_subflow_via_flows_endpoint(demo, main_flow):
    res = demo.post("/api/flows", json={"name": "Child", "parent_flow_id": main_flow["id"]})
    assert res.status_code == 201
    assert res.get_json()["parent_flow_id"] == main_flow["id"]


def test_owner_assignment_and_filter(demo, main_flow):
    risk = next(n for n in main_flow["nodes"] if n["name"] == "Risk Analytics")
    demo.patch(f"/api/nodes/{risk['id']}", json={"owner": "New Owner"})
    assert demo.get(f"/api/nodes/{risk['id']}").get_json()["owner"] == "New Owner"
    edge = main_flow["edges"][0]
    demo.patch(f"/api/edges/{edge['id']}", json={"owner": "Edge Owner"})

    filtered = demo.get(f"/api/flows/{main_flow['id']}?owner=Lena (Data Eng)").get_json()
    names = {n["name"] for n in filtered["nodes"]}
    assert "Investments Warehouse" in names
    assert "Custodian Bank" not in names


# ------------------------------------------------------ saved paths
def test_saved_path_highlight_data(demo, main_flow):
    p = main_flow["paths"][0]
    got = demo.get(f"/api/paths/{p['id']}").get_json()
    names = {n["id"]: n["name"] for n in main_flow["nodes"]}
    assert [names[i] for i in got["node_ids"]] == [
        "Portfolio Ops", "Order Management", "Investments Warehouse", "Fund Accounting", "Custodian Bank"]
    assert len(got["edge_ids"]) == 4


def test_create_custom_path_from_nodes(demo, main_flow):
    by_name = {n["name"]: n["id"] for n in main_flow["nodes"]}
    res = demo.post(f"/api/flows/{main_flow['id']}/paths", json={
        "name": "Market data to risk",
        "node_ids": [by_name["Market Data Feed"], by_name["Risk Analytics"]]})
    assert res.status_code == 201
    p = res.get_json()
    assert len(p["edge_ids"]) == 1
    paths = demo.get(f"/api/flows/{main_flow['id']}/paths").get_json()
    assert len(paths) == 2
    upd = demo.patch(f"/api/paths/{p['id']}", json={"name": "Renamed"}).get_json()
    assert upd["name"] == "Renamed"
    assert demo.delete(f"/api/paths/{p['id']}").status_code == 200


def test_create_path_routes_through_intermediate_nodes(demo, main_flow):
    by_name = {n["name"]: n["id"] for n in main_flow["nodes"]}
    res = demo.post(f"/api/flows/{main_flow['id']}/paths", json={
        "name": "Ops to Custodian Bank", "node_ids": [by_name["Portfolio Ops"], by_name["Custodian Bank"]]})
    assert res.status_code == 201
    assert len(res.get_json()["edge_ids"]) == 4


def test_create_path_from_edges(demo, main_flow):
    p = main_flow["paths"][0]
    res = demo.post(f"/api/flows/{main_flow['id']}/paths", json={"name": "From edges", "edge_ids": p["edge_ids"]})
    assert res.status_code == 201
    assert res.get_json()["node_ids"] == p["node_ids"]


def test_path_validation(demo, main_flow):
    fid = main_flow["id"]
    assert demo.post(f"/api/flows/{fid}/paths", json={"name": "", "node_ids": [1, 2]}).status_code == 400
    assert demo.post(f"/api/flows/{fid}/paths", json={"name": "x", "node_ids": [1]}).status_code == 400
    assert demo.post(f"/api/flows/{fid}/paths", json={"name": "x", "node_ids": [1, 99999]}).status_code == 400


def test_auto_route(demo, main_flow):
    by_name = {n["name"]: n["id"] for n in main_flow["nodes"]}
    res = demo.get(f"/api/flows/{main_flow['id']}/route?from={by_name['Portfolio Ops']}&to={by_name['Custodian Bank']}")
    assert res.status_code == 200
    assert len(res.get_json()["node_ids"]) == 5


def test_deleting_node_prunes_paths(demo, main_flow):
    custodian = next(n for n in main_flow["nodes"] if n["name"] == "Custodian Bank")
    demo.delete(f"/api/nodes/{custodian['id']}")
    assert demo.get(f"/api/flows/{main_flow['id']}/paths").get_json() == []


# ------------------------------------------------------------- telemetry
def test_telemetry_disabled_by_default(demo, app):
    status = demo.get("/api/telemetry/status").get_json()
    assert status["enabled"] is False and status["consent"] == "unset"
    assert demo.post("/api/telemetry/ping", json={}).get_json()["sent"] is False


def test_telemetry_opt_in_banner(demo, app):
    res = demo.post("/api/telemetry/consent", json={"granted": True}).get_json()
    assert res["enabled"] is True and res["ping_sent"] is True
    events = app.test_client().get("/api/telemetry").get_json()["events"]
    assert len(events) == 1
    ev = events[0]
    assert set(ev) == {"event", "app_version", "install_id", "received_at"}
    assert ev["event"] == "first_run" and len(ev["install_id"]) == 32
    # opting out afterwards disables telemetry
    assert demo.post("/api/telemetry/consent", json={"granted": False}).get_json()["enabled"] is False
    assert demo.post("/api/telemetry/ping", json={}).get_json()["sent"] is False


def test_telemetry_env_opt_in(tmp_path):
    from dataflow import create_app
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 't.db'}",
                      "DATAFLOW_TELEMETRY": True, "DATAFLOW_TELEMETRY_ENDPOINT": "/api/telemetry"})
    with app.app_context():
        events = TelemetryEvent.query.all()
        assert [e.event for e in events] == ["first_run"]


def test_telemetry_endpoint_drops_extra_fields(client, app):
    res = client.post("/api/telemetry", json={"event": "x", "app_version": "0.1.0",
                                              "install_id": "abc", "email": "pii@example.com"})
    assert res.status_code == 201
    stored = client.get("/api/telemetry").get_json()["events"][-1]
    assert "email" not in stored
    assert client.post("/api/telemetry", json={}).status_code == 400


# ---------------------------------------------------------- HTML export
def test_export_html_interactive(demo, main_flow):
    res = demo.get(f"/api/flows/{main_flow['id']}/export/html")
    assert res.status_code == 200
    assert res.mimetype == "text/html"
    body = res.get_data(as_text=True)
    assert "TODO" not in body and "stub" not in body.lower()
    assert "window.DATAFLOW_EXPORT" in body
    assert "Custodian Bank" in body
    assert "<svg id=" + chr(34) + "canvas" + chr(34) in body
    assert 'src="/static' not in body and '<link rel="stylesheet"' not in body
    assert "{{ " not in body
    dl = demo.get(f"/api/flows/{main_flow['id']}/export/html?download=1")
    assert "attachment" in dl.headers["Content-Disposition"]
    assert dl.headers["Content-Disposition"].endswith('.html"')


def test_export_includes_subflows(demo, main_flow):
    body = demo.get(f"/api/flows/{main_flow['id']}/export/html").get_data(as_text=True)
    import json, re
    m = re.search(r"window\.DATAFLOW_EXPORT = (\{.*?\});</script>", body, re.S)
    data = json.loads(m.group(1).replace("<\\/", "</"))
    assert str(main_flow["id"]) == str(data["root_id"])
    names = {f["name"] for f in data["flows"].values()}
    assert "Investments DataFlow" in names and len(names) >= 2  # sub-flows embedded for drill-down


def test_export_allowed_for_viewer_and_view_mode(app, demo, main_flow):
    fid = main_flow["id"]
    assert demo.get(f"/api/flows/{fid}/export/html", headers={"X-DataFlow-Mode": "view"}).status_code == 200
    demo.post(f"/api/shares/flow/{fid}/invites", json={"email": "vx@example.com", "role": "viewer"})
    viewer = app.test_client()
    viewer.post("/register", json={"email": "vx@example.com", "password": "password123", "name": "V"})
    viewer.post("/login", json={"email": "vx@example.com", "password": "password123"})
    assert viewer.get(f"/api/flows/{fid}/export/html").status_code == 200
    stranger = app.test_client()
    stranger.post("/register", json={"email": "sx@example.com", "password": "password123", "name": "S"})
    stranger.post("/login", json={"email": "sx@example.com", "password": "password123"})
    assert stranger.get(f"/api/flows/{fid}/export/html").status_code == 404
    assert app.test_client().get(f"/api/flows/{fid}/export/html").status_code == 401


def test_gps_view_markup_present(demo):
    html = demo.get("/builder").get_data(as_text=True)
    assert "gps-view" in html and "gps-canvas" in html
