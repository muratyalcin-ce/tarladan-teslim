"""İsterler 4.10: database unreachable → 503 with a safe message (FR-4.10.22, FR-4.10.19, A8).

The database is never really stopped; connection errors are simulated with monkeypatch.
"""

import re

import psycopg
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

import app.routers.groups as groups_router_module
from app.errors import (
    CONNECTION_ERROR_MESSAGE,
    UNEXPECTED_ERROR_MESSAGE,
    is_db_connection_error,
)
from app.models.memberships import Membership
from app.permissions import ROLE_MANAGER, ROLE_PRODUCER, STATUS_ACTIVE, STATUS_PENDING
from tests.factories import create_group, create_membership, create_user

PASSWORD = "GucluParola123!"


def _connect_failure() -> OperationalError:
    """Shaped like a real failed connect with SQLAlchemy async + psycopg.

    connection_invalidated is False and the psycopg error has no sqlstate. The
    statement and message carry details that must never reach the client.
    """
    return OperationalError(
        "SELECT secret FROM users",
        {},
        psycopg.OperationalError(
            'connection failed: connection to server at "localhost" (127.0.0.1), '
            "port 5433 failed: Connection refused (asyncpg psycopg)"
        ),
    )


def _invalidated_commit_error() -> OperationalError:
    return OperationalError(
        "COMMIT",
        {},
        Exception("server closed the connection unexpectedly localhost"),
        connection_invalidated=True,
    )


def _assert_no_internal_details(text: str) -> None:
    for fragment in ("asyncpg", "psycopg", "sqlalchemy", "SELECT", "localhost", "Traceback"):
        assert fragment not in text, fragment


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


async def _get_session_csrf(async_client) -> str:
    page = await async_client.get("/groups/new")
    assert page.status_code == 200
    return _extract_form_csrf(page.text, "/groups/new")


async def _reload_membership(db_session: AsyncSession, membership_id: int) -> Membership:
    result = await db_session.execute(
        select(Membership)
        .where(Membership.id == membership_id)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one()


async def _member_of_group(db_session):
    user = await create_user(db_session, email="uye@example.com", password=PASSWORD)
    group = await create_group(db_session, creator=user)
    await create_membership(db_session, user=user, group=group, role=ROLE_MANAGER)
    return user, group


async def _pending_application(db_session):
    manager = await create_user(db_session, email="yonetici@example.com", password=PASSWORD)
    applicant = await create_user(db_session, email="uretici@example.com")
    group = await create_group(db_session, creator=manager)
    await create_membership(
        db_session,
        user=manager,
        group=group,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )
    application = await create_membership(
        db_session,
        user=applicant,
        group=group,
        role=ROLE_PRODUCER,
        status=STATUS_PENDING,
    )
    return manager, group, application


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (_connect_failure(), True),
        (_invalidated_commit_error(), True),
        (InterfaceError("SELECT 1", {}, Exception("interface")), True),
        (OperationalError(None, None, psycopg.errors.AdminShutdown("shutdown")), True),
        (OperationalError("SELECT 1", {}, psycopg.errors.QueryCanceled("canceled")), False),
        (OperationalError("COMMIT", {}, Exception("simulated db error")), False),
        (IntegrityError("INSERT", {}, Exception("duplicate")), False),
        (RuntimeError("boom"), False),
    ],
)
def test_is_db_connection_error_classification(exc: BaseException, expected: bool):
    assert is_db_connection_error(exc) is expected


async def test_connection_error_during_read_returns_html_503(
    async_client,
    db_session,
    monkeypatch,
):
    """FR-4.10.22/19: a read that cannot reach the database gives a safe HTML 503."""
    user, group = await _member_of_group(db_session)
    await _login(async_client, email=user.email, password=PASSWORD)

    async def _fail(*args, **kwargs):
        raise _connect_failure()

    monkeypatch.setattr(groups_router_module, "get_group_with_pickup_days", _fail)

    response = await async_client.get(f"/groups/{group.id}")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-store"
    assert "<html" in response.text
    assert f'role="alert">{CONNECTION_ERROR_MESSAGE}' in response.text
    _assert_no_internal_details(response.text)


