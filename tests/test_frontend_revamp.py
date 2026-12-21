import re

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import harvest_lists as harvest_service
from tests.factories import create_group, create_user
from tests.test_orders_create import FIXED_NOW, TOMATO, _setup_group, _setup_list

PASSWORD = "GucluParola123!"


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


def _csrf(html: str) -> str:
    match = re.search(r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


async def _login(client: AsyncClient, *, email: str) -> None:
    page = await client.get("/login")
    assert page.status_code == 200
    response = await client.post(
        "/login",
        data={"email": email, "password": PASSWORD, "csrf_token": _csrf(page.text)},
        follow_redirects=False,
    )
    assert response.status_code == 303


def test_home_uses_steps_instead_of_role_cards(client):
    response = client.get("/")

    assert response.status_code == 200
    assert "Kimler için?" not in response.text
    assert "role-card" not in response.text
    assert "Nasıl çalışır?" in response.text
    assert "Davet bağlantısını açın" in response.text


async def test_home_quick_access_cards_for_logged_in_user(
    async_client: AsyncClient, db_session: AsyncSession
):
    user = await create_user(db_session, email="home@example.com", password=PASSWORD)
    await _login(async_client, email=user.email)

    response = await async_client.get("/")

    assert response.status_code == 200
    assert 'href="/orders"' in response.text
    assert "Sipariş ve ödeme durumunuzu görün." in response.text
    assert 'href="/notifications"' in response.text
    assert 'href="/pickup"' in response.text
    assert 'class="quick-link__icon"' in response.text


async def test_join_page_renders_role_picker_cards(
    async_client: AsyncClient, db_session: AsyncSession
):
    manager = await create_user(db_session, email="manager@example.com", password=PASSWORD)
    group = await create_group(db_session, creator=manager)
    applicant = await create_user(db_session, email="applicant@example.com", password=PASSWORD)
    await _login(async_client, email=applicant.email)

    response = await async_client.get(f"/join/{group.invite_code}")

    assert response.status_code == 200
    assert 'class="role-picker"' in response.text
    assert 'id="role_consumer"' in response.text
    assert 'id="role_producer"' in response.text
    assert "Hemen katılabilirsiniz" in response.text
    assert "Grup Yöneticisi onayı gerekir" in response.text
    assert "Katılım rolünüzü seçin" in response.text


async def test_order_form_has_quantity_steppers_and_stock_limits(
    async_client: AsyncClient, db_session: AsyncSession, fixed_now
):
    data = await _setup_group(db_session)
    list_id, (item_id,) = await _setup_list(db_session, data, items=(TOMATO,))
    await _login(async_client, email=data["emails"]["consumer"])

    response = await async_client.get(f"/harvest-lists/{list_id}/order")

    assert response.status_code == 200
    assert 'data-quantity-step="-1"' in response.text
    assert 'data-quantity-step="1"' in response.text
    assert f'name="quantity_{item_id}"' in response.text
    assert 'max="10"' in response.text
