"""Tests for swimlanes, Visio (.vsdx) import and AI/Text flow generation."""
import io
import json
import os
import sqlite3

import pytest

from dataflow import importers

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SAMPLE_VSDX = os.path.join(ROOT, "docs", "sample_investments_flow.vsdx")


# ------------------------------------------------------------------ swimlanes
def test_seeded_swimlanes(main_flow):
    lanes = {n["name"]: n["swimlane"] for n in main_flow["nodes"]}
    assert lanes["Portfolio Ops"] == "Front Office"
    assert lanes["Order Management"] == "Front Office"
    assert lanes["Investments Warehouse"] == "Data Platform"
    assert lanes["Market Data Feed"] == "Data Platform"
    assert lanes["Fund Accounting"] == "Finance & Risk"
    assert lanes["Risk Analytics"] == "Finance & Risk"
    assert lanes["Compliance Archive"] == "Finance & Risk"
    assert lanes["Custodian Bank"] == "External / Client"
    assert lanes["Investor Portal"] == "External / Client"
    assert main_flow["swimlanes"] == ["Data Platform", "External / Client", "Finance & Risk", "Front Office"]


def test_swimlane_crud(demo):
    fid = demo.post("/api/flows", json={"name": "Lanes"}).get_json()["id"]
    node = demo.post("/api/flows/" + str(fid) + "/nodes",
                     json={"name": "A", "swimlane": "Front Office"}).get_json()
    assert node["swimlane"] == "Front Office"
    nid = node["id"]
    assert demo.get("/api/nodes/" + str(nid)).get_json()["swimlane"] == "Front Office"
    upd = demo.patch("/api/nodes/" + str(nid), json={"swimlane": "Finance & Risk"}).get_json()
    assert upd["swimlane"] == "Finance & Risk"
    # updating other fields leaves the swimlane alone
    assert demo.patch("/api/nodes/" + str(nid), json={"name": "A2"}).get_json()["swimlane"] == "Finance & Risk"
    assert demo.patch("/api/nodes/" + str(nid), json={"swimlane": ""}).get_json()["swimlane"] == ""
    flow = demo.get("/api/flows/" + str(fid)).get_json()
    assert flow["nodes"][0]["swimlane"] == ""


def test_swimlane_migration_adds_column(tmp_path):
    """An existing SQLite DB created before swimlanes gets the column added on startup."""
    from dataflow import create_app
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE nodes (id INTEGER PRIMARY KEY, flow_id INTEGER NOT NULL, name VARCHAR(200) NOT NULL, "
                "system_type VARCHAR(20) NOT NULL, description TEXT, narration VARCHAR(300), owner VARCHAR(120), "
                "x FLOAT, y FLOAT)")
    con.commit()
    con.close()
    create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///" + str(path), "AUTO_SEED": False})
    cols = {row[1] for row in sqlite3.connect(path).execute("PRAGMA table_info(nodes)")}
    assert "swimlane" in cols


def test_swimlane_ui_present(demo):
    html = demo.get("/builder").get_data(as_text=True)
    assert 'id="btn-swimlanes"' in html
    assert 'id="btn-import"' in html and 'id="import-backdrop"' in html


# ---------------------------------------------------------------- vsdx import
def test_sample_vsdx_exists_and_is_zip():
    import zipfile
    assert os.path.exists(SAMPLE_VSDX)
    with zipfile.ZipFile(SAMPLE_VSDX) as zf:
        names = zf.namelist()
    assert "visio/pages/page1.xml" in names and "[Content_Types].xml" in names


