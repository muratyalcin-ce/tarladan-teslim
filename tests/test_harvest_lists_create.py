"""UC4 Hasat Listesi Aç, 1. dilim: üretici yetkisi, taslak liste, son sipariş zamanı.

FR-4.4.12, FR-4.4.13, FR-4.5.1 – FR-4.5.9.
"""

import re
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import app.services.harvest_lists as harvest_service
from app.main import app
from app.models.harvest_lists import HarvestList
from app.models.memberships import Membership
from app.permissions import (
    ROLE_CONSUMER,
    ROLE_MANAGER,
    ROLE_PRODUCER,
    STATUS_ACTIVE,
    STATUS_PENDING,
    STATUS_REJECTED,
)
from app.services.harvest_lists import (
    DEADLINE_NOT_FUTURE_MESSAGE,
    DEADLINE_REQUIRED_MESSAGE,
    STATUS_DRAFT,
)
from tests.factories import create_group, create_membership, create_user

PASSWORD = "GucluParola123!"

# İstek anı sabitlenir: 10.12.2026 12:00 UTC = 15:00 Türkiye saati.
FIXED_NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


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


async def _login(client: AsyncClient, *, email: str) -> None:
    login_page = await client.get("/login")
    assert login_page.status_code == 200
    response = await client.post(
        "/login",
        data={
            "email": email,
            "password": PASSWORD,
            "csrf_token": _extract_form_csrf(login_page.text, "/login"),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


async def _setup_group(db_session: AsyncSession) -> dict:
    """Bir grup ve her kullanıcı türünden birer kullanıcı oluşturur."""
    manager = await create_user(db_session, email="yonetici@example.com", password=PASSWORD)
    group = await create_group(db_session, creator=manager)
    await create_membership(
        db_session, user=manager, group=group, role=ROLE_MANAGER, status=STATUS_ACTIVE
    )

    users = {"manager": manager}
    memberships: dict[str, Membership] = {}
    for key, role, status in (
        ("producer", ROLE_PRODUCER, STATUS_ACTIVE),
        ("other_producer", ROLE_PRODUCER, STATUS_ACTIVE),
        ("pending_producer", ROLE_PRODUCER, STATUS_PENDING),
        ("rejected_producer", ROLE_PRODUCER, STATUS_REJECTED),
        ("consumer", ROLE_CONSUMER, STATUS_ACTIVE),
    ):
        user = await create_user(db_session, email=f"{key}@example.com", password=PASSWORD)
        users[key] = user
        memberships[key] = await create_membership(
            db_session, user=user, group=group, role=role, status=status
        )

    users["outsider"] = await create_user(
        db_session, email="disaridan@example.com", password=PASSWORD
    )
    return {"group": group, "users": users, "memberships": memberships}


async def _create_list(
    db_session: AsyncSession,
    *,
    membership: Membership,
    order_deadline: datetime = datetime(2026, 12, 20, 15, 0, tzinfo=UTC),
) -> HarvestList:
    harvest_list = HarvestList(
        group_id=membership.group_id,
        producer_membership_id=membership.id,
        order_deadline=order_deadline,
        status=STATUS_DRAFT,
    )
    db_session.add(harvest_list)
    await db_session.commit()
    await db_session.refresh(harvest_list)
    return harvest_list


async def _count_lists(db_session: AsyncSession) -> int:
    return await db_session.scalar(select(func.count()).select_from(HarvestList))


async def _reload_list(db_session: AsyncSession, list_id: int) -> HarvestList:
    db_session.expire_all()
    return await db_session.scalar(select(HarvestList).where(HarvestList.id == list_id))


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


async def _post_new(client: AsyncClient, *, group_id: int, order_deadline: str):
    action = f"/groups/{group_id}/harvest-lists/new"
    page = await client.get(action)
    assert page.status_code == 200
    return await client.post(
        action,
        data={
            "order_deadline": order_deadline,
            "csrf_token": _extract_form_csrf(page.text, action),
        },
        follow_redirects=False,
    )


# FR-4.5.1 -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("user_key", "expected_status"),
    [
        ("producer", 200),
        ("pending_producer", 403),
        ("consumer", 403),
        ("manager", 403),
        ("outsider", 403),
    ],
)
async def test_new_page_access_by_user_type(async_client, db_session, user_key, expected_status):
    """FR-4.5.1: oluşturma sayfası yalnız aktif üreticiye açıktır."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["users"][user_key].email)

    response = await async_client.get(f"/groups/{data['group'].id}/harvest-lists/new")

    assert response.status_code == expected_status


# FR-4.5.2 -------------------------------------------------------------------


async def test_unknown_group_returns_404(async_client, db_session):
    """FR-4.5.2: bilinmeyen grup 404."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["users"]["producer"].email)

    response = await async_client.get("/groups/999999/harvest-lists/new")

    assert response.status_code == 404


async def test_unknown_harvest_list_returns_404(async_client, db_session):
    """FR-4.5.2: bilinmeyen hasat listesi 404."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["users"]["producer"].email)

    response = await async_client.get("/harvest-lists/999999")

    assert response.status_code == 404


# FR-4.5.3 -------------------------------------------------------------------


async def test_new_page_has_deadline_field(async_client, db_session):
    """FR-4.5.3: formda son sipariş tarihi ve saati alanı vardır."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["users"]["producer"].email)

    response = await async_client.get(f"/groups/{data['group'].id}/harvest-lists/new")

    assert response.status_code == 200
    field = re.search(r'<input[^>]*name="order_deadline"[^>]*>', response.text)
    assert field is not None
    assert 'type="datetime-local"' in field.group(0)
    assert '<label for="order_deadline">Son sipariş tarihi ve saati</label>' in response.text


# FR-4.5.4 -------------------------------------------------------------------


async def test_deadline_is_stored_in_utc(async_client, db_session, fixed_now):
    """FR-4.5.4: 18:00 (UTC+03:00) girişi 15:00 UTC olarak saklanır."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["users"]["producer"].email)

    response = await _post_new(
        async_client, group_id=data["group"].id, order_deadline="2026-12-20T18:00"
    )

    assert response.status_code == 303
    stored = await db_session.scalar(select(HarvestList))
    assert stored.order_deadline == datetime(2026, 12, 20, 15, 0, tzinfo=UTC)


# FR-4.5.5 -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("order_deadline", "expected_message"),
    [
        ("", DEADLINE_REQUIRED_MESSAGE),
        ("2026-12-10T14:59", DEADLINE_NOT_FUTURE_MESSAGE),  # geçmiş
        ("2026-12-10T15:00", DEADLINE_NOT_FUTURE_MESSAGE),  # istek anı
    ],
    ids=["bos", "gecmis", "istek-ani"],
)
async def test_invalid_deadline_returns_422(
    async_client, db_session, fixed_now, order_deadline, expected_message
):
    """FR-4.5.5: boş, geçmiş ya da şimdiki zaman 422 ve Türkçe alan hatası alır."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["users"]["producer"].email)

    response = await _post_new(
        async_client, group_id=data["group"].id, order_deadline=order_deadline
    )

    assert response.status_code == 422
    assert f'id="order_deadline-error" class="auth-form__error">{expected_message}' in (
        response.text
    )
    assert await _count_lists(db_session) == 0


async def test_deadline_one_minute_after_request_is_accepted(async_client, db_session, fixed_now):
    """FR-4.5.5: istek anından 1 dakika sonrası kabul edilir."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["users"]["producer"].email)

    response = await _post_new(
        async_client, group_id=data["group"].id, order_deadline="2026-12-10T15:01"
    )

    assert response.status_code == 303
    assert await _count_lists(db_session) == 1


# FR-4.5.6 / FR-4.5.7 --------------------------------------------------------


async def test_valid_form_creates_draft_owned_by_producer(async_client, db_session, fixed_now):
    """FR-4.5.6: liste taslak ve isteği yapan üreticinin sahipliğinde oluşur."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["users"]["producer"].email)

    response = await _post_new(
        async_client, group_id=data["group"].id, order_deadline="2026-12-20T18:00"
    )

    assert response.status_code == 303
    stored = await db_session.scalar(select(HarvestList))
    assert stored.status == STATUS_DRAFT
    assert stored.producer_membership_id == data["memberships"]["producer"].id
    assert stored.group_id == data["group"].id


async def test_creation_redirects_to_list_page(async_client, db_session, fixed_now):
    """FR-4.5.7: oluşturmadan sonra /harvest-lists/{list_id} sayfasına yönlendirilir."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["users"]["producer"].email)

    response = await _post_new(
        async_client, group_id=data["group"].id, order_deadline="2026-12-20T18:00"
    )

    stored = await db_session.scalar(select(HarvestList))
    assert response.status_code == 303
    assert response.headers["location"] == f"/harvest-lists/{stored.id}"

    detail = await async_client.get(response.headers["location"])
    assert detail.status_code == 200
    assert "20.12.2026 18:00" in detail.text


# FR-4.5.8 -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("user_key", "expected_status"),
    [
        ("producer", 200),
        ("other_producer", 403),
        ("manager", 403),
        ("consumer", 403),
    ],
)
async def test_draft_list_visibility(async_client, db_session, user_key, expected_status):
    """FR-4.5.8: taslak liste yalnız sahibi olan üreticiye gösterilir."""
    data = await _setup_group(db_session)
    harvest_list = await _create_list(db_session, membership=data["memberships"]["producer"])
    await _login(async_client, email=data["users"][user_key].email)

    response = await async_client.get(f"/harvest-lists/{harvest_list.id}")

    assert response.status_code == expected_status


# FR-4.5.9 -------------------------------------------------------------------


async def _post_deadline(client: AsyncClient, *, list_id: int, order_deadline: str):
    page = await client.get(f"/harvest-lists/{list_id}")
    assert page.status_code == 200
    action = f"/harvest-lists/{list_id}/deadline"
    return await client.post(
        action,
        data={
            "order_deadline": order_deadline,
            "csrf_token": _extract_form_csrf(page.text, action),
        },
        follow_redirects=False,
    )


async def test_draft_deadline_can_be_updated(async_client, db_session, fixed_now):
    """FR-4.5.9: taslakta son sipariş zamanı aynı kurallarla değiştirilebilir."""
    data = await _setup_group(db_session)
    harvest_list = await _create_list(db_session, membership=data["memberships"]["producer"])
    await _login(async_client, email=data["users"]["producer"].email)

    response = await _post_deadline(
        async_client, list_id=harvest_list.id, order_deadline="2026-12-22T09:30"
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/harvest-lists/{harvest_list.id}"
    updated = await _reload_list(db_session, harvest_list.id)
    assert updated.order_deadline == datetime(2026, 12, 22, 6, 30, tzinfo=UTC)


async def test_draft_deadline_update_rejects_past_time(async_client, db_session, fixed_now):
    """FR-4.5.9: geçmiş zaman 422 alır ve eski değer korunur."""
    data = await _setup_group(db_session)
    original = datetime(2026, 12, 20, 15, 0, tzinfo=UTC)
    harvest_list = await _create_list(
        db_session, membership=data["memberships"]["producer"], order_deadline=original
    )
    await _login(async_client, email=data["users"]["producer"].email)

    response = await _post_deadline(
        async_client, list_id=harvest_list.id, order_deadline="2026-12-09T10:00"
    )

    assert response.status_code == 422
    assert DEADLINE_NOT_FUTURE_MESSAGE in response.text
    updated = await _reload_list(db_session, harvest_list.id)
    assert updated.order_deadline == original


# FR-4.4.12 / FR-4.4.13 ------------------------------------------------------


async def test_approved_producer_gains_access_on_next_request(async_client, db_session):
    """FR-4.4.12: onaylanan üretici bir sonraki istekten itibaren yetkilidir."""
    data = await _setup_group(db_session)
    group_id = data["group"].id
    pending = data["memberships"]["pending_producer"]

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as producer_client:
        await _login(producer_client, email=data["users"]["pending_producer"].email)
        before = await producer_client.get(f"/groups/{group_id}/harvest-lists/new")
        assert before.status_code == 403

        await _login(async_client, email=data["users"]["manager"].email)
        applications = await async_client.get(f"/groups/{group_id}/applications")
        approve_action = f"/groups/{group_id}/applications/{pending.id}/approve"
        approved = await async_client.post(
            approve_action,
            data={"csrf_token": _extract_form_csrf(applications.text, approve_action)},
            follow_redirects=False,
        )
        assert approved.status_code == 303

        after = await producer_client.get(f"/groups/{group_id}/harvest-lists/new")
        assert after.status_code == 200


@pytest.mark.parametrize("user_key", ["pending_producer", "rejected_producer"])
async def test_pending_or_rejected_producer_is_forbidden(async_client, db_session, user_key):
    """FR-4.4.13: onay bekleyen ya da reddedilmiş üretici 403 alır."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["users"][user_key].email)

    response = await async_client.get(f"/groups/{data['group'].id}/harvest-lists/new")

    assert response.status_code == 403


# CSRF -----------------------------------------------------------------------


async def test_create_with_invalid_csrf_is_rejected(async_client, db_session, fixed_now):
    """Geçersiz CSRF belirteciyle liste oluşmaz."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["users"]["producer"].email)

    response = await async_client.post(
        f"/groups/{data['group'].id}/harvest-lists/new",
        data={"order_deadline": "2026-12-20T18:00", "csrf_token": "gecersiz"},
        follow_redirects=False,
    )

    assert response.status_code == 403
    assert await _count_lists(db_session) == 0


async def test_update_with_invalid_csrf_is_rejected(async_client, db_session, fixed_now):
    """Geçersiz CSRF belirteciyle son sipariş zamanı değişmez."""
    data = await _setup_group(db_session)
    original = datetime(2026, 12, 20, 15, 0, tzinfo=UTC)
    harvest_list = await _create_list(
        db_session, membership=data["memberships"]["producer"], order_deadline=original
    )
    await _login(async_client, email=data["users"]["producer"].email)

    response = await async_client.post(
        f"/harvest-lists/{harvest_list.id}/deadline",
        data={"order_deadline": "2026-12-22T09:30", "csrf_token": "gecersiz"},
        follow_redirects=False,
    )

    assert response.status_code == 403
    updated = await _reload_list(db_session, harvest_list.id)
    assert updated.order_deadline == original
