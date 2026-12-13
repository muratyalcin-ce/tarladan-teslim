"""UC5 canlı sipariş toplamı (FR-4.6.6)."""

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog_products import CatalogProduct
from app.models.harvest_list_items import HarvestListItem
from app.models.harvest_lists import HarvestList
from app.permissions import ROLE_CONSUMER, ROLE_MANAGER, ROLE_PRODUCER, STATUS_ACTIVE
from app.services.harvest_lists import STATUS_PUBLISHED
from tests.factories import create_group, create_membership, create_user

PASSWORD = "GucluParola123!"


async def _login(client: AsyncClient, *, email: str) -> None:
    page = await client.get("/login")
    assert page.status_code == 200
    token = re.search(
        r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"',
        page.text,
    )
    assert token is not None
    response = await client.post(
        "/login",
        data={"email": email, "password": PASSWORD, "csrf_token": token.group(1)},
        follow_redirects=False,
    )
    assert response.status_code == 303


async def _setup(db_session: AsyncSession) -> dict:
    manager = await create_user(db_session, email="total-manager@example.com", password=PASSWORD)
    group = await create_group(db_session, creator=manager)
    await create_membership(
        db_session, user=manager, group=group, role=ROLE_MANAGER, status=STATUS_ACTIVE
    )

    producer = await create_user(db_session, email="total-producer@example.com", password=PASSWORD)
    producer_membership = await create_membership(
        db_session, user=producer, group=group, role=ROLE_PRODUCER, status=STATUS_ACTIVE
    )
    consumer = await create_user(db_session, email="total-consumer@example.com", password=PASSWORD)
    await create_membership(
        db_session, user=consumer, group=group, role=ROLE_CONSUMER, status=STATUS_ACTIVE
    )

    harvest_list = HarvestList(
        group_id=group.id,
        producer_membership_id=producer_membership.id,
        order_deadline=datetime.now(UTC) + timedelta(days=1),
        status=STATUS_PUBLISHED,
    )
    db_session.add(harvest_list)
    await db_session.commit()
    await db_session.refresh(harvest_list)

    product = CatalogProduct(name="Toplam Domates", unit="kg", is_active=True)
    db_session.add(product)
    await db_session.commit()
    await db_session.refresh(product)

    item = HarvestListItem(
        harvest_list_id=harvest_list.id,
        product_id=product.id,
        unit="kg",
        price=Decimal("25.00"),
        quantity_available=10,
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)

    return {
        "list_id": harvest_list.id,
        "item_id": item.id,
        "producer_email": "total-producer@example.com",
        "consumer_email": "total-consumer@example.com",
    }


async def test_order_total_updates_from_quantity_fields(
    async_client: AsyncClient, db_session: AsyncSession
):
    """FR-4.6.6: the total is computed from the submitted quantities."""
    data = await _setup(db_session)
    await _login(async_client, email=data["consumer_email"])

    response = await async_client.get(
        f"/harvest-lists/{data['list_id']}/order/total",
        params={f"quantity_{data['item_id']}": "3"},
    )

    assert response.status_code == 200
    assert "75,00 TL" in response.text


async def test_order_total_ignores_foreign_quantity_fields(
    async_client: AsyncClient, db_session: AsyncSession
):
    """FR-4.6.14: fields for other items are not part of the total."""
    data = await _setup(db_session)
    await _login(async_client, email=data["consumer_email"])

    response = await async_client.get(
        f"/harvest-lists/{data['list_id']}/order/total",
        params={
            f"quantity_{data['item_id']}": "2",
            "quantity_999999": "50",
        },
    )

    assert response.status_code == 200
    assert "50,00 TL" in response.text


async def test_order_total_invalid_quantity_counts_as_zero(
    async_client: AsyncClient, db_session: AsyncSession
):
    """Invalid live values do not break the page; submit still validates them."""
    data = await _setup(db_session)
    await _login(async_client, email=data["consumer_email"])

    response = await async_client.get(
        f"/harvest-lists/{data['list_id']}/order/total",
        params={f"quantity_{data['item_id']}": "abc"},
    )

    assert response.status_code == 200
    assert "0,00 TL" in response.text


async def test_order_total_requires_consumer(async_client: AsyncClient, db_session: AsyncSession):
    """FR-4.6.1: the live total is available to the list's active consumers only."""
    data = await _setup(db_session)
    await _login(async_client, email=data["producer_email"])

    response = await async_client.get(f"/harvest-lists/{data['list_id']}/order/total")

    assert response.status_code == 403


async def test_order_total_closed_list_conflict(
    async_client: AsyncClient, db_session: AsyncSession
):
    """FR-4.6.3: a closed list does not return a live total."""
    data = await _setup(db_session)
    harvest_list = await db_session.get(HarvestList, data["list_id"])
    assert harvest_list is not None
    harvest_list.order_deadline = datetime.now(UTC) - timedelta(hours=1)
    await db_session.commit()
    await _login(async_client, email=data["consumer_email"])

    response = await async_client.get(
        f"/harvest-lists/{data['list_id']}/order/total",
        params={f"quantity_{data['item_id']}": "1"},
    )

    assert response.status_code == 409


async def test_order_page_has_live_total_attributes(
    async_client: AsyncClient, db_session: AsyncSession
):
    """The total span carries the htmx contract used by the browser."""
    data = await _setup(db_session)
    await _login(async_client, email=data["consumer_email"])

    response = await async_client.get(f"/harvest-lists/{data['list_id']}/order")

    assert response.status_code == 200
    assert f'hx-get="/harvest-lists/{data["list_id"]}/order/total"' in response.text
    assert 'hx-trigger="input changed delay:200ms from:closest form"' in response.text
    assert "hx-include=\"[name^='quantity_']\"" in response.text
    assert 'hx-target="this"' in response.text
    assert 'hx-swap="innerHTML"' in response.text
    assert 'aria-live="polite"' in response.text
