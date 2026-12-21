"""A request that changes state names the user it is made for.

The web app's proxy (``proxy.ts``) lets a state-changing request through only for a
signed-in user and names that user in ``X-GAIK-User``; the report runs' route handlers
and the AI Act screening do the same. The proxy decides from the path and method it
sees. This middleware holds the same rule in the API, from what the API sees: a POST,
PUT, PATCH or DELETE that arrives from outside the pod without a user is refused with
401, whatever the proxy made of its path.

A call from inside the pod carries no user and still runs: the live smoke test
(``api/smoke.py``) and ``oc exec``. So does a test client. The smoke test names a
user of its own when it runs against an API in another pod. The header is only as
trustworthy as the network around the API (``utils/result_owner.py``).

``DEMO_API_NEEDS_USER=0`` turns the check off, for a deployment whose own services
call the API from another pod without the proxy.
"""

from __future__ import annotations

import os
import re

from fastapi.responses import JSONResponse

try:
    from utils.result_owner import USER_HEADER
except ImportError:
    from api.utils.result_owner import USER_HEADER

NO_USER = "Sign in to use this feature."

_STATE_CHANGING = {"POST", "PUT", "PATCH", "DELETE"}
_USER_ID = re.compile(r"[A-Za-z0-9-]{1,64}\Z")
_USER_HEADER_BYTES = USER_HEADER.encode("latin-1")  # ASGI header names are lowercase
# The pod's own loopback addresses, and the name Starlette's test client reports.
_INSIDE = {"127.0.0.1", "::1", "testclient"}


def needs_user() -> bool:
    """False only when the deployment turned the check off."""
    return os.getenv("DEMO_API_NEEDS_USER", "").strip().lower() not in {"0", "false", "no"}


def from_inside(scope) -> bool:
    """True for a connection from the pod itself."""
    client = scope.get("client")
    return bool(client) and client[0] in _INSIDE


def names_a_user(scope) -> bool:
    """True if the request carries one well-formed ``X-GAIK-User``."""
    values = [v for name, v in scope.get("headers") or () if name == _USER_HEADER_BYTES]
    return len(values) == 1 and bool(_USER_ID.match(values[0].decode("latin-1").strip()))


class NamedUserMiddleware:
    """Refuse a state-changing request from outside the pod that names no user."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] == "http"
            and scope.get("method", "") in _STATE_CHANGING
            and needs_user()
            and not from_inside(scope)
            and not names_a_user(scope)
        ):
            response = JSONResponse({"detail": NO_USER}, status_code=401)
            return await response(scope, receive, send)
        return await self.app(scope, receive, send)
