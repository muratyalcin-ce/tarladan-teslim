import re
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

import app.routers.memberships as memberships_router_module
from app.models.memberships import Membership
from app.permissions import (
    ROLE_CONSUMER,
    ROLE_MANAGER,
    ROLE_PRODUCER,
    STATUS_ACTIVE,
    STATUS_PENDING,
    STATUS_REJECTED,
    is_active_member,
    is_group_manager,
)
from app.services.memberships import (
    ALREADY_ACTIVE_MESSAGE,
    ALREADY_PENDING_MESSAGE,
    ALREADY_REJECTED_MESSAGE,
    INVALID_INVITE_MESSAGE,
    ROLE_INVALID_MESSAGE,
    ROLE_REQUIRED_MESSAGE,
    UNEXPECTED_ERROR_MESSAGE,
)
from tests.factories import create_group, create_membership, create_user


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


async def _get_join_csrf(async_client, *, invite_code: str) -> str:
    page = await async_client.get(f"/join/{invite_code}")
    assert page.status_code == 200
    return _extract_form_csrf(page.text, f"/join/{invite_code}")


async def _membership_count(db_session: AsyncSession) -> int:
    count = await db_session.scalar(select(func.count()).select_from(Membership))
    return int(count or 0)


async def _get_membership(
    db_session: AsyncSession,
    *,
    user_id: int,
    group_id: int,
) -> Membership | None:
    result = await db_session.execute(
        select(Membership)
        .where(
            Membership.user_id == user_id,
            Membership.group_id == group_id,
        )
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


def _capture_render_context(monkeypatch) -> list[dict]:
    captured: list[dict] = []
    original_render = memberships_router_module.render

    def _spy_render(request, name, context=None, status_code=200, headers=None):
        captured.append(dict(context or {}))
        return original_render(
            request,
            name,
            context=context,
            status_code=status_code,
            headers=headers,
        )

    monkeypatch.setattr(memberships_router_module, "render", _spy_render)
    return captured


async def test_join_get_anonymous_redirects_to_login_for_valid_and_invalid_codes(
    async_client,
    db_session,
):
    creator = await create_user(db_session, email="kurucu@example.com")
    group = await create_group(db_session, creator=creator, invite_code="gecerli-kod-123")

    valid_resp = await async_client.get(f"/join/{group.invite_code}", follow_redirects=False)
    invalid_resp = await async_client.get("/join/olmayan-kod-999", follow_redirects=False)

    assert valid_resp.status_code == 303
    assert valid_resp.headers["location"] == f"/login?next=/join/{group.invite_code}"
    assert invalid_resp.status_code == 303
    assert invalid_resp.headers["location"] == "/login?next=/join/olmayan-kod-999"


async def test_join_anonymous_login_flow_returns_to_join_page(async_client, db_session):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    joiner = await create_user(db_session, email="katilimci@example.com", password=password)
    group = await create_group(
        db_session,
        creator=creator,
        name="Çankaya Grubu",
        pickup_point="Kızılay Meydanı",
        weekdays=(1, 4),
    )

    redirect_resp = await async_client.get(f"/join/{group.invite_code}", follow_redirects=False)
    assert redirect_resp.status_code == 303
    login_url = redirect_resp.headers["location"]
    assert login_url == f"/login?next=/join/{group.invite_code}"

    login_page = await async_client.get(login_url)
    assert login_page.status_code == 200
    login_resp = await async_client.post(
        "/login",
        data={
            "email": joiner.email,
            "password": password,
            "next": f"/join/{group.invite_code}",
            "csrf_token": _extract_form_csrf(login_page.text, "/login"),
        },
        follow_redirects=False,
    )
    assert login_resp.status_code == 303
    assert login_resp.headers["location"] == f"/join/{group.invite_code}"

    join_page = await async_client.get(login_resp.headers["location"])
    assert join_page.status_code == 200
    assert "Çankaya Grubu" in join_page.text


async def test_join_post_anonymous_redirects_to_login_without_creating_membership(
    async_client,
    db_session,
):
    creator = await create_user(db_session, email="kurucu@example.com")
    group = await create_group(db_session, creator=creator)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_CONSUMER, "csrf_token": "herhangi-bir-token"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    assert await _membership_count(db_session) == 0


async def test_join_get_and_post_return_404_for_unknown_invite_code(async_client, db_session):
    password = "GucluParola123!"
    user = await create_user(db_session, email="uye@example.com", password=password)
    await _login(async_client, email=user.email, password=password)

    get_resp = await async_client.get("/join/gecersiz-davet-kodu")
    assert get_resp.status_code == 404
    assert get_resp.headers["cache-control"] == "no-store"
    assert INVALID_INVITE_MESSAGE in get_resp.text

    # Obtain a valid session CSRF token from an existing page before POSTing to unknown code.
    form_page = await async_client.get("/groups/new")
    csrf = _extract_form_csrf(form_page.text, "/groups/new")
    post_resp = await async_client.post(
        "/join/gecersiz-davet-kodu",
        data={"role": ROLE_CONSUMER, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert post_resp.status_code == 404
    assert post_resp.headers["cache-control"] == "no-store"
    assert INVALID_INVITE_MESSAGE in post_resp.text
    assert await _membership_count(db_session) == 0


async def test_join_get_shows_group_summary_and_only_consumer_producer_roles(
    async_client,
    db_session,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    user = await create_user(db_session, email="yeni-uye@example.com", password=password)
    group = await create_group(
        db_session,
        creator=creator,
        name="Bahçelievler Grubu",
        pickup_point="7. Cadde Girişi",
        pickup_window_days=5,
        weekdays=(2, 5),
    )

    await _login(async_client, email=user.email, password=password)
    response = await async_client.get(f"/join/{group.invite_code}")
    html = response.text

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "Bahçelievler Grubu" in html
    assert "7. Cadde Girişi" in html
    assert "Salı, Cuma" in html
    assert "5 gün" in html
    assert f'action="/join/{group.invite_code}"' in html
    assert 'value="consumer"' in html
    assert 'value="producer"' in html
    assert 'value="manager"' not in html


async def test_join_post_rejects_missing_or_invalid_csrf_and_preserves_role(
    async_client,
    db_session,
    monkeypatch,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    user = await create_user(db_session, email="uye@example.com", password=password)
    group = await create_group(db_session, creator=creator)

    await _login(async_client, email=user.email, password=password)
    captured = _capture_render_context(monkeypatch)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_PRODUCER, "csrf_token": "hatali-csrf"},
        follow_redirects=False,
    )

    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert captured[-1]["selected_role"] == ROLE_PRODUCER
    assert "Güvenlik doğrulaması" in response.text
    assert await _membership_count(db_session) == 0


@pytest.mark.parametrize(
    ("raw_role", "expected_message"),
    [
        ("", ROLE_REQUIRED_MESSAGE),
        ("   ", ROLE_REQUIRED_MESSAGE),
        (ROLE_MANAGER, ROLE_INVALID_MESSAGE),
        ("admin", ROLE_INVALID_MESSAGE),
        ("uretici", ROLE_INVALID_MESSAGE),
    ],
)
async def test_join_post_rejects_invalid_or_manager_role_with_422(
    async_client,
    db_session,
    monkeypatch,
    raw_role: str,
    expected_message: str,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    user = await create_user(db_session, email="uye@example.com", password=password)
    group = await create_group(db_session, creator=creator)

    await _login(async_client, email=user.email, password=password)
    csrf = await _get_join_csrf(async_client, invite_code=group.invite_code)
    captured = _capture_render_context(monkeypatch)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": raw_role, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert captured[-1]["field_errors"]["role"] == expected_message
    assert expected_message in response.text
    assert await _membership_count(db_session) == 0


async def test_join_post_consumer_joins_directly_as_active_member_k006(async_client, db_session):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    consumer = await create_user(db_session, email="tuketici@example.com", password=password)
    group = await create_group(db_session, creator=creator)

    await _login(async_client, email=consumer.email, password=password)
    csrf = await _get_join_csrf(async_client, invite_code=group.invite_code)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_CONSUMER, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/groups/{group.id}"

    membership = await _get_membership(db_session, user_id=consumer.id, group_id=group.id)
    assert membership is not None
    assert membership.role == ROLE_CONSUMER
    assert membership.status == STATUS_ACTIVE
    assert await is_active_member(db_session, user_id=consumer.id, group_id=group.id) is True
    assert await is_group_manager(db_session, user_id=consumer.id, group_id=group.id) is False


async def test_join_post_producer_starts_pending_and_shows_waiting_status_k006(
    async_client,
    db_session,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    producer = await create_user(db_session, email="uretici@example.com", password=password)
    group = await create_group(db_session, creator=creator, name="Eryaman Grubu")

    await _login(async_client, email=producer.email, password=password)
    csrf = await _get_join_csrf(async_client, invite_code=group.invite_code)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_PRODUCER, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/join/{group.invite_code}"

    membership = await _get_membership(db_session, user_id=producer.id, group_id=group.id)
    assert membership is not None
    assert membership.role == ROLE_PRODUCER
    assert membership.status == STATUS_PENDING
    assert await is_active_member(db_session, user_id=producer.id, group_id=group.id) is False

    follow_up = await async_client.get(f"/join/{group.invite_code}")
    assert follow_up.status_code == 200
    assert "onayı bekleniyor" in follow_up.text
    assert f'action="/join/{group.invite_code}"' not in follow_up.text


@pytest.mark.parametrize("existing_role", [ROLE_MANAGER, ROLE_PRODUCER, ROLE_CONSUMER])
async def test_join_existing_active_member_redirects_on_get_and_conflicts_on_post(
    async_client,
    db_session,
    existing_role: str,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    member = await create_user(
        db_session,
        email=f"aktif-{existing_role}@example.com",
        password=password,
    )
    group = await create_group(db_session, creator=creator)
    await create_membership(
        db_session,
        user=member,
        group=group,
        role=existing_role,
        status=STATUS_ACTIVE,
    )

    await _login(async_client, email=member.email, password=password)

    get_resp = await async_client.get(f"/join/{group.invite_code}", follow_redirects=False)
    assert get_resp.status_code == 303
    assert get_resp.headers["location"] == f"/groups/{group.id}"

    form_page = await async_client.get("/groups/new")
    csrf = _extract_form_csrf(form_page.text, "/groups/new")
    post_resp = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_CONSUMER, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert post_resp.status_code == 409
    assert ALREADY_ACTIVE_MESSAGE in post_resp.text

    membership = await _get_membership(db_session, user_id=member.id, group_id=group.id)
    assert membership is not None
    assert membership.role == existing_role
    assert membership.status == STATUS_ACTIVE
    assert await _membership_count(db_session) == 1


@pytest.mark.parametrize(
    ("existing_status", "expected_conflict_message", "expected_get_fragment"),
    [
        (STATUS_PENDING, ALREADY_PENDING_MESSAGE, "onayı bekleniyor"),
        (STATUS_REJECTED, ALREADY_REJECTED_MESSAGE, "reddedilmiştir"),
    ],
)
async def test_join_existing_pending_or_rejected_member_cannot_reapply(
    async_client,
    db_session,
    existing_status: str,
    expected_conflict_message: str,
    expected_get_fragment: str,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    applicant = await create_user(
        db_session,
        email=f"basvuru-{existing_status}@example.com",
        password=password,
    )
    group = await create_group(db_session, creator=creator)
    await create_membership(
        db_session,
        user=applicant,
        group=group,
        role=ROLE_PRODUCER,
        status=existing_status,
    )

    await _login(async_client, email=applicant.email, password=password)

    get_resp = await async_client.get(f"/join/{group.invite_code}")
    assert get_resp.status_code == 200
    assert expected_get_fragment in get_resp.text
    assert f'action="/join/{group.invite_code}"' not in get_resp.text

    form_page = await async_client.get("/groups/new")
    csrf = _extract_form_csrf(form_page.text, "/groups/new")
    post_resp = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_CONSUMER, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert post_resp.status_code == 409
    assert expected_conflict_message in post_resp.text

    membership = await _get_membership(db_session, user_id=applicant.id, group_id=group.id)
    assert membership is not None
    assert membership.role == ROLE_PRODUCER
    assert membership.status == existing_status
    assert await _membership_count(db_session) == 1


async def test_join_post_handles_concurrent_unique_violation_as_409(
    async_client,
    db_session,
    monkeypatch,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    user = await create_user(db_session, email="yarisan@example.com", password=password)
    group = await create_group(db_session, creator=creator)

    await _login(async_client, email=user.email, password=password)
    csrf = await _get_join_csrf(async_client, invite_code=group.invite_code)

    async def _simulate_unique_violation(self):
        orig = SimpleNamespace(diag=SimpleNamespace(constraint_name="uq_memberships_user_group"))
        raise IntegrityError("INSERT INTO memberships", {}, orig)

    monkeypatch.setattr(AsyncSession, "commit", _simulate_unique_violation)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_CONSUMER, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 409
    assert response.headers["cache-control"] == "no-store"
    assert ALREADY_ACTIVE_MESSAGE in response.text

    monkeypatch.undo()
    assert await _membership_count(db_session) == 0


async def test_join_post_rolls_back_on_database_error_and_returns_500(
    async_client,
    db_session,
    monkeypatch,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    user = await create_user(db_session, email="hata@example.com", password=password)
    group = await create_group(db_session, creator=creator)

    await _login(async_client, email=user.email, password=password)
    csrf = await _get_join_csrf(async_client, invite_code=group.invite_code)

    async def _fail_commit(self):
        raise OperationalError("COMMIT", {}, Exception("simulated db failure"))

    monkeypatch.setattr(AsyncSession, "commit", _fail_commit)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_PRODUCER, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 500
    assert response.headers["cache-control"] == "no-store"
    assert UNEXPECTED_ERROR_MESSAGE in response.text

    monkeypatch.undo()
    assert await _membership_count(db_session) == 0
