"""İsterler 4.10: HTML error responses, safe messages, no internal details."""

import re

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from httpx import ASGITransport, AsyncClient

import app.errors as errors_module
from app.errors import (
    CSRF_ERROR_MESSAGE,
    FORBIDDEN_MESSAGE,
    NOT_FOUND_MESSAGE,
    UNEXPECTED_ERROR_MESSAGE,
    register_exception_handlers,
)
from app.main import BASE_DIR
from app.session import configure_session_middleware
from tests.factories import create_group, create_user

PASSWORD = "GucluParola123!"


def _extract_form_csrf(html: str, action: str) -> str:
    form_match = re.search(
        rf'<form[^>]*\saction="{re.escape(action)}"[^>]*>(.*?)</form>',
        html,
        re.DOTALL,
    )
    assert form_match is not None, f"Form with action={action!r} not found"
    token_match = re.search(
        r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"',
        form_match.group(1),
    )
    assert token_match is not None, f"CSRF token not found in form action={action!r}"
    return token_match.group(1)


async def _login(async_client, *, email: str, password: str) -> None:
    login_page = await async_client.get("/login")
    assert login_page.status_code == 200
    response = await async_client.post(
        "/login",
        data={
            "email": email,
            "password": password,
            "csrf_token": _extract_form_csrf(login_page.text, "/login"),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


def _build_failing_app() -> FastAPI:
    """Minimal app whose route fails with a message that must never reach the client."""
    test_app = FastAPI()
    configure_session_middleware(test_app)
    register_exception_handlers(test_app)
    test_app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

    @test_app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("SELECT secret FROM users -- sqlalchemy psycopg detail")

    return test_app


def _assert_no_internal_details(text: str) -> None:
    assert "Traceback" not in text
    assert "sqlalchemy" not in text
    assert "SELECT" not in text
    assert "RuntimeError" not in text


async def test_unknown_path_returns_html_404(async_client):
    """FR-4.10.4: an unknown path returns an HTML 404 with the Turkish message."""
    response = await async_client.get("/boyle-bir-sayfa-yok")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-store"
    assert NOT_FOUND_MESSAGE in response.text
    assert "<html" in response.text


async def test_non_member_group_page_returns_html_403_without_group_data(
    async_client,
    db_session,
):
    """FR-4.10.3: insufficient membership gives HTML 403 and no record data."""
    creator = await create_user(db_session, email="kurucu@example.com")
    outsider = await create_user(db_session, email="disaridan@example.com", password=PASSWORD)
    group = await create_group(db_session, creator=creator, name="Gizli Bahçe Grubu")

    await _login(async_client, email=outsider.email, password=PASSWORD)
    response = await async_client.get(f"/groups/{group.id}")

    assert response.status_code == 403
    assert response.headers["content-type"].startswith("text/html")
    assert FORBIDDEN_MESSAGE in response.text
    assert "Gizli Bahçe Grubu" not in response.text


async def test_unexpected_error_returns_500_without_internal_details():
    """FR-4.10.18/19: an unhandled error gives 500 with a safe message only."""
    # Starlette re-raises the error after sending the 500 response, so the test
    # client must not propagate app exceptions.
    transport = ASGITransport(app=_build_failing_app(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/boom")

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("text/html")
    assert UNEXPECTED_ERROR_MESSAGE in response.text
    _assert_no_internal_details(response.text)


async def test_unexpected_error_falls_back_to_plain_text_when_rendering_fails(monkeypatch):
    """FR-4.10.18/19: if the error page itself fails, a plain Turkish 500 is returned."""

    def _failing_render(*args, **kwargs):
        raise RuntimeError("template SELECT failure sqlalchemy")

    monkeypatch.setattr(errors_module, "render", _failing_render)

    transport = ASGITransport(app=_build_failing_app(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/boom")

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == UNEXPECTED_ERROR_MESSAGE
    _assert_no_internal_details(response.text)


async def test_htmx_404_returns_fragment_only(async_client):
    """HTMX requests get only the message fragment, not a full page."""
    response = await async_client.get(
        "/boyle-bir-sayfa-yok",
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 404
    assert NOT_FOUND_MESSAGE in response.text
    assert "<html" not in response.text


async def test_invalid_path_parameter_returns_html_404(async_client, db_session):
    """FR-4.10.4: a non-numeric record id is treated as a missing record, not JSON 422."""
    user = await create_user(db_session, email="uye@example.com", password=PASSWORD)

    await _login(async_client, email=user.email, password=PASSWORD)
    response = await async_client.get("/groups/abc")

    assert response.status_code == 404
    assert "application/json" not in response.headers["content-type"]
    assert response.headers["content-type"].startswith("text/html")
    assert NOT_FOUND_MESSAGE in response.text
    assert "abc" not in response.text.split("<main", 1)[-1]


async def test_logout_with_invalid_csrf_returns_html_403(async_client, db_session):
    """FR-4.10.6: logout CSRF failure is an HTML 403 with the CSRF message."""
    user = await create_user(db_session, email="uye@example.com", password=PASSWORD)

    await _login(async_client, email=user.email, password=PASSWORD)
    response = await async_client.post(
        "/logout",
        data={"csrf_token": "hatali-csrf"},
        follow_redirects=False,
    )

    assert response.status_code == 403
    assert response.headers["content-type"].startswith("text/html")
    assert CSRF_ERROR_MESSAGE in response.text


async def test_anonymous_protected_page_still_redirects_to_login(async_client, db_session):
    """The HTTPException handler must not break require_user's 303 redirect."""
    creator = await create_user(db_session, email="kurucu@example.com")
    group = await create_group(db_session, creator=creator)

    response = await async_client.get(f"/groups/{group.id}", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == f"/login?next=/groups/{group.id}"
