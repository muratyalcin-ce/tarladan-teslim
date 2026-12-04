import re

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.memberships import Membership
from app.permissions import (
    ROLE_CONSUMER,
    ROLE_MANAGER,
    ROLE_PRODUCER,
    STATUS_ACTIVE,
    STATUS_PENDING,
    STATUS_REJECTED,
    is_active_member,
)
from app.services.applications import (
    ALREADY_APPROVED_MESSAGE,
    ALREADY_REJECTED_MESSAGE,
    APPLICATION_NOT_FOUND_MESSAGE,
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


async def test_applications_get_anonymous_redirects_to_login_with_next(async_client, db_session):
    creator = await create_user(db_session, email="kurucu@example.com")
    group = await create_group(db_session, creator=creator)

    response = await async_client.get(
        f"/groups/{group.id}/applications",
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/login?next=/groups/{group.id}/applications"


@pytest.mark.parametrize("action", ["approve", "reject"])
async def test_application_decision_anonymous_redirects_to_login_without_mutation(
    async_client,
    db_session,
    action: str,
):
    creator = await create_user(db_session, email="kurucu@example.com")
    applicant = await create_user(db_session, email="uretici@example.com")
    group = await create_group(db_session, creator=creator)
    application = await create_membership(
        db_session,
        user=applicant,
        group=group,
        role=ROLE_PRODUCER,
        status=STATUS_PENDING,
    )

    response = await async_client.post(
        f"/groups/{group.id}/applications/{application.id}/{action}",
        data={"csrf_token": "herhangi-bir-token"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    reloaded = await _reload_membership(db_session, application.id)
    assert reloaded.status == STATUS_PENDING


@pytest.mark.parametrize(
    ("role", "membership_status"),
    [
        (ROLE_PRODUCER, STATUS_ACTIVE),
        (ROLE_CONSUMER, STATUS_ACTIVE),
        (ROLE_MANAGER, STATUS_PENDING),
        (ROLE_MANAGER, STATUS_REJECTED),
    ],
)
async def test_applications_endpoints_forbid_non_managers(
    async_client,
    db_session,
    role: str,
    membership_status: str,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    actor = await create_user(
        db_session,
        email=f"{role}-{membership_status}@example.com",
        password=password,
    )
    applicant = await create_user(db_session, email="basvuran@example.com")
    group = await create_group(db_session, creator=creator)
    await create_membership(
        db_session,
        user=actor,
        group=group,
        role=role,
        status=membership_status,
    )
    application = await create_membership(
        db_session,
        user=applicant,
        group=group,
        role=ROLE_PRODUCER,
        status=STATUS_PENDING,
    )

    await _login(async_client, email=actor.email, password=password)
    csrf = await _get_session_csrf(async_client)

    get_resp = await async_client.get(f"/groups/{group.id}/applications")
    approve_resp = await async_client.post(
        f"/groups/{group.id}/applications/{application.id}/approve",
        data={"csrf_token": csrf},
    )
    reject_resp = await async_client.post(
        f"/groups/{group.id}/applications/{application.id}/reject",
        data={"csrf_token": csrf},
    )

    assert get_resp.status_code == 403
    assert approve_resp.status_code == 403
    assert reject_resp.status_code == 403
    reloaded = await _reload_membership(db_session, application.id)
    assert reloaded.status == STATUS_PENDING


async def test_applications_get_shows_only_own_group_pending_producers(async_client, db_session):
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    pending_producer = await create_user(
        db_session,
        email="bekleyen-uretici@example.com",
        display_name="Ayşe Çiftçi",
    )
    active_producer = await create_user(
        db_session,
        email="aktif-uretici@example.com",
        display_name="Aktif Üretici",
    )
    rejected_producer = await create_user(
        db_session,
        email="reddedilen-uretici@example.com",
        display_name="Reddedilen Üretici",
    )
    pending_consumer = await create_user(
        db_session,
        email="bekleyen-tuketici@example.com",
        display_name="Bekleyen Tüketici",
    )
    other_group_producer = await create_user(
        db_session,
        email="diger-grup@example.com",
        display_name="Diğer Grup Üreticisi",
    )

    group = await create_group(db_session, creator=manager, name="Çankaya Grubu")
    other_group = await create_group(db_session, creator=manager, name="Eryaman Grubu")
    await create_membership(
        db_session,
        user=manager,
        group=group,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )
    pending_app = await create_membership(
        db_session,
        user=pending_producer,
        group=group,
        role=ROLE_PRODUCER,
        status=STATUS_PENDING,
    )
    await create_membership(
        db_session,
        user=active_producer,
        group=group,
        role=ROLE_PRODUCER,
        status=STATUS_ACTIVE,
    )
    await create_membership(
        db_session,
        user=rejected_producer,
        group=group,
        role=ROLE_PRODUCER,
        status=STATUS_REJECTED,
    )
    await create_membership(
        db_session,
        user=pending_consumer,
        group=group,
        role=ROLE_CONSUMER,
        status=STATUS_PENDING,
    )
    await create_membership(
        db_session,
        user=other_group_producer,
        group=other_group,
        role=ROLE_PRODUCER,
        status=STATUS_PENDING,
    )

    await _login(async_client, email=manager.email, password=password)
    response = await async_client.get(f"/groups/{group.id}/applications")
    html = response.text

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "Çankaya Grubu" in html
    assert "Ayşe Çiftçi" in html
    assert "bekleyen-uretici@example.com" in html
    assert f"/groups/{group.id}/applications/{pending_app.id}/approve" in html
    assert f"/groups/{group.id}/applications/{pending_app.id}/reject" in html
    assert "Aktif Üretici" not in html
    assert "Reddedilen Üretici" not in html
    assert "Bekleyen Tüketici" not in html
    assert "Diğer Grup Üreticisi" not in html


async def test_applications_get_empty_state_for_manager(async_client, db_session):
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    group = await create_group(db_session, creator=manager, name="Sakin Grup")
    await create_membership(
        db_session,
        user=manager,
        group=group,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )

    await _login(async_client, email=manager.email, password=password)
    response = await async_client.get(f"/groups/{group.id}/applications")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "Onay bekleyen üretici başvurusu bulunmuyor." in response.text


@pytest.mark.parametrize("action", ["approve", "reject"])
@pytest.mark.parametrize("is_htmx", [False, True])
async def test_application_decision_rejects_invalid_csrf(
    async_client,
    db_session,
    action: str,
    is_htmx: bool,
):
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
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

    await _login(async_client, email=manager.email, password=password)
    headers = {"HX-Request": "true"} if is_htmx else {}
    response = await async_client.post(
        f"/groups/{group.id}/applications/{application.id}/{action}",
        data={"csrf_token": "hatali-csrf"},
        headers=headers,
        follow_redirects=False,
    )

    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert "Güvenlik doğrulaması" in response.text
    reloaded = await _reload_membership(db_session, application.id)
    assert reloaded.status == STATUS_PENDING


@pytest.mark.parametrize("action", ["approve", "reject"])
async def test_manager_cannot_decide_other_group_or_non_producer_membership(
    async_client,
    db_session,
    action: str,
):
    password = "GucluParola123!"
    manager_a = await create_user(db_session, email="yonetici-a@example.com", password=password)
    manager_b = await create_user(db_session, email="yonetici-b@example.com")
    other_applicant = await create_user(db_session, email="diger-uretici@example.com")
    consumer = await create_user(db_session, email="tuketici@example.com")

    group_a = await create_group(db_session, creator=manager_a, name="Grup A")
    group_b = await create_group(db_session, creator=manager_b, name="Grup B")
    await create_membership(
        db_session,
        user=manager_a,
        group=group_a,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )
    group_b_app = await create_membership(
        db_session,
        user=other_applicant,
        group=group_b,
        role=ROLE_PRODUCER,
        status=STATUS_PENDING,
    )
    consumer_membership = await create_membership(
        db_session,
        user=consumer,
        group=group_a,
        role=ROLE_CONSUMER,
        status=STATUS_PENDING,
    )

    await _login(async_client, email=manager_a.email, password=password)
    csrf = await _get_session_csrf(async_client)

    cross_group_resp = await async_client.post(
        f"/groups/{group_a.id}/applications/{group_b_app.id}/{action}",
        data={"csrf_token": csrf},
    )
    non_producer_resp = await async_client.post(
        f"/groups/{group_a.id}/applications/{consumer_membership.id}/{action}",
        data={"csrf_token": csrf},
    )
    missing_resp = await async_client.post(
        f"/groups/{group_a.id}/applications/999999/{action}",
        data={"csrf_token": csrf},
        headers={"HX-Request": "true"},
    )

    assert cross_group_resp.status_code == 404
    assert non_producer_resp.status_code == 404
    assert missing_resp.status_code == 404
    assert APPLICATION_NOT_FOUND_MESSAGE in missing_resp.text
    assert (await _reload_membership(db_session, group_b_app.id)).status == STATUS_PENDING
    assert (await _reload_membership(db_session, consumer_membership.id)).status == STATUS_PENDING


async def test_approve_producer_application_plain_post_activates_and_redirects(
    async_client,
    db_session,
):
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    applicant = await create_user(
        db_session,
        email="uretici@example.com",
        display_name="Mehmet Üretici",
    )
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

    await _login(async_client, email=manager.email, password=password)
    list_page = await async_client.get(f"/groups/{group.id}/applications")
    approve_action = f"/groups/{group.id}/applications/{application.id}/approve"
    csrf = _extract_form_csrf(list_page.text, approve_action)

    response = await async_client.post(
        approve_action,
        data={"csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/groups/{group.id}/applications"

    reloaded = await _reload_membership(db_session, application.id)
    assert reloaded.status == STATUS_ACTIVE
    assert await is_active_member(db_session, user_id=applicant.id, group_id=group.id) is True

    after_page = await async_client.get(f"/groups/{group.id}/applications")
    assert after_page.status_code == 200
    assert "Mehmet Üretici" not in after_page.text


async def test_approve_producer_application_htmx_returns_updated_row_partial(
    async_client,
    db_session,
):
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    applicant = await create_user(
        db_session,
        email="uretici@example.com",
        display_name="Fatma Üretici",
    )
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

    await _login(async_client, email=manager.email, password=password)
    list_page = await async_client.get(f"/groups/{group.id}/applications")
    approve_action = f"/groups/{group.id}/applications/{application.id}/approve"
    csrf = _extract_form_csrf(list_page.text, approve_action)

    response = await async_client.post(
        approve_action,
        data={"csrf_token": csrf},
        headers={"HX-Request": "true"},
        follow_redirects=False,
    )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "<!doctype html>" not in response.text.lower()
    assert "Fatma Üretici" in response.text
    assert "Onaylandı" in response.text
    assert "/approve" not in response.text
    assert "/reject" not in response.text

    reloaded = await _reload_membership(db_session, application.id)
    assert reloaded.status == STATUS_ACTIVE
    assert await is_active_member(db_session, user_id=applicant.id, group_id=group.id) is True


async def test_reject_producer_application_plain_and_htmx(async_client, db_session):
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    applicant_plain = await create_user(
        db_session,
        email="uretici1@example.com",
        display_name="Ali Bir",
    )
    applicant_htmx = await create_user(
        db_session,
        email="uretici2@example.com",
        display_name="Veli İki",
    )
    group = await create_group(db_session, creator=manager)
    await create_membership(
        db_session,
        user=manager,
        group=group,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )
    app_plain = await create_membership(
        db_session,
        user=applicant_plain,
        group=group,
        role=ROLE_PRODUCER,
        status=STATUS_PENDING,
    )
    app_htmx = await create_membership(
        db_session,
        user=applicant_htmx,
        group=group,
        role=ROLE_PRODUCER,
        status=STATUS_PENDING,
    )

    await _login(async_client, email=manager.email, password=password)
    list_page = await async_client.get(f"/groups/{group.id}/applications")

    plain_action = f"/groups/{group.id}/applications/{app_plain.id}/reject"
    plain_resp = await async_client.post(
        plain_action,
        data={"csrf_token": _extract_form_csrf(list_page.text, plain_action)},
        follow_redirects=False,
    )
    assert plain_resp.status_code == 303
    assert plain_resp.headers["location"] == f"/groups/{group.id}/applications"
    assert (await _reload_membership(db_session, app_plain.id)).status == STATUS_REJECTED
    assert (
        await is_active_member(db_session, user_id=applicant_plain.id, group_id=group.id) is False
    )

    htmx_action = f"/groups/{group.id}/applications/{app_htmx.id}/reject"
    htmx_resp = await async_client.post(
        htmx_action,
        data={"csrf_token": _extract_form_csrf(list_page.text, htmx_action)},
        headers={"HX-Request": "true"},
        follow_redirects=False,
    )
    assert htmx_resp.status_code == 200
    assert "<!doctype html>" not in htmx_resp.text.lower()
    assert "Veli İki" in htmx_resp.text
    assert "Reddedildi" in htmx_resp.text
    assert "/reject" not in htmx_resp.text
    assert (await _reload_membership(db_session, app_htmx.id)).status == STATUS_REJECTED
    assert await is_active_member(db_session, user_id=applicant_htmx.id, group_id=group.id) is False


@pytest.mark.parametrize(
    ("existing_status", "action", "expected_message"),
    [
        (STATUS_ACTIVE, "approve", ALREADY_APPROVED_MESSAGE),
        (STATUS_ACTIVE, "reject", ALREADY_APPROVED_MESSAGE),
        (STATUS_REJECTED, "approve", ALREADY_REJECTED_MESSAGE),
        (STATUS_REJECTED, "reject", ALREADY_REJECTED_MESSAGE),
    ],
)
async def test_already_decided_application_returns_409_without_changing_status(
    async_client,
    db_session,
    existing_status: str,
    action: str,
    expected_message: str,
):
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    applicant = await create_user(
        db_session,
        email=f"kararli-{existing_status}-{action}@example.com",
    )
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
        status=existing_status,
    )

    await _login(async_client, email=manager.email, password=password)
    csrf = await _get_session_csrf(async_client)

    plain_resp = await async_client.post(
        f"/groups/{group.id}/applications/{application.id}/{action}",
        data={"csrf_token": csrf},
    )
    htmx_resp = await async_client.post(
        f"/groups/{group.id}/applications/{application.id}/{action}",
        data={"csrf_token": csrf},
        headers={"HX-Request": "true"},
    )

    assert plain_resp.status_code == 409
    assert expected_message in plain_resp.text
    assert htmx_resp.status_code == 409
    assert expected_message in htmx_resp.text
    assert (await _reload_membership(db_session, application.id)).status == existing_status


@pytest.mark.parametrize("is_htmx", [False, True])
async def test_application_decision_rolls_back_on_database_error(
    async_client,
    db_session,
    monkeypatch,
    is_htmx: bool,
):
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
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

    await _login(async_client, email=manager.email, password=password)
    csrf = await _get_session_csrf(async_client)

    async def _fail_commit(self):
        raise OperationalError("COMMIT", {}, Exception("simulated db error"))

    monkeypatch.setattr(AsyncSession, "commit", _fail_commit)

    headers = {"HX-Request": "true"} if is_htmx else {}
    response = await async_client.post(
        f"/groups/{group.id}/applications/{application.id}/approve",
        data={"csrf_token": csrf},
        headers=headers,
        follow_redirects=False,
    )

    assert response.status_code == 500
    assert response.headers["cache-control"] == "no-store"
    assert UNEXPECTED_ERROR_MESSAGE in response.text

    monkeypatch.undo()
    reloaded = await _reload_membership(db_session, application.id)
    assert reloaded.status == STATUS_PENDING
