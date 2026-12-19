import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dataflow import create_app  # noqa: E402
from dataflow.seed import DEMO_EMAIL, DEMO_PASSWORD  # noqa: E402


@pytest.fixture()
def app(tmp_path):
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}",
        "SECRET_KEY": "test",
        "DATAFLOW_TELEMETRY": False,
        "DATAFLOW_TELEMETRY_ENDPOINT": "/api/telemetry",
        "GITHUB_CLIENT_ID": "",
        "GITHUB_CLIENT_SECRET": "",
        "AUTO_SEED": True,
    })
    yield app


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def demo(client):
    res = client.post("/login", json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD})
    assert res.status_code == 200
    return client


@pytest.fixture()
def main_flow(demo):
    flows = demo.get("/api/flows").get_json()
    flow_id = next(f["id"] for f in flows if f["name"] == "Derivatives Trade Lifecycle")
    return demo.get(f"/api/flows/{flow_id}").get_json()
