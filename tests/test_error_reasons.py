"""The friendly error page keeps the reason in the log (F-BE-007)."""

from __future__ import annotations

import pytest

HTML = {"accept": "text/html"}


@pytest.fixture
def refusals(monkeypatch) -> list[dict]:
    """What the error page logs (the suite itself runs at WARNING level)."""
    seen: list[dict] = []

    class Recorder:
        def info(self, event, **fields) -> None:
            seen.append({"event": event, **fields})

        warning = error = info

    monkeypatch.setattr("app.main.get_logger", lambda name=None: Recorder())
    return seen


async def test_refused_request_is_logged_with_its_reason(settings, refusals) -> None:
    from fastapi import HTTPException
    from httpx import ASGITransport, AsyncClient

    from app.main import create_app

    app = create_app(settings)

    @app.get("/platform/boom")
    async def boom() -> None:
        raise HTTPException(status_code=400, detail="Cannot do the thing")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        resp = await c.get("/platform/boom", headers=HTML)
    assert resp.status_code == 400
    assert "Cannot do the thing" not in resp.text  # the visitor gets plain words…
    assert "/platform/select-tenant" in resp.text  # …and a way back that exists
    [entry] = [e for e in refusals if e["event"] == "request.refused"]
    assert (entry["status_code"], entry["path"]) == (400, "/platform/boom")
    assert entry["reason"] == "Cannot do the thing"


@pytest.mark.postgres
async def test_invalid_form_logs_field_names_but_not_values(tenant_client, refusals) -> None:
    resp = await tenant_client.post(
        "/auth/login", data={"password": "my-secret-password"}, headers=HTML
    )
    assert resp.status_code == 422
    [entry] = [e for e in refusals if e["event"] == "request.refused"]
    assert "body.email: missing" in entry["reason"]
    assert "my-secret-password" not in str(refusals)


async def test_oversized_form_is_not_called_a_file(client) -> None:
    resp = await client.post(
        "/contact",
        content=b"",
        headers={**HTML, "content-length": "5000000", "accept-language": "en"},
    )
    assert resp.status_code == 413
    assert "file is too large" not in resp.text


@pytest.mark.postgres
async def test_staff_invitation_for_another_portal_is_explained(tenant_client, settings) -> None:
    from uuid import uuid4

    from app.services.auth_service import create_staff_invite_token

    token = create_staff_invite_token(settings.app_secret_key, tenant_id=uuid4(), user_id=uuid4())
    resp = await tenant_client.get(f"/invite/staff?token={token}", headers=HTML)
    assert resp.status_code == 400


async def test_form_draft_script_is_loaded_and_knows_nobody_on_public_pages(client) -> None:
    page = await client.get("/contact", headers=HTML)
    assert "js/form-draft.js" in page.text
    assert 'data-owner=""' in page.text


@pytest.mark.postgres
async def test_form_draft_script_is_tied_to_the_signed_in_person(
    tenant_client, owner_engine, demo_tenant
) -> None:
    from tests.test_customers_growth import _login, _seed

    seeded = await _seed(owner_engine, demo_tenant.id)
    await _login(tenant_client, "sefka@ukazkova.cz")
    page = await tenant_client.get("/app/orders")
    assert "data-expired" not in page.text
    assert f'data-owner="{seeded["admin"].id}"' in page.text

    # The sign-in page after an expired submit tells the script about it.
    tenant_client.cookies.delete("sme_portal_session")
    for notice, marked in (("session_expired", True), ("logged_out", False)):
        login = await tenant_client.get(f"/auth/login?notice={notice}")
        assert ('data-expired="1"' in login.text) is marked
