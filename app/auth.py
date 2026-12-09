"""Who is calling? Verify an AWS IAM identity without storing any secret (decision 010).

The caller signs an `sts:GetCallerIdentity` request with its own temporary credentials and sends
the signed request as a token. We replay it to STS, which answers with the caller's role. Only the
holder of valid credentials can produce a request STS accepts, and we never see the credentials.

The caller chooses the URL and headers we replay, so every field is checked before anything is
sent: a loose check here would turn the API into a way to make requests to arbitrary hosts.
"""

import base64
import binascii
import json
import logging
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

logger = logging.getLogger("metalforge.auth")

# The Authorization scheme: `Authorization: MetalForge-IAM <token>`.
SCHEME = "MetalForge-IAM"
BODY = "Action=GetCallerIdentity&Version=2011-06-15"
AUDIENCE_HEADER = "x-metalforge-audience"
# Headers the signed request may carry. Anything else is rejected, not forwarded, so a caller
# cannot smuggle extra headers into the request we send to STS.
ALLOWED_HEADERS = frozenset(
    {"authorization", "content-type", "host", "x-amz-date", "x-amz-security-token", AUDIENCE_HEADER}
)
# These must be covered by the signature, or the caller could change them after signing.
MUST_BE_SIGNED = frozenset({"host", "x-amz-date", AUDIENCE_HEADER})
MAX_TOKEN_BYTES = 8192
MAX_RESPONSE_BYTES = 65536

_CREDENTIAL = re.compile(r"Credential=[^/,\s]+/(\d{8})/[^/,\s]+/sts/aws4_request")
_SIGNED_HEADERS = re.compile(r"SignedHeaders=([a-z0-9;-]+)")
_ARN = re.compile(r"^arn:aws:sts::(\d{12}):assumed-role/([\w+=,.@-]+)/([\w+=,.@-]+)$")


class AuthError(Exception):
    """The caller could not be identified: HTTP 401."""


class AuthUnavailable(Exception):
    """STS could not be asked, so nobody can be identified right now: HTTP 503."""


@dataclass(frozen=True)
class Principal:
    """The role behind a request. `session` is the instance ID for an EC2 instance profile."""

    account: str
    role: str
    session: str


# (url, body, headers) -> (status, response body). Injected so tests never reach AWS.
Fetch = Callable[[str, bytes, dict[str, str]], tuple[int, bytes]]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None  # a redirect would send the signed request somewhere the allowlist never saw


def sts_fetch(
    url: str, body: bytes, headers: dict[str, str], timeout: float = 3.0
) -> tuple[int, bytes]:
    """POST the signed request. HTTP errors come back as a status; network trouble raises."""
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read(MAX_RESPONSE_BYTES)
    except urllib.error.HTTPError as error:  # 3xx without a handler, 4xx and 5xx
        return error.code, error.read(MAX_RESPONSE_BYTES)
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise AuthUnavailable(f"STS unreachable: {error}") from error


class IamVerifier:
    def __init__(
        self,
        audience: str,
        allowed_urls: frozenset[str],
        max_age_seconds: int = 60,
        fetch: Fetch = sts_fetch,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._audience = audience
        self._allowed_urls = allowed_urls
        self._max_age = max_age_seconds
        self._fetch = fetch
        self._clock = clock

    def verify(self, token: str) -> Principal:
        """Return who the token proves the caller is, or raise AuthError / AuthUnavailable."""
        url, headers = self._check(token)
        forwarded = {name: value for name, value in headers.items() if name != "host"}
        status, response = self._fetch(url, BODY.encode(), forwarded)
        if status >= 500:
            raise AuthUnavailable(f"STS answered {status}")
        if status != 200:
            raise self._reject(f"STS refused the signature ({status})")
        return self._principal(response)

    def _check(self, token: str) -> tuple[str, dict[str, str]]:
        if len(token) > MAX_TOKEN_BYTES:
            raise self._reject("token too large")
        try:
            document = json.loads(base64.b64decode(token, validate=True))
        except (binascii.Error, ValueError) as error:
            raise self._reject("token is not base64 JSON") from error
        if not isinstance(document, dict) or not isinstance(document.get("headers"), dict):
            raise self._reject("token has the wrong shape")
        url, body, raw = document.get("url"), document.get("body"), document["headers"]
        if not isinstance(url, str) or not all(isinstance(v, str) for v in raw.values()):
            raise self._reject("token has the wrong shape")
        if url not in self._allowed_urls:
            raise self._reject("URL is not an allowed STS endpoint")
        if body != BODY:
            raise self._reject("body is not GetCallerIdentity")
        headers = {name.lower(): value for name, value in raw.items()}
        unexpected = set(headers) - ALLOWED_HEADERS
        if unexpected:
            raise self._reject(f"unexpected headers: {sorted(unexpected)}")
        if headers.get(AUDIENCE_HEADER) != self._audience:
            raise self._reject("audience header missing or for another service")
        if headers.get("host") != url.split("/")[2]:
            raise self._reject("host header does not match the URL")
        self._check_signature_scope(headers)
        self._check_age(headers.get("x-amz-date", ""))
        return url, headers

    def _check_signature_scope(self, headers: dict[str, str]) -> None:
        authorization = headers.get("authorization", "")
        signed = _SIGNED_HEADERS.search(authorization)
        credential = _CREDENTIAL.search(authorization)
        if not authorization.startswith("AWS4-HMAC-SHA256 ") or not signed or not credential:
            raise self._reject("authorization header is not an STS SigV4 signature")
        covered = set(signed.group(1).split(";"))
        if not MUST_BE_SIGNED <= covered:
            raise self._reject(f"signature does not cover {sorted(MUST_BE_SIGNED - covered)}")
        if credential.group(1) != headers.get("x-amz-date", "")[:8]:
            raise self._reject("credential date does not match x-amz-date")

    def _check_age(self, stamp: str) -> None:
        try:
            signed_at = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).timestamp()
        except ValueError as error:
            raise self._reject("x-amz-date is not a valid timestamp") from error
        # Too old is a replay; too new means a skewed clock. Both fail the same way.
        if abs(self._clock() - signed_at) > self._max_age:
            raise self._reject(f"signature is not within {self._max_age}s of now")

    def _principal(self, response: bytes) -> Principal:
        try:
            # The answer comes from STS over TLS and is size-capped, so parsing it is safe.
            root = ET.fromstring(response)
        except ET.ParseError as error:
            raise AuthUnavailable("STS answer was not XML") from error
        found = {element.tag.rsplit("}", 1)[-1]: (element.text or "") for element in root.iter()}
        match = _ARN.match(found.get("Arn", ""))
        # Only roles: a long-lived IAM user, the root user or a federated user is not a workload.
        if not match or match.group(1) != found.get("Account"):
            raise self._reject("caller is not an assumed role")
        return Principal(account=match.group(1), role=match.group(2), session=match.group(3))

    @staticmethod
    def _reject(reason: str) -> AuthError:
        logger.warning("authentication rejected", extra={"reason": reason})
        return AuthError(reason)
