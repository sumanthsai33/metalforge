"""The IAM identity verifier (decision 010). STS is faked; no test reaches AWS."""

import base64
import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.auth import (
    BODY,
    AuthError,
    AuthUnavailable,
    IamVerifier,
    Principal,
    sts_fetch,
)
from app.logs import configure_logging

AUDIENCE = "metalforge-inventory-api"
URL = "https://sts.ap-south-1.amazonaws.com/"
NOW = datetime(2026, 12, 9, 10, 0, 0, tzinfo=UTC)
STAMP = "20261209T100000Z"
SIGNED = "content-type;host;x-amz-date;x-amz-security-token;x-metalforge-audience"
ARN = "arn:aws:sts::123456789012:assumed-role/metalforge-iam-instance/i-0abc123"


def answer(arn: str = ARN, account: str = "123456789012") -> bytes:
    return (
        '<GetCallerIdentityResponse xmlns="https://sts.amazonaws.com/doc/2011-06-15/">'
        f"<GetCallerIdentityResult><Arn>{arn}</Arn><UserId>AROAEXAMPLE:i-0abc123</UserId>"
        f"<Account>{account}</Account></GetCallerIdentityResult></GetCallerIdentityResponse>"
    ).encode()


def headers(**changes: str | None) -> dict[str, str]:
    base = {
        "Host": "sts.ap-south-1.amazonaws.com",
        "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
        "X-Amz-Date": STAMP,
        "X-Amz-Security-Token": "not-a-real-token",
        "X-MetalForge-Audience": AUDIENCE,
        "Authorization": (
            "AWS4-HMAC-SHA256 Credential=ASIAEXAMPLE/20261209/ap-south-1/sts/aws4_request, "
            f"SignedHeaders={SIGNED}, Signature={'0' * 64}"
        ),
    }
    for name, value in changes.items():
        key = name.replace("_", "-")
        match = next(k for k in [*base, key] if k.lower() == key.lower())
        if value is None:
            base.pop(match, None)
        else:
            base[match] = value
    return base


def token(url: str = URL, body: str = BODY, **header_changes: str | None) -> str:
    document = {"url": url, "body": body, "headers": headers(**header_changes)}
    return base64.b64encode(json.dumps(document).encode()).decode()


class FakeSts:
    def __init__(self, status: int = 200, body: bytes | None = None) -> None:
        self.status, self.body = status, answer() if body is None else body
        self.calls: list[tuple[str, bytes, dict[str, str]]] = []

    def __call__(self, url: str, body: bytes, sent: dict[str, str]) -> tuple[int, bytes]:
        self.calls.append((url, body, sent))
        return self.status, self.body


def verifier(sts: FakeSts | Callable[..., tuple[int, bytes]]) -> IamVerifier:
    return IamVerifier(
        audience=AUDIENCE,
        allowed_urls=frozenset({URL, "https://sts.amazonaws.com/"}),
        fetch=sts,
        clock=lambda: NOW.timestamp(),
    )


def test_a_valid_signature_returns_the_role_behind_it() -> None:
    sts = FakeSts()

    principal = verifier(sts).verify(token())

    assert principal == Principal("123456789012", "metalforge-iam-instance", "i-0abc123")
    assert len(sts.calls) == 1


def test_only_the_signed_headers_are_forwarded_to_sts() -> None:
    sts = FakeSts()

    verifier(sts).verify(token())

    url, body, sent = sts.calls[0]
    assert (url, body) == (URL, BODY.encode())
    assert set(sent) == {
        "content-type",
        "x-amz-date",
        "x-amz-security-token",
        "x-metalforge-audience",
        "authorization",
    }


@pytest.mark.parametrize(
    "bad, why",
    [
        (token(url="https://evil.example/"), "host outside the allowlist"),
        (token(url="http://sts.ap-south-1.amazonaws.com/"), "plain http"),
        (token(url="https://sts.us-west-2.amazonaws.com/"), "an STS region we did not allow"),
        (token(url="https://sts.ap-south-1.amazonaws.com.evil.example/"), "lookalike host"),
        (token(body="Action=AssumeRole&Version=2011-06-15"), "another STS action"),
        (token(body=BODY + "&Extra=1"), "extra body parameters"),
        (token(X_MetalForge_Audience=None), "no audience"),
        (token(X_MetalForge_Audience="another-service"), "audience for another service"),
        (token(Host="sts.amazonaws.com"), "host header differs from the URL"),
        (token(X_Evil="1"), "a header we never allow"),
        (token(Authorization="Bearer abc"), "not a SigV4 signature"),
        (
            token(Authorization=headers()["Authorization"].replace(SIGNED, "host;x-amz-date")),
            "audience not signed",
        ),
        (token(Authorization=headers()["Authorization"].replace("host;", "")), "host not signed"),
        (token(Authorization=headers()["Authorization"].replace("/sts/", "/s3/")), "signed for S3"),
        (
            token(Authorization=headers()["Authorization"].replace("20261209/", "20261208/")),
            "date mismatch",
        ),
        (token(X_Amz_Date="20261209T095800Z"), "signed 2 minutes ago: a replay"),
        (token(X_Amz_Date="20261209T100200Z"), "signed 2 minutes ahead: a skewed clock"),
        (token(X_Amz_Date="yesterday"), "not a timestamp"),
        ("not base64!!", "not base64"),
        (base64.b64encode(b"not json").decode(), "not JSON"),
        (base64.b64encode(b'["list"]').decode(), "JSON of the wrong shape"),
        (
            base64.b64encode(
                json.dumps({"url": URL, "body": BODY, "headers": {"a": 1}}).encode()
            ).decode(),
            "non-string header",
        ),
        ("A" * 9000, "oversized"),
    ],
)
def test_a_bad_token_is_rejected_before_anything_is_sent_to_sts(bad: str, why: str) -> None:
    sts = FakeSts()

    with pytest.raises(AuthError):
        verifier(sts).verify(bad)

    assert sts.calls == [], why


