import re

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.permissions import (
    ROLE_CONSUMER,
    ROLE_MANAGER,
    ROLE_PRODUCER,
    STATUS_ACTIVE,
    STATUS_PENDING,
    STATUS_REJECTED,
)
from tests.factories import create_group, create_membership, create_user

PASSWORD = "GucluParola123!"


async def _login(async_client: AsyncClient, *, email: str) -> None:
    login_page = await async_client.get("/login")
    match = re.search(
        r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"',
        login_page.text,
    )
    assert match is not None
    response = await async_client.post(
        "/login",
        data={"email": email, "password": PASSWORD, "csrf_token": match.group(1)},
        follow_redirects=False,
    )
    assert response.status_code == 303


async def test_groups_page_anonymous_redirects_to_login(async_client: AsyncClient):
    response = await async_client.get("/groups", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login?next=/groups"


async def test_groups_page_lists_only_active_memberships(
    async_client: AsyncClient, db_session: AsyncSession
):
    user = await create_user(db_session, email="uye@example.com", password=PASSWORD)
    manager_group = await create_group(
        db_session, creator=user, name="Bahçe Grubu", pickup_point="Kızılay"
    )
    producer_group = await create_group(
        db_session, creator=user, name="Üretici Grubu", pickup_point="Beşevler"
    )
    pending_group = await create_group(
        db_session, creator=user, name="Bekleyen Grup", pickup_point="Çayyolu"
    )
    rejected_group = await create_group(
        db_session, creator=user, name="Reddedilen Grup", pickup_point="Batıkent"
    )
    await create_membership(
        db_session, user=user, group=manager_group, role=ROLE_MANAGER, status=STATUS_ACTIVE
    )
    await create_membership(
        db_session, user=user, group=producer_group, role=ROLE_PRODUCER, status=STATUS_ACTIVE
    )
    await create_membership(
        db_session, user=user, group=pending_group, role=ROLE_CONSUMER, status=STATUS_PENDING
    )
    await create_membership(
        db_session, user=user, group=rejected_group, role=ROLE_CONSUMER, status=STATUS_REJECTED
    )
    await _login(async_client, email=user.email)

    response = await async_client.get("/groups")

    assert response.status_code == 200
    assert "Bahçe Grubu" in response.text
    assert "Kızılay" in response.text
    assert "Üretici Grubu" in response.text
    assert "Beşevler" in response.text
    assert f'href="/groups/{manager_group.id}"' in response.text
    assert f'href="/groups/{producer_group.id}"' in response.text
    assert "Bekleyen Grup" not in response.text
    assert "Reddedilen Grup" not in response.text
    assert 'href="/groups/new"' in response.text
    assert 'class="card group-card"' in response.text
    assert 'class="group-card__link"' in response.text


async def test_groups_page_empty_state_offers_create_link(
    async_client: AsyncClient, db_session: AsyncSession
):
    user = await create_user(db_session, email="bos@example.com", password=PASSWORD)
    await _login(async_client, email=user.email)

    response = await async_client.get("/groups")

    assert response.status_code == 200
    assert 'id="groups-empty"' in response.text
    assert "Henüz bir grubunuz yok." in response.text
    assert 'href="/groups/new"' in response.text


async def test_groups_navigation_links_on_home_and_menu(
    async_client: AsyncClient, db_session: AsyncSession
):
    user = await create_user(db_session, email="menu@example.com", password=PASSWORD)
    await _login(async_client, email=user.email)

    home = await async_client.get("/")

    assert home.status_code == 200
    assert 'href="/groups"' in home.text
    assert 'href="/groups/new"' in home.text
    assert "Gruplarım" in home.text
    assert "Grup oluştur" in home.text
    assert 'href="/orders"' in home.text
    assert 'href="/notifications"' in home.text
    assert 'href="/pickup"' in home.text
