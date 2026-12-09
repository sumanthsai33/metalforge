"""What may this caller do? Decision 010.

`auth.py` proves which IAM role is calling; this module maps the role to a scope and applies it to
each route. A route needs `read` or `write`, and `write` includes `read`.
"""

import logging
import re
from collections.abc import Callable
from typing import Annotated, Literal, Protocol

from fastapi import Header, HTTPException, Request

from app.auth import AuthError, AuthUnavailable, IamVerifier, Principal
from app.settings import Settings

logger = logging.getLogger("metalforge.access")

Scope = Literal["read", "write"]
_RANK: dict[Scope, int] = {"read": 1, "write": 2}
SCHEME = "MetalForge-IAM"
# "<account id>/<role name>": the account is part of the key, so a role with the same name in
# another account gets nothing. STS reports the role name without its path, so no path here.
_ROLE_KEY = re.compile(r"^\d{12}/[\w+=,.@-]+$")


class Verifier(Protocol):
    def verify(self, token: str) -> Principal: ...


class Access:
    """`verifier=None` means authentication is switched off, which is only for local development."""

    def __init__(self, verifier: Verifier | None, roles: dict[str, Scope]) -> None:
        self._verifier = verifier
        self._roles = roles

    def require(self, scope: Scope) -> Callable[..., None]:
        """A dependency that lets the request through only if the caller holds `scope`."""

        def check(request: Request, authorization: Annotated[str | None, Header()] = None) -> None:
            if self._verifier is None:
                request.state.caller = "anonymous"
                return
            principal = self._identify(authorization)
            request.state.caller = f"{principal.role}/{principal.session}"
            granted = self._roles.get(f"{principal.account}/{principal.role}")
            if granted is None or _RANK[granted] < _RANK[scope]:
                logger.warning(
                    "access denied",
                    extra={"reason": f"needs {scope}, has {granted or 'nothing'}"},
                )
                raise HTTPException(status_code=403, detail="not allowed to do this")

        return check

    def _identify(self, authorization: str | None) -> Principal:
        assert self._verifier is not None
        scheme, _, token = (authorization or "").partition(" ")
        if scheme != SCHEME or not token:
            raise _unauthorized()
        try:
            return self._verifier.verify(token)
        except AuthError:
            # The reason is already in the log; the caller only learns that it failed.
            raise _unauthorized() from None
        except AuthUnavailable as error:
            logger.error("authentication unavailable", extra={"reason": str(error)})
            raise HTTPException(
                status_code=503,
                detail="authentication unavailable, retry shortly",
                headers={"Retry-After": "5"},
            ) from error


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401, detail="invalid credentials", headers={"WWW-Authenticate": SCHEME}
    )


def access_from_settings(settings: Settings) -> Access:
    """Fail closed: no authentication settings and no explicit opt-out is a startup error."""
    if settings.auth_disabled:
        if settings.auth_roles or settings.auth_audience:
            raise ValueError("METALFORGE_AUTH_DISABLED=true contradicts the other auth settings")
        logger.warning("METALFORGE_AUTH_DISABLED=true: the API accepts anyone")
        return Access(verifier=None, roles={})
    if not settings.auth_audience or not settings.auth_roles:
        raise ValueError(
            "set METALFORGE_AUTH_AUDIENCE and METALFORGE_AUTH_ROLES, "
            "or METALFORGE_AUTH_DISABLED=true for local development"
        )
    for key in settings.auth_roles:
        if not _ROLE_KEY.match(key):
            raise ValueError(
                f"METALFORGE_AUTH_ROLES key {key!r} must be '<12-digit account>/<role>'"
            )
    verifier = IamVerifier(settings.auth_audience, frozenset(settings.auth_sts_urls))
    return Access(verifier, dict(settings.auth_roles))
