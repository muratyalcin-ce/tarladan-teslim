import re
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles
from httpx import ASGITransport, AsyncClient

from app.errors import NOT_FOUND_MESSAGE, register_exception_handlers
from app.main import BASE_DIR
from app.models.memberships import Membership
from app.permissions import (
    ROLE_CONSUMER,
    ROLE_MANAGER,
    ROLE_PRODUCER,
    STATUS_ACTIVE,
    STATUS_PENDING,
    STATUS_REJECTED,
    get_active_membership,
    is_active_member,
    is_group_manager,
    require_active_member,
    require_group_manager,
)
from app.routers import auth_router
from app.session import configure_session_middleware
from tests.factories import create_group, create_membership, create_user


def _extract_login_csrf(html: str) -> str:
    form_match = re.search(r'<form[^>]*\saction="/login"[^>]*>(.*?)</form>', html, re.DOTALL)
    assert form_match is not None, "Login form not found in HTML"
    token_match = re.search(
        r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"',
        form_match.group(1),
    )
    assert token_match is not None, "CSRF token not found in login form"
    return token_match.group(1)


def _build_test_app() -> FastAPI:
    test_app = FastAPI()
    configure_session_middleware(test_app)
    register_exception_handlers(test_app)
    test_app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
    test_app.include_router(auth_router)

    @test_app.get("/test-groups/{group_id}")
    async def member_endpoint(
        membership: Annotated[Membership, Depends(require_active_member)],
    ) -> dict[str, int | str]:
        return {
            "group_id": membership.group_id,
            "role": membership.role,
            "status": membership.status,
        }

    @test_app.get("/test-groups/{group_id}/settings")
    async def manager_endpoint(
        membership: Annotated[Membership, Depends(require_group_manager)],
    ) -> dict[str, int | str]:
        return {
            "group_id": membership.group_id,
            "role": membership.role,
            "status": membership.status,
        }

    @test_app.post("/test-groups/{group_id}/action")
    async def member_post_endpoint(
        membership: Annotated[Membership, Depends(require_active_member)],
    ) -> dict[str, int]:
        return {"group_id": membership.group_id}

    return test_app


