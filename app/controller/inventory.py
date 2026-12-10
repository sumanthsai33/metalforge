"""The operator's side of the inventory API, signed with its own IAM role (decision 010)."""

import logging
import urllib.error
import urllib.request
from collections.abc import Callable

from app.signing import authorization_header

logger = logging.getLogger("metalforge.operator")


def record_name(instance_id: str) -> str:
    """The name a server registers itself under (cloud-init/node_agent.py uses the same rule)."""
    return f"node-{instance_id.removeprefix('i-')}"


class Inventory:
    def __init__(
        self,
        api_url: str,
        region: str,
        audience: str,
        sign: Callable[[str, str], str] = authorization_header,
        open_url: Callable[..., object] = urllib.request.urlopen,
    ) -> None:
        self._url, self._region, self._audience = api_url, region, audience
        self._sign, self._open = sign, open_url

    def recorded(self, instance_id: str) -> bool | None:
        """Is there a record? None means the API could not say, which is not the same as no."""
        code = self._call("GET", instance_id)
        return {200: True, 404: False}.get(code)

    def delete(self, instance_id: str) -> None:
        code = self._call("DELETE", instance_id)
        if code not in (204, 404):
            raise InventoryUnavailable(f"could not delete the record (status {code})")

    def _call(self, method: str, instance_id: str) -> int:
        request = urllib.request.Request(
            f"{self._url}/servers/{record_name(instance_id)}",
            method=method,
            headers={"Authorization": self._sign(self._region, self._audience)},
        )
        try:
            with self._open(request, timeout=10) as response:  # type: ignore[attr-defined]
                return response.status
        except urllib.error.HTTPError as error:
            return error.code
        except (urllib.error.URLError, OSError) as error:
            logger.warning("inventory API unreachable", extra={"reason": str(error)})
            return 0


class InventoryUnavailable(Exception):
    pass
