"""Reject oversized request bodies before they are parsed.

FastAPI parses a multipart body completely (spooling it to a temp file)
before the endpoint — or any dependency — runs, so a size check inside
the upload handler only fires after the whole body has been received.
This pure-ASGI middleware enforces a hard ceiling while the body is
still streaming in (audit BE-17 / SEC-3):

* a declared ``Content-Length`` above the limit is answered with 413
  immediately, without reading a byte of the body;
* a body without a length (chunked) is counted as it arrives, and the
  read is aborted with 413 the moment it crosses the limit.

Two ceilings (audit 2026-12-22, F-LIVE-002): routes that take a file get
``MAX_UPLOAD_SIZE_MB`` plus a small allowance for the multipart framing
and the other form fields; every other route gets
:data:`FORM_BODY_BYTES`. The upload limit used to apply everywhere, so an
anonymous 10 MB "login form" kept the only worker busy for seconds. The
precise per-file limit is still checked by the upload handler.

Which routes take a file is read from the routes themselves
(:func:`upload_paths`), so a new upload route needs no change here.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence

from fastapi import params
from fastapi.routing import iter_route_contexts
from starlette.exceptions import HTTPException
from starlette.routing import BaseRoute, compile_path
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Multipart boundaries, the CSRF token and the other small fields.
FORM_OVERHEAD_BYTES = 1024 * 1024

# Everything that is not a file upload: forms, HTMX requests, webhooks.
FORM_BODY_BYTES = 1024 * 1024

_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})


def upload_paths(routes: Sequence[BaseRoute]) -> list[re.Pattern[str]]:
    """Path patterns of every route with a file parameter (``File(...)``)."""
    found: list[re.Pattern[str]] = []
    for context in iter_route_contexts(routes):
        dependant = getattr(context, "dependant", None)
        if dependant is None or not context.path:
            continue
        if any(isinstance(field.field_info, params.File) for field in dependant.body_params):
            found.append(compile_path(context.path)[0])
    return found


class BodySizeLimitMiddleware:
    """``uploads`` is called once, on the first request with a body, when
    all routes are registered. Without it one ceiling applies to all."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_bytes: int,
        max_form_bytes: int | None = None,
        uploads: Callable[[], list[re.Pattern[str]]] | None = None,
    ) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes
        self.max_form_bytes = max_body_bytes if max_form_bytes is None else max_form_bytes
        self._uploads = uploads
        self._upload_paths: list[re.Pattern[str]] | None = None

    def _limit_for(self, path: str) -> int:
        if self._uploads is None:
            return self.max_body_bytes
        if self._upload_paths is None:
            self._upload_paths = self._uploads()
        if any(pattern.match(path) for pattern in self._upload_paths):
            return self.max_body_bytes
        return min(self.max_form_bytes, self.max_body_bytes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") not in _BODY_METHODS:
            await self.app(scope, receive, send)
            return

        limit = self._limit_for(scope.get("path", ""))
        declared: int | None = None
        for name, value in scope.get("headers") or []:
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = None
                break

        if declared is not None and declared > limit:
            await _send_413(send)
            return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # Starlette HTTPException is re-raised as-is by
                    # FastAPI's body parser and rendered as 413.
                    raise HTTPException(status_code=413, detail="Request body too large")
            return message

        await self.app(scope, limited_receive, send)


async def _send_413(send: Send) -> None:
    body = b'{"detail":"Request body too large"}'
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
