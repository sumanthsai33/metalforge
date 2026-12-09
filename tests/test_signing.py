"""Signing meets verifying (decision 010): what a caller sends is what the API checks."""

import base64
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime

import botocore.auth
import pytest
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import ReadOnlyCredentials
from fastapi.testclient import TestClient

from app.access import Access
from app.auth import SCHEME, AuthError, IamVerifier, Principal
from app.main import create_app
from app.repository import InMemoryServerRepository
from app.signing import authorization_header, main, sign

AUDIENCE = "metalforge-inventory-api"
REGION = "ap-south-1"
ACCOUNT = "123456789012"
CREDS = ReadOnlyCredentials("AKIAEXAMPLEKEY", "example-secret-key", "example-session-token")
AGENT_ARN = f"arn:aws:sts::{ACCOUNT}:assumed-role/metalforge-iam-agent/i-0abc123"
Fetch = Callable[[str, bytes, dict[str, str]], tuple[int, bytes]]


def answer(arn: str) -> bytes:
    return (
        '<GetCallerIdentityResponse xmlns="https://sts.amazonaws.com/doc/2011-06-15/">'
        f"<GetCallerIdentityResult><Arn>{arn}</Arn><UserId>X</UserId>"
        f"<Account>{ACCOUNT}</Account></GetCallerIdentityResult></GetCallerIdentityResponse>"
    ).encode()


def sts_that_checks_signatures(monkeypatch: pytest.MonkeyPatch, arn: str = AGENT_ARN) -> Fetch:
    """A stand-in for STS that holds the secret key, as AWS does, and recomputes the signature
    over exactly the request it receives. A header the verifier dropped, added or changed would
    make the signatures differ, as it would at AWS."""

    def fetch(url: str, body: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
        stamp = headers["x-amz-date"]
        unsigned = {
            k: v
            for k, v in headers.items()
            if k not in ("authorization", "x-amz-security-token", "x-amz-date")
        }
        request = AWSRequest(method="POST", url=url, data=body.decode(), headers=unsigned)
        signed_at = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        with monkeypatch.context() as patch:
            patch.setattr(botocore.auth, "get_current_datetime", lambda: signed_at)
            SigV4Auth(CREDS, "sts", REGION).add_auth(request)
        if request.headers["Authorization"] == headers["authorization"]:
            return 200, answer(arn)
        return 403, b"SignatureDoesNotMatch"

    return fetch


def verifier(fetch: Fetch, regions: tuple[str, ...] = (REGION,)) -> IamVerifier:
    urls = frozenset(f"https://sts.{region}.amazonaws.com/" for region in regions)
    return IamVerifier(AUDIENCE, urls, fetch=fetch)


def decode(token: str) -> dict[str, object]:
    return json.loads(base64.b64decode(token))


def encode(document: dict[str, object]) -> str:
    return base64.b64encode(json.dumps(document).encode()).decode()


def test_a_signed_token_passes_the_real_verifier(monkeypatch: pytest.MonkeyPatch) -> None:
    token = sign(CREDS, REGION, AUDIENCE)

    principal = verifier(sts_that_checks_signatures(monkeypatch)).verify(token)

    assert principal == Principal(ACCOUNT, "metalforge-iam-agent", "i-0abc123")


def test_the_signature_covers_exactly_the_headers_the_verifier_requires() -> None:
    headers = decode(sign(CREDS, REGION, AUDIENCE))["headers"]

    signed = re.search(r"SignedHeaders=([^,]+)", headers["Authorization"]).group(1)  # type: ignore[index, union-attr]

    assert signed == "content-type;host;x-amz-date;x-amz-security-token;x-metalforge-audience"


def test_tampering_with_a_signed_header_breaks_the_signature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Proves the signature check above is real: change one signed header and STS says no.
    document = decode(sign(CREDS, REGION, AUDIENCE))
    document["headers"]["Content-Type"] = "text/plain"  # type: ignore[index]

    with pytest.raises(AuthError):
        verifier(sts_that_checks_signatures(monkeypatch)).verify(encode(document))


def test_a_token_signed_for_another_audience_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    token = sign(CREDS, REGION, "some-other-service")

    with pytest.raises(AuthError):
        verifier(sts_that_checks_signatures(monkeypatch)).verify(token)


def test_a_token_signed_for_a_region_we_did_not_allow_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = sign(CREDS, "us-east-1", AUDIENCE)

    with pytest.raises(AuthError):
        verifier(sts_that_checks_signatures(monkeypatch)).verify(token)


# The command line.


@pytest.fixture
def aws_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("AWS_PROFILE", "AWS_DEFAULT_REGION", "AWS_REGION", "METALFORGE_AWS_REGION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("METALFORGE_AUTH_AUDIENCE", raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", "/dev/null")
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", "/dev/null")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")  # never wait on a metadata service


def test_the_command_prints_a_header_the_verifier_accepts(
    aws_env: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", CREDS.access_key)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", CREDS.secret_key)
    monkeypatch.setenv("AWS_SESSION_TOKEN", CREDS.token)

    main(["--region", REGION, "--audience", AUDIENCE])

    header = capsys.readouterr().out.strip()
    assert header.startswith(f"{SCHEME} ")
    assert verifier(sts_that_checks_signatures(monkeypatch)).verify(header.split(" ", 1)[1]).role


def test_the_command_will_not_guess_a_region_or_an_audience(aws_env: None) -> None:
    with pytest.raises(SystemExit) as no_region:
        main(["--audience", AUDIENCE])
    with pytest.raises(SystemExit) as no_audience:
        main(["--region", REGION])

    assert no_region.value.code == no_audience.value.code == 2


def test_no_credentials_is_a_clear_error_not_a_traceback(aws_env: None) -> None:
    with pytest.raises(SystemExit, match="no AWS credentials"):
        authorization_header(REGION, AUDIENCE)


# The whole path: signed by the caller, verified, authorised, served.


def test_signing_verifying_authorising_and_serving_work_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    roles = {f"{ACCOUNT}/metalforge-iam-agent": "read"}
    access = Access(verifier(sts_that_checks_signatures(monkeypatch)), roles)  # type: ignore[arg-type]
    client = TestClient(create_app(InMemoryServerRepository(), access))
    good = {"Authorization": f"{SCHEME} {sign(CREDS, REGION, AUDIENCE)}"}

    assert client.get("/servers", headers=good).status_code == 200  # the read role reads
    assert (
        client.post("/servers", json={"name": "n1"}, headers=good).status_code == 403
    )  # not writes
    assert client.get("/servers").status_code == 401  # no header

    other = ReadOnlyCredentials("AKIAOTHER", "wrong-key", "tok")
    forged = {"Authorization": f"{SCHEME} {sign(other, REGION, AUDIENCE)}"}
    assert (
        client.get("/servers", headers=forged).status_code == 401
    )  # signed with someone else's key