def test_parse_sample_vsdx():
    spec = importers.parse_vsdx(open(SAMPLE_VSDX, "rb").read())
    names = {n["name"] for n in spec["nodes"]}
    assert names == {"Portfolio Ops", "Order Management", "Investments Warehouse", "Fund Accounting",
                     "Custodian Bank", "Market Data Feed", "Risk Analytics", "Compliance Archive",
                     "Investor Portal"}
    assert len(spec["edges"]) == 12
    lanes = {n["name"]: n["swimlane"] for n in spec["nodes"]}
    assert lanes["Portfolio Ops"] == "Front Office"
    assert lanes["Investments Warehouse"] == "Data Platform"
    assert lanes["Custodian Bank"] == "External / Client"
    labels = {(e["source"], e["target"]): e["label"] for e in spec["edges"]}
    assert labels[("Order Management", "Investments Warehouse")] == "Daily pull"
    assert labels[("Fund Accounting", "Custodian Bank")] == "Account returned"
    assert spec["paths"] and len(spec["paths"][0]["nodes"]) >= 5


def test_import_vsdx_endpoint(demo):
    with open(SAMPLE_VSDX, "rb") as f:
        res = demo.post("/api/flows/import/vsdx",
                        data={"file": (io.BytesIO(f.read()), "sample_investments_flow.vsdx"),
                              "name": "Imported Investments"},
                        content_type="multipart/form-data")
    assert res.status_code == 201
    flow = res.get_json()
    assert flow["name"] == "Imported Investments"
    assert flow["generator"] == "vsdx"
    assert len(flow["nodes"]) == 9 and len(flow["edges"]) == 12
    assert all(n["swimlane"] for n in flow["nodes"])
    assert flow["paths"], "a main path should be auto-detected"
    # saved in DB
    again = demo.get("/api/flows/%d" % flow["id"]).get_json()
    assert len(again["nodes"]) == 9


def test_import_vsdx_errors(demo):
    assert demo.post("/api/flows/import/vsdx", data={}, content_type="multipart/form-data").status_code == 400
    res = demo.post("/api/flows/import/vsdx", data={"file": (io.BytesIO(b"hello"), "notes.txt")},
                    content_type="multipart/form-data")
    assert res.status_code == 400
    res = demo.post("/api/flows/import/vsdx", data={"file": (io.BytesIO(b"not a zip"), "bad.vsdx")},
                    content_type="multipart/form-data")
    assert res.status_code == 400 and "error" in res.get_json()


def test_sample_vsdx_downloadable(client):
    res = client.get("/docs/sample_investments_flow.vsdx")
    assert res.status_code == 200


# ----------------------------------------------------------- text generation
@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)


def _generate(demo, prompt, **kw):
    res = demo.post("/api/flows/generate", json={"prompt": prompt, **kw})
    assert res.status_code == 201, res.get_json()
    return res.get_json()


def test_generate_arrow_notation(demo):
    flow = _generate(demo, "Portfolio Ops -> Order Management (Book order) -> "
                           "Investments Warehouse (Daily pull) -> Custodian Bank", name="Arrows")
    assert flow["generator"] == "local"
    assert flow["name"] == "Arrows"
    assert [n["name"] for n in flow["nodes"]] == ["Portfolio Ops", "Order Management",
                                                  "Investments Warehouse", "Custodian Bank"]
    assert [e["name"] for e in flow["edges"]] == ["Book order", "Daily pull", ""]
    assert flow["paths"][0]["node_ids"] == [n["id"] for n in flow["nodes"]]
    xs = [n["x"] for n in flow["nodes"]]
    assert xs == sorted(xs) and len(set(xs)) == 4  # laid out left to right


def test_generate_swimlane_prefixes(demo):
    flow = _generate(demo, "[Front Office] Portfolio Ops -> [Data Platform] Investments Warehouse\n"
                           "[Data Platform] Investments Warehouse -> [External / Client] Custodian Bank")
    lanes = {n["name"]: n["swimlane"] for n in flow["nodes"]}
    assert lanes == {"Portfolio Ops": "Front Office", "Investments Warehouse": "Data Platform",
                     "Custodian Bank": "External / Client"}
    assert len(flow["edges"]) == 2


