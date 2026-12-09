"""Who may do what (decision 010). The identity check is faked; tests/test_auth.py covers it."""

import json

import pytest
from fastapi.testclient import TestClient

from app.access import SCHEME, Access, Scope, access_from_settings
from app.auth import AuthError, AuthUnavailable, IamVerifier, Principal
from app.logs import configure_logging
from app.main import create_app
from app.repository import InMemoryServerRepository
from app.settings import Settings

ACCOUNT = "123456789012"
READER = Principal(ACCOUNT, "metalforge-iam-agent", "session-1")
WRITER = Principal(ACCOUNT, "metalforge-iam-controller", "session-2")
STRANGER = Principal(ACCOUNT, "some-other-role", "session-3")
OTHER_ACCOUNT = Principal("999999999999", "metalforge-iam-controller", "session-4")
ROLES: dict[str, Scope] = {
    f"{ACCOUNT}/metalforge-iam-agent": "read",
    f"{ACCOUNT}/metalforge-iam-controller": "write",
}
BODY = {"name": "node-01", "cores": 4}


class FakeVerifier:
    """Maps a token string to a caller, or fails the way the real verifier does."""

    def __init__(self) -> None:
        self.callers = {"reader": READER, "writer": WRITER, "stranger": STRANGER}
        self.callers["other-account"] = OTHER_ACCOUNT

    def verify(self, token: str) -> Principal:
        if token == "sts-down":
            raise AuthUnavailable("STS answered 503")
        if token not in self.callers:
            raise AuthError("bad signature")
        return self.callers[token]


@pytest.fixture
def client() -> TestClient:
    app = create_app(InMemoryServerRepository(), Access(FakeVerifier(), ROLES))
    return TestClient(app)


def as_(token: str) -> dict[str, str]:
    return {"Authorization": f"{SCHEME} {token}"}


# What each protected route does for each kind of caller.
READS = [("get", "/servers", None), ("get", "/servers/node-01", None)]
WRITES = [
    ("post", "/servers", BODY),
    ("patch", "/servers/node-01", {"cores": 2}),
    ("delete", "/servers/node-01", None),
]


def call(client: TestClient, method: str, path: str, body: object, **kw: object):  # noqa: ANN201
    return getattr(client, method)(path, **({"json": body} if body else {}), **kw)


@pytest.mark.parametrize("method, path, body", READS + WRITES)
def test_no_credentials_is_401_on_every_protected_route(
    client: TestClient, method: str, path: str, body: object
) -> None:
    response = call(client, method, path, body)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == SCHEME


@pytest.mark.parametrize("header", ["Bearer reader", f"{SCHEME}", f"{SCHEME} ", "reader"])
def test_a_wrong_scheme_or_empty_token_is_401(client: TestClient, header: str) -> None:
    assert client.get("/servers", headers={"Authorization": header}).status_code == 401


def test_a_token_the_verifier_rejects_is_401_and_does_not_say_why(client: TestClient) -> None:
    response = client.get("/servers", headers=as_("forged"))

    assert response.status_code == 401
    assert "signature" not in response.text  # the reason goes to the log, not to the caller


@pytest.mark.parametrize("method, path, body", READS)
def test_a_read_role_can_read(client: TestClient, method: str, path: str, body: object) -> None:
    client.post("/servers", json=BODY, headers=as_("writer"))

    assert call(client, method, path, body, headers=as_("reader")).status_code == 200


@pytest.mark.parametrize("method, path, body", WRITES)
def test_a_read_role_cannot_change_anything(
    client: TestClient, method: str, path: str, body: object
) -> None:
    # The AI agent will hold a read role (Phase 9): the API itself must refuse to change a server.
    client.post("/servers", json=BODY, headers=as_("writer"))

    response = call(client, method, path, body, headers=as_("reader"))

    assert response.status_code == 403
    after = client.get("/servers/node-01", headers=as_("reader")).json()
    assert after["cores"] == 4  # untouched, and the server is still there