def test_a_rejection_is_logged_as_json_with_its_reason(capsys: pytest.CaptureFixture[str]) -> None:
    # The log line is how an operator learns why a caller got 401, so the reason must be in it.
    configure_logging()

    with pytest.raises(AuthError):
        verifier(FakeSts()).verify(token(X_Amz_Date="20261209T095800Z"))

    entry = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert entry["logger"] == "metalforge.auth"
    assert entry["reason"] == "signature is not within 60s of now"
    assert "Signature" not in json.dumps(entry)  # never log the token or its signature


def test_the_signature_window_is_inclusive_at_the_limit() -> None:
    assert verifier(FakeSts()).verify(token(X_Amz_Date="20261209T095900Z")).role


@pytest.mark.parametrize(
    "arn",
    [
        "arn:aws:iam::123456789012:user/alice",
        "arn:aws:iam::123456789012:root",
        "arn:aws:sts::123456789012:federated-user/alice",
        "arn:aws:sts::123456789012:assumed-role/only-a-role",
        "not an arn",
    ],
)
def test_only_assumed_roles_are_workloads(arn: str) -> None:
    with pytest.raises(AuthError):
        verifier(FakeSts(body=answer(arn=arn))).verify(token())


def test_an_account_that_disagrees_with_the_arn_is_rejected() -> None:
    with pytest.raises(AuthError):
        verifier(FakeSts(body=answer(account="999999999999"))).verify(token())


def test_sts_refusing_the_signature_is_a_401_not_a_503() -> None:
    with pytest.raises(AuthError):
        verifier(FakeSts(status=403)).verify(token())


@pytest.mark.parametrize("status", [500, 502, 503])
def test_sts_failing_is_unavailable_never_a_silent_allow(status: int) -> None:
    with pytest.raises(AuthUnavailable):
        verifier(FakeSts(status=status)).verify(token())


def test_an_answer_that_is_not_xml_is_unavailable() -> None:
    with pytest.raises(AuthUnavailable):
        verifier(FakeSts(body=b"<html>gateway error")).verify(token())


def test_a_network_failure_reaching_sts_is_unavailable() -> None:
    def broken(url: str, body: bytes, sent: dict[str, str]) -> tuple[int, bytes]:
        raise AuthUnavailable("STS unreachable")

    with pytest.raises(AuthUnavailable):
        verifier(broken).verify(token())


# The real `sts_fetch`, against a throwaway local server.


@contextmanager
def server(respond: Callable[[BaseHTTPRequestHandler], None]) -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("content-length", 0)))
            respond(self)

        def log_message(self, *args: object) -> None:
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}/"
    finally:
        httpd.shutdown()


def reply(
    status: int, body: bytes = b"ok", **extra: str
) -> Callable[[BaseHTTPRequestHandler], None]:
    def respond(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(status)
        for name, value in extra.items():
            handler.send_header(name, value)
        handler.send_header("content-length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    return respond


def test_sts_fetch_returns_status_and_body_for_success_and_http_errors() -> None:
    with server(reply(200, b"fine")) as url:
        assert sts_fetch(url, b"x", {}) == (200, b"fine")
    with server(reply(403, b"denied")) as url:
        assert sts_fetch(url, b"x", {}) == (403, b"denied")


def test_sts_fetch_never_follows_a_redirect() -> None:
    # A redirect would carry the signed request to a host the allowlist never approved.
    with server(reply(302, Location="http://127.0.0.1:1/elsewhere")) as url:
        assert sts_fetch(url, b"x", {})[0] == 302


def test_sts_fetch_raises_unavailable_on_timeout_and_refused_connection() -> None:
    def slow(handler: BaseHTTPRequestHandler) -> None:
        time.sleep(1)

    with server(slow) as url, pytest.raises(AuthUnavailable):
        sts_fetch(url, b"x", {}, timeout=0.2)
    with pytest.raises(AuthUnavailable):
        sts_fetch("http://127.0.0.1:1/", b"x", {}, timeout=1)
