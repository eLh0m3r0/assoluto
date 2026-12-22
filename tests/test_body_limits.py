"""Only upload routes accept upload-sized bodies (audit 2026-12-22, F-LIVE-002)."""

from __future__ import annotations

import inspect

import pytest
from fastapi import UploadFile
from fastapi.routing import iter_route_contexts
from httpx import AsyncClient

from app.main import create_app
from app.security.body_limit import FORM_BODY_BYTES, upload_paths

MB = 1024 * 1024
UPLOAD_URL = "/app/orders/00000000-0000-0000-0000-000000000000/attachments"


def _takes_a_file(endpoint) -> bool:
    signature = inspect.signature(inspect.unwrap(endpoint), eval_str=True)
    return any(
        "UploadFile" in str(p.annotation) or p.annotation is UploadFile
        for p in signature.parameters.values()
    )


@pytest.mark.parametrize("platform", [False, True])
def test_every_route_with_an_uploadfile_gets_the_upload_limit(settings, platform) -> None:
    """Found through the handlers' signatures, independently of how the
    middleware finds them — a new upload route cannot be missed silently."""
    routes = create_app(settings.model_copy(update={"feature_platform": platform})).routes
    expected = {
        c.path
        for c in iter_route_contexts(routes)
        if callable(getattr(c, "endpoint", None)) and _takes_a_file(c.endpoint)
    }
    assert "/app/orders/{order_id}/attachments" in expected
    patterns = upload_paths(routes)
    for path in expected:
        concrete = path.replace("{", "").replace("}", "")
        assert any(p.match(concrete) for p in patterns), path
    assert len(patterns) == len(expected)


def test_no_handler_reads_a_file_behind_the_limits_back() -> None:
    """``request.form()`` can also yield a file the signature doesn't show."""
    from pathlib import Path

    routers = Path(__file__).resolve().parent.parent / "app"
    offenders = [
        str(p)
        for p in routers.rglob("*.py")
        if "UploadFile" in p.read_text() and "UploadFile = File(" not in p.read_text()
    ]
    assert offenders == []


@pytest.mark.parametrize("path", ["/auth/login", "/contact", "/app/orders", "/nonexistent"])
async def test_large_form_is_refused_declared(client: AsyncClient, path) -> None:
    resp = await client.post(
        path,
        content=b"",
        headers={
            "content-length": str(FORM_BODY_BYTES + 1),
            "content-type": "application/x-www-form-urlencoded",
        },
    )
    assert resp.status_code == 413


async def test_large_form_is_refused_chunked(client: AsyncClient) -> None:
    sent = 0

    async def chunks():
        nonlocal sent
        for _ in range(10):
            sent += 1
            yield b"a" * (MB // 2)

    resp = await client.post(
        "/auth/login",
        content=chunks(),
        headers={"content-type": "application/x-www-form-urlencoded", "accept": "text/html"},
    )
    assert "content-length" not in resp.request.headers
    assert resp.status_code == 413
    assert sent < 10  # stopped reading, not merely refused at the end


async def test_upload_route_still_takes_a_file_over_one_megabyte(client: AsyncClient) -> None:
    resp = await client.post(UPLOAD_URL, files={"file": ("a.pdf", b"x" * (2 * MB))})
    assert resp.status_code != 413


async def test_ordinary_form_passes(client: AsyncClient) -> None:
    resp = await client.post("/auth/login", data={"email": "a@b.cz", "password": "x" * 1000})
    assert resp.status_code != 413