def test_a_write_role_can_do_everything_including_read(client: TestClient) -> None:
    writer = as_("writer")

    assert client.post("/servers", json=BODY, headers=writer).status_code == 201
    assert client.get("/servers", headers=writer).status_code == 200
    assert client.patch("/servers/node-01", json={"cores": 2}, headers=writer).json()["cores"] == 2
    assert client.delete("/servers/node-01", headers=writer).status_code == 204


@pytest.mark.parametrize("token", ["stranger", "other-account"])
@pytest.mark.parametrize("method, path, body", READS + WRITES)
def test_a_real_identity_that_is_not_in_the_table_gets_nothing(
    client: TestClient, token: str, method: str, path: str, body: object
) -> None:
    # "other-account" has the controller's role name in a different AWS account.
    assert call(client, method, path, body, headers=as_(token)).status_code == 403


def test_health_ready_and_metrics_need_no_credentials(client: TestClient) -> None:
    for path in ("/health", "/ready", "/metrics"):
        assert client.get(path).status_code == 200, path


def test_when_sts_is_down_requests_get_503_and_liveness_is_unaffected(client: TestClient) -> None:
    response = client.get("/servers", headers=as_("sts-down"))

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert client.get("/health").status_code == 200  # nothing restarts because STS is down


def test_the_request_log_names_the_caller(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging()
    app = create_app(InMemoryServerRepository(), Access(FakeVerifier(), ROLES))
    TestClient(app).get("/servers", headers=as_("reader"))
    TestClient(app).get("/servers")

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    requests = [line for line in lines if line.get("message") == "request"]
    assert [r["caller"] for r in requests] == ["metalforge-iam-agent/session-1", "-"]
    assert [r["status_code"] for r in requests] == [200, 401]


# Settings: the API must not be able to start open by accident.


def settings(**values: object) -> Settings:
    base = {"auth_disabled": False, "auth_audience": None, "auth_roles": {}}
    return Settings(**{**base, **values})  # type: ignore[arg-type]


def test_no_auth_settings_and_no_opt_out_refuses_to_start() -> None:
    with pytest.raises(ValueError, match="AUTH_DISABLED"):
        access_from_settings(settings())


@pytest.mark.parametrize(
    "values",
    [{"auth_audience": "metalforge-inventory-api"}, {"auth_roles": ROLES}],
    ids=["audience only", "roles only"],
)
def test_half_configured_auth_refuses_to_start(values: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        access_from_settings(settings(**values))


def test_explicitly_disabling_auth_works_and_warns(caplog: pytest.LogCaptureFixture) -> None:
    access = access_from_settings(settings(auth_disabled=True))

    assert (
        TestClient(create_app(InMemoryServerRepository(), access)).get("/servers").status_code
        == 200
    )
    assert "accepts anyone" in caplog.text


def test_disabling_auth_while_also_configuring_it_is_a_contradiction() -> None:
    with pytest.raises(ValueError, match="contradicts"):
        access_from_settings(settings(auth_disabled=True, auth_roles=ROLES))


@pytest.mark.parametrize("key", ["agent", "123/agent", "123456789012/", "abcdefghijkl/agent"])
def test_a_malformed_role_key_refuses_to_start(key: str) -> None:
    with pytest.raises(ValueError, match="role"):
        access_from_settings(settings(auth_audience="a", auth_roles={key: "read"}))


def test_a_scope_other_than_read_or_write_is_rejected_by_settings() -> None:
    with pytest.raises(ValueError):
        settings(auth_roles={f"{ACCOUNT}/agent": "admin"})


def test_a_full_configuration_builds_the_real_verifier() -> None:
    access = access_from_settings(
        settings(auth_audience="metalforge-inventory-api", auth_roles=ROLES)
    )

    assert isinstance(access._verifier, IamVerifier)  # noqa: SLF001
    assert access._roles == ROLES  # noqa: SLF001
