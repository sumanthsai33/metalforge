"""A server may change only its own record (decision 011). Runs on both stores."""

import pytest
from fastapi.testclient import TestClient

from app.access import SCHEME, Access, Scope
from app.auth import AuthError, Principal
from app.main import create_app
from app.repository import ServerRepository

ACCOUNT = "123456789012"
NODE_A, NODE_B = "i-0a1b2c3d4e5f60001", "i-0a1b2c3d4e5f60002"
NODE_ROLE = f"{ACCOUNT}/metalforge-iam-node"
ROLES: dict[str, Scope] = {
    NODE_ROLE: "self",
    f"{ACCOUNT}/metalforge-iam-controller": "write",
    f"{ACCOUNT}/metalforge-iam-agent": "read",
}


class FakeVerifier:
    CALLERS = {
        "a": Principal(ACCOUNT, "metalforge-iam-node", NODE_A),
        "b": Principal(ACCOUNT, "metalforge-iam-node", NODE_B),
        "human": Principal(ACCOUNT, "metalforge-iam-node", "alice@example.com"),  # not an instance
        "writer": Principal(ACCOUNT, "metalforge-iam-controller", "s1"),
        "reader": Principal(ACCOUNT, "metalforge-iam-agent", "s2"),
    }

    def verify(self, token: str) -> Principal:
        if token not in self.CALLERS:
            raise AuthError("bad signature")
        return self.CALLERS[token]


@pytest.fixture
def client(repo: ServerRepository) -> TestClient:
    return TestClient(create_app(repo, Access(FakeVerifier(), ROLES)))


def as_(token: str) -> dict[str, str]:
    return {"Authorization": f"{SCHEME} {token}"}


def register(client: TestClient, token: str, name: str, **extra: object) -> int:
    return client.post(
        "/servers", json={"name": name, "cores": 2, **extra}, headers=as_(token)
    ).status_code


def test_a_server_registers_itself_and_the_id_comes_from_its_identity(client: TestClient) -> None:
    assert register(client, "a", "node-a") == 201

    record = client.get("/servers/node-a", headers=as_("reader")).json()
    assert record["instance_id"] == NODE_A


def test_a_server_cannot_register_a_record_for_another_instance(client: TestClient) -> None:
    assert register(client, "a", "node-x", instance_id=NODE_B) == 403
    assert client.get("/servers/node-x", headers=as_("reader")).status_code == 404


def test_naming_its_own_id_in_the_body_is_fine(client: TestClient) -> None:
    assert register(client, "a", "node-a", instance_id=NODE_A) == 201


def test_a_server_can_read_update_and_delete_its_own_record(client: TestClient) -> None:
    register(client, "a", "node-a")

    assert client.get("/servers/node-a", headers=as_("a")).status_code == 200
    changed = client.patch("/servers/node-a", json={"status": "deployed"}, headers=as_("a"))
    assert changed.json()["status"] == "deployed"
    assert client.delete("/servers/node-a", headers=as_("a")).status_code == 204
    assert client.get("/servers/node-a", headers=as_("reader")).status_code == 404


@pytest.mark.parametrize(
    "method, body", [("get", None), ("patch", {"status": "retired"}), ("delete", None)]
)
def test_a_server_cannot_touch_another_servers_record(
    client: TestClient, method: str, body: object
) -> None:
    register(client, "a", "node-a")

    response = getattr(client, method)(
        "/servers/node-a", **({"json": body} if body else {}), headers=as_("b")
    )

    assert response.status_code == 403
    untouched = client.get("/servers/node-a", headers=as_("writer")).json()
    assert untouched["status"] == "new"  # and the record is still there


def test_a_server_cannot_touch_a_record_that_has_no_owner(client: TestClient) -> None:
    client.post("/servers", json={"name": "legacy"}, headers=as_("writer"))

    assert client.patch("/servers/legacy", json={"cores": 1}, headers=as_("a")).status_code == 403
    assert client.delete("/servers/legacy", headers=as_("a")).status_code == 403


def test_an_unknown_name_is_404_for_a_server(client: TestClient) -> None:
    assert client.patch("/servers/nope", json={"cores": 1}, headers=as_("a")).status_code == 404
    assert client.delete("/servers/nope", headers=as_("a")).status_code == 404


def test_a_server_cannot_list_the_fleet(client: TestClient) -> None:
    assert client.get("/servers", headers=as_("a")).status_code == 403


def test_an_empty_patch_still_checks_ownership(client: TestClient) -> None:
    register(client, "a", "node-a")

    assert client.patch("/servers/node-a", json={}, headers=as_("b")).status_code == 403


def test_a_server_cannot_change_its_instance_id(client: TestClient) -> None:
    register(client, "a", "node-a")

    response = client.patch("/servers/node-a", json={"instance_id": NODE_B}, headers=as_("a"))

    assert response.status_code == 422  # the field is not updatable at all


def test_an_instance_cannot_register_twice(client: TestClient) -> None:
    assert register(client, "a", "node-a") == 201

    assert register(client, "a", "node-other") == 409


def test_a_self_role_whose_session_is_not_an_instance_gets_nothing(client: TestClient) -> None:
    # A person who assumed the node role has a session name that is not an instance ID.
    assert register(client, "human", "node-h") == 403


def test_read_and_write_roles_are_unchanged(client: TestClient) -> None:
    assert register(client, "writer", "node-w", instance_id=NODE_A) == 201
    assert (
        client.patch("/servers/node-w", json={"cores": 8}, headers=as_("writer")).status_code == 200
    )
    assert (
        client.patch("/servers/node-w", json={"cores": 1}, headers=as_("reader")).status_code == 403
    )
    assert client.get("/servers", headers=as_("reader")).status_code == 200