def test_generate_natural_language(demo):
    flow = _generate(demo, "Portfolio Ops sends orders to Order Management.\n"
                           "Data flows from Order Management to Investments Warehouse.\n"
                           "Then Investments Warehouse feeds Fund Accounting.\n"
                           "Fund Accounting sends the account to Custodian Bank.")
    assert [n["name"] for n in flow["nodes"]] == ["Portfolio Ops", "Order Management",
                                                  "Investments Warehouse", "Fund Accounting", "Custodian Bank"]
    assert len(flow["edges"]) == 4
    assert len(flow["paths"][0]["node_ids"]) == 5


def test_generate_unicode_arrows_and_bullets(demo):
    flow = _generate(demo, "Order Capture → Order Validation → Booking Engine")
    assert len(flow["edges"]) == 2
    flow = _generate(demo, "- Staging Area\n- Curated Layer\n- Accounting Data Mart")
    assert len(flow["nodes"]) == 3 and len(flow["edges"]) == 2


def test_generate_requires_prompt(demo):
    assert demo.post("/api/flows/generate", json={"prompt": "  "}).status_code == 400
    assert demo.post("/api/flows/generate", json={"prompt": "???"}).status_code == 400


def test_generate_status(demo):
    assert demo.get("/api/flows/generate/status").get_json()["llm_configured"] is False


def test_generate_with_mocked_llm(demo, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_API_BASE", "http://llm.example/v1")
    monkeypatch.setenv("LLM_MODEL", "test-model")
    calls = {}
    fence = chr(96) * 3

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            content = fence + "json\n" + json.dumps({
                "nodes": [
                    {"name": "Portfolio Ops", "system_type": "source", "swimlane": "Front Office",
                     "owner": "Ops", "narration": "Investment order is getting booked"},
                    {"name": "Custodian Bank", "system_type": "downstream", "swimlane": "External / Client"},
                ],
                "edges": [{"source": "Portfolio Ops", "target": "Custodian Bank", "label": "Settlement"}],
                "paths": [{"name": "Settlement path", "nodes": ["Portfolio Ops", "Custodian Bank"]}],
            }) + "\n" + fence
            return {"choices": [{"message": {"content": content}}]}

    def fake_post(url, json=None, headers=None, timeout=None):
        calls["url"] = url
        calls["model"] = json["model"]
        calls["auth"] = headers["Authorization"]
        return FakeResponse()

    monkeypatch.setattr(importers.requests, "post", fake_post)
    flow = _generate(demo, "describe settlement", use_llm=True)
    assert flow["generator"] == "llm"
    assert calls == {"url": "http://llm.example/v1/chat/completions", "model": "test-model",
                     "auth": "Bearer test-key"}
    nodes = {n["name"]: n for n in flow["nodes"]}
    assert nodes["Portfolio Ops"]["narration"] == "Investment order is getting booked"
    assert nodes["Portfolio Ops"]["owner"] == "Ops"
    assert nodes["Custodian Bank"]["swimlane"] == "External / Client"
    assert flow["edges"][0]["name"] == "Settlement"
    assert flow["paths"][0]["name"] == "Settlement path"

    # use_llm=false skips the LLM even when configured
    flow = _generate(demo, "A -> B", use_llm=False)
    assert flow["generator"] == "local"


def test_generate_llm_failure_falls_back_to_local(demo, monkeypatch):
    import requests
    monkeypatch.setenv("LLM_API_KEY", "test-key")

    def boom(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(importers.requests, "post", boom)
    flow = _generate(demo, "Portfolio Ops -> Custodian Bank")
    assert flow["generator"] == "local-fallback"
    assert len(flow["nodes"]) == 2


def test_import_endpoints_require_login(client):
    assert client.post("/api/flows/generate", json={"prompt": "A -> B"}).status_code == 401
    assert client.post("/api/flows/import/vsdx").status_code == 401