async def _login(client: AsyncClient, *, email: str, password: str) -> None:
    page = await client.get("/login")
    assert page.status_code == 200
    response = await client.post(
        "/login",
        data={
            "email": email,
            "password": password,
            "csrf_token": _extract_login_csrf(page.text),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


@pytest.mark.parametrize(
    ("role", "status", "expected_member", "expected_manager"),
    [
        (ROLE_MANAGER, STATUS_ACTIVE, True, True),
        (ROLE_PRODUCER, STATUS_ACTIVE, True, False),
        (ROLE_CONSUMER, STATUS_ACTIVE, True, False),
        (ROLE_PRODUCER, STATUS_PENDING, False, False),
        (ROLE_PRODUCER, STATUS_REJECTED, False, False),
        (ROLE_MANAGER, STATUS_PENDING, False, False),
        (ROLE_MANAGER, STATUS_REJECTED, False, False),
        (ROLE_CONSUMER, STATUS_PENDING, False, False),
        (ROLE_CONSUMER, STATUS_REJECTED, False, False),
    ],
)
async def test_membership_helpers_respect_role_and_status(
    db_session,
    role: str,
    status: str,
    expected_member: bool,
    expected_manager: bool,
):
    creator = await create_user(db_session, email="kurucu@example.com")
    target_user = await create_user(db_session, email="uye@example.com")
    group = await create_group(db_session, creator=creator)
    created = await create_membership(
        db_session,
        user=target_user,
        group=group,
        role=role,
        status=status,
    )

    membership = await get_active_membership(
        db_session,
        user_id=target_user.id,
        group_id=group.id,
    )
    assert (membership is not None) is expected_member
    if expected_member:
        assert membership is not None
        assert membership.id == created.id
    assert (
        await is_active_member(db_session, user_id=target_user.id, group_id=group.id)
        is expected_member
    )
    assert (
        await is_group_manager(db_session, user_id=target_user.id, group_id=group.id)
        is expected_manager
    )


async def test_membership_helpers_isolate_other_groups_and_non_members(db_session):
    creator = await create_user(db_session, email="kurucu@example.com")
    other_manager = await create_user(db_session, email="baska-yonetici@example.com")
    outsider = await create_user(db_session, email="disaridan@example.com")

    group_a = await create_group(db_session, creator=creator, name="Grup A")
    group_b = await create_group(db_session, creator=other_manager, name="Grup B")
    await create_membership(
        db_session,
        user=other_manager,
        group=group_b,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )

    assert await is_active_member(db_session, user_id=outsider.id, group_id=group_a.id) is False
    assert await is_group_manager(db_session, user_id=outsider.id, group_id=group_a.id) is False
    assert (
        await is_active_member(db_session, user_id=other_manager.id, group_id=group_a.id) is False
    )
    assert (
        await is_group_manager(db_session, user_id=other_manager.id, group_id=group_a.id) is False
    )
    assert await is_active_member(db_session, user_id=other_manager.id, group_id=999_999) is False
    assert await is_group_manager(db_session, user_id=other_manager.id, group_id=999_999) is False


@pytest.mark.parametrize("path_suffix", ["", "/settings"])
async def test_anonymous_user_is_redirected_to_login(db_session, path_suffix: str):
    creator = await create_user(db_session, email="kurucu@example.com")
    group = await create_group(db_session, creator=creator)

    transport = ASGITransport(app=_build_test_app())
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(
            f"/test-groups/{group.id}{path_suffix}",
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == f"/login?next=/test-groups/{group.id}{path_suffix}"


async def test_anonymous_get_with_query_preserves_encoded_next_and_post_uses_plain_login(
    db_session,
):
    creator = await create_user(db_session, email="kurucu-query@example.com")
    group = await create_group(db_session, creator=creator)

    transport = ASGITransport(app=_build_test_app())
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        get_resp = await client.get(
            f"/test-groups/{group.id}/settings?tab=days&page=2",
            follow_redirects=False,
        )
        post_resp = await client.post(
            f"/test-groups/{group.id}/action",
            follow_redirects=False,
        )

    assert get_resp.status_code == 303
    assert (
        get_resp.headers["location"]
        == f"/login?next=/test-groups/{group.id}/settings%3Ftab%3Ddays%26page%3D2"
    )
    assert post_resp.status_code == 303
    assert post_resp.headers["location"] == "/login"


@pytest.mark.parametrize(
    ("role", "status", "member_status_code", "manager_status_code"),
    [
        (ROLE_MANAGER, STATUS_ACTIVE, 200, 200),
        (ROLE_PRODUCER, STATUS_ACTIVE, 200, 403),
        (ROLE_CONSUMER, STATUS_ACTIVE, 200, 403),
        (ROLE_PRODUCER, STATUS_PENDING, 403, 403),
        (ROLE_PRODUCER, STATUS_REJECTED, 403, 403),
        (ROLE_MANAGER, STATUS_PENDING, 403, 403),
        (ROLE_MANAGER, STATUS_REJECTED, 403, 403),
    ],
)
async def test_group_dependencies_enforce_membership_and_manager_role(
    db_session,
    role: str,
    status: str,
    member_status_code: int,
    manager_status_code: int,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com", password=password)
    actor = await create_user(db_session, email="kullanici@example.com", password=password)
    group = await create_group(db_session, creator=creator)
    await create_membership(
        db_session,
        user=actor,
        group=group,
        role=role,
        status=status,
    )

    transport = ASGITransport(app=_build_test_app())
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        await _login(client, email=actor.email, password=password)

        member_resp = await client.get(f"/test-groups/{group.id}", follow_redirects=False)
        manager_resp = await client.get(
            f"/test-groups/{group.id}/settings",
            follow_redirects=False,
        )

    assert member_resp.status_code == member_status_code
    assert manager_resp.status_code == manager_status_code
    if member_status_code == 200:
        assert member_resp.json() == {
            "group_id": group.id,
            "role": role,
            "status": STATUS_ACTIVE,
        }


async def test_non_member_and_other_group_manager_receive_403(db_session):
    """FR-4.10.3: the group exists but the user has no active membership in it."""
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com", password=password)
    other_manager = await create_user(
        db_session,
        email="baska-yonetici@example.com",
        password=password,
    )
    group_a = await create_group(db_session, creator=creator, name="Grup A")
    group_b = await create_group(db_session, creator=other_manager, name="Grup B")
    await create_membership(
        db_session,
        user=other_manager,
        group=group_b,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )

    transport = ASGITransport(app=_build_test_app())
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        await _login(client, email=other_manager.email, password=password)

        for url in [
            f"/test-groups/{group_a.id}",
            f"/test-groups/{group_a.id}/settings",
        ]:
            response = await client.get(url, follow_redirects=False)
            assert response.status_code == 403


async def test_missing_group_returns_404_with_not_found_message(db_session):
    """FR-4.10.4: a group that does not exist gives 404, checked before membership."""
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    group = await create_group(db_session, creator=manager)
    await create_membership(
        db_session,
        user=manager,
        group=group,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )

    transport = ASGITransport(app=_build_test_app())
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        await _login(client, email=manager.email, password=password)

        for url in ["/test-groups/999999", "/test-groups/999999/settings"]:
            response = await client.get(url, follow_redirects=False)
            assert response.status_code == 404
            assert NOT_FOUND_MESSAGE in response.text
