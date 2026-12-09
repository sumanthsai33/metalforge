import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.logs import JsonFormatter

# The `client` fixture (tests/conftest.py) runs each test once per store: memory and postgres.


def test_create_applies_defaults(client: TestClient) -> None:
    response = client.post("/servers", json={"name": "node-01"})
    assert response.status_code == 201
    assert response.json() == {
        "name": "node-01",
        "role": "unassigned",
        "power": "unknown",
        "status": "new",
        "cores": 0,
        "memory_gib": 0,
        "storage_gb": 0,
        "instance_id": None,
    }


def test_duplicate_is_409_and_keeps_original(client: TestClient) -> None:
    client.post("/servers", json={"name": "node-01", "cores": 4})
    response = client.post("/servers", json={"name": "node-01", "cores": 8})
    assert response.status_code == 409
    assert client.get("/servers/node-01").json()["cores"] == 4


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": "Bad_Name"},
        {"name": "-node"},
        {"name": "a" * 64},
        {"name": "node-01", "cores": -1},
        {"name": "node-01", "power": "standby"},
        {"name": "node-01", "colour": "red"},
    ],
)
def test_create_rejects_invalid_body(client: TestClient, body: dict) -> None:
    assert client.post("/servers", json=body).status_code == 422


def test_list_is_sorted(client: TestClient) -> None:
    assert client.get("/servers").json() == []
    for name in ("node-02", "node-01"):
        client.post("/servers", json={"name": name})
    assert [s["name"] for s in client.get("/servers").json()] == ["node-01", "node-02"]


def test_patch_changes_only_sent_fields(client: TestClient) -> None:
    client.post("/servers", json={"name": "node-01", "cores": 4})
    response = client.patch("/servers/node-01", json={"power": "on"})
    assert response.status_code == 200
    stored = client.get("/servers/node-01").json()
    assert (stored["power"], stored["cores"]) == ("on", 4)


@pytest.mark.parametrize("body", [{"role": None}, {"name": "other"}, {"cores": -1}])
def test_patch_rejects_invalid_body(client: TestClient, body: dict) -> None:
    client.post("/servers", json={"name": "node-01"})
    assert client.patch("/servers/node-01", json=body).status_code == 422


def test_delete(client: TestClient) -> None:
    client.post("/servers", json={"name": "node-01"})
    response = client.delete("/servers/node-01")
    assert response.status_code == 204
    assert response.content == b""
    assert client.get("/servers/node-01").status_code == 404


@pytest.mark.parametrize("method", ["GET", "PATCH", "DELETE"])
def test_missing_server_is_404(client: TestClient, method: str) -> None:
    body = {} if method == "PATCH" else None
    assert client.request(method, "/servers/ghost", json=body).status_code == 404


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_ready_when_store_reachable(client: TestClient) -> None:
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_metrics_use_route_template(client: TestClient) -> None:
    client.get("/servers/ghost")
    text = client.get("/metrics").text
    assert 'http_requests_total{method="GET",route="/servers/{name}",status="404"} 1.0' in text
    assert "ghost" not in text


def test_log_line_is_json() -> None:
    record = logging.makeLogRecord({"msg": "request", "status_code": 200})
    entry = json.loads(JsonFormatter().format(record))
    assert (entry["message"], entry["status_code"]) == ("request", 200)