async def test_connection_error_during_read_htmx_returns_fragment(
    async_client,
    db_session,
    monkeypatch,
):
    user, group = await _member_of_group(db_session)
    await _login(async_client, email=user.email, password=PASSWORD)

    async def _fail(*args, **kwargs):
        raise _connect_failure()

    monkeypatch.setattr(groups_router_module, "get_group_with_pickup_days", _fail)

    response = await async_client.get(f"/groups/{group.id}", headers={"HX-Request": "true"})

    assert response.status_code == 503
    assert CONNECTION_ERROR_MESSAGE in response.text
    assert "<html" not in response.text
    assert response.headers["hx-retarget"] == "#htmx-error"
    _assert_no_internal_details(response.text)


async def test_connection_error_in_current_user_middleware_returns_503(
    async_client,
    db_session,
    monkeypatch,
):
    """The session user lookup runs in middleware, outside the app's exception handlers."""
    user = await create_user(db_session, email="uye@example.com", password=PASSWORD)
    await _login(async_client, email=user.email, password=PASSWORD)

    async def _fail_get(self, *args, **kwargs):
        raise _connect_failure()

    monkeypatch.setattr(AsyncSession, "get", _fail_get)

    response = await async_client.get("/groups/new")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("text/html")
    assert f'role="alert">{CONNECTION_ERROR_MESSAGE}' in response.text
    _assert_no_internal_details(response.text)


@pytest.mark.parametrize("is_htmx", [False, True])
async def test_connection_lost_on_commit_returns_503_and_rolls_back(
    async_client,
    db_session,
    monkeypatch,
    is_htmx: bool,
):
    """FR-4.10.22 + A8: a commit that loses the connection gives 503; nothing is saved."""
    manager, group, application = await _pending_application(db_session)
    await _login(async_client, email=manager.email, password=PASSWORD)
    csrf = await _get_session_csrf(async_client)

    async def _fail_commit(self):
        raise _invalidated_commit_error()

    monkeypatch.setattr(AsyncSession, "commit", _fail_commit)

    headers = {"HX-Request": "true"} if is_htmx else {}
    response = await async_client.post(
        f"/groups/{group.id}/applications/{application.id}/approve",
        data={"csrf_token": csrf},
        headers=headers,
        follow_redirects=False,
    )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert f'role="alert">{CONNECTION_ERROR_MESSAGE}' in response.text
    assert ("<html" in response.text) is not is_htmx
    # htmx: the 503 goes to the shared message area instead of replacing the row.
    assert (response.headers.get("hx-retarget") == "#htmx-error") is is_htmx
    _assert_no_internal_details(response.text)

    monkeypatch.undo()
    reloaded = await _reload_membership(db_session, application.id)
    assert reloaded.status == STATUS_PENDING


async def test_non_connection_commit_error_still_returns_500(
    async_client,
    db_session,
    monkeypatch,
):
    """Only connection errors become 503; other database errors keep the 500 behaviour."""
    manager, group, application = await _pending_application(db_session)
    await _login(async_client, email=manager.email, password=PASSWORD)
    csrf = await _get_session_csrf(async_client)

    async def _fail_commit(self):
        raise OperationalError("COMMIT", {}, Exception("simulated db error"))

    monkeypatch.setattr(AsyncSession, "commit", _fail_commit)

    response = await async_client.post(
        f"/groups/{group.id}/applications/{application.id}/approve",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 500
    assert UNEXPECTED_ERROR_MESSAGE in response.text
    # base.html carries the message in data-connection-error on every full page;
    # check only the visible error paragraph.
    assert f'role="alert">{CONNECTION_ERROR_MESSAGE}' not in response.text

    monkeypatch.undo()
    reloaded = await _reload_membership(db_session, application.id)
    assert reloaded.status == STATUS_PENDING
