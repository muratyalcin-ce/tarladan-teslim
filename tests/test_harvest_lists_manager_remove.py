"""UC4 A10: Grup Yöneticisinin yayındaki listeden uygunsuz kalemi kaldırması.

FR-4.5.30 – FR-4.5.32. Yol: POST /harvest-lists/{list_id}/items/{item_id}/remove
(sahibin .../delete yolundan ayrı).
"""

import html
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog_products import CatalogProduct
from app.models.harvest_list_items import HarvestListItem
from app.models.harvest_lists import HarvestList
from app.models.order_items import OrderItem
from app.models.orders import Order
from app.permissions import ROLE_CONSUMER, ROLE_MANAGER, ROLE_PRODUCER, STATUS_ACTIVE
from app.services import harvest_lists as harvest_service
from app.services.harvest_lists import (
    REMOVE_ORDERED_ITEM_MESSAGE,
    STATUS_DRAFT,
    STATUS_PUBLISHED,
)
from tests.factories import create_group, create_membership, create_user

PASSWORD = "GucluParola123!"
FIXED_NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
OPEN_DEADLINE = FIXED_NOW + timedelta(days=1)
CLOSED_DEADLINE = FIXED_NOW - timedelta(hours=1)


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


def _extract_form_csrf(page_html: str, action: str) -> str:
    form_match = re.search(
        rf'<form[^>]*\saction="{re.escape(action)}"[^>]*>(.*?)</form>',
        page_html,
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


async def _session_csrf(client: AsyncClient) -> str:
    """Oturumun geçerli CSRF belirteci: 403'ün CSRF'den değil yetkiden geldiği görülsün."""
    page = await client.get("/groups/new")
    return _extract_form_csrf(page.text, "/groups/new")


def _error_messages(page_html: str) -> list[str]:
    return [
        html.unescape(text.strip())
        for text in re.findall(
            r'<p[^>]*class="flash flash--error"[^>]*>(.*?)</p>', page_html, re.DOTALL
        )
    ]


def _list_form_actions(page_html: str) -> set[str]:
    """Sayfadaki hasat listesi formlarının action değerleri (üst menüdeki çıkış formu hariç)."""
    return set(re.findall(r'<form[^>]*\saction="(/harvest-lists/[^"]*)"', page_html))


# Yardımcılar ORM nesnesi değil kimlik döndürür: uygulama commit atınca test
# oturumundaki nesneler expire olabilir; sonradan özniteliğe dokunmak async
# oturumda örtük sorgu (MissingGreenlet) demektir.


async def _setup(
    db_session: AsyncSession,
    *,
    status: str = STATUS_PUBLISHED,
    order_deadline: datetime = OPEN_DEADLINE,
) -> dict:
    """Grup, yönetici, iki üretici, tüketici; sahibin listesinde iki kalem."""
    manager = await create_user(db_session, email="manager@example.com", password=PASSWORD)
    group = await create_group(db_session, creator=manager)
    group_id = group.id
    await create_membership(
        db_session, user=manager, group=group, role=ROLE_MANAGER, status=STATUS_ACTIVE
    )
    emails = {"manager": "manager@example.com"}
    membership_ids: dict[str, int] = {}
    for key, role in (
        ("producer", ROLE_PRODUCER),
        ("other_producer", ROLE_PRODUCER),
        ("consumer", ROLE_CONSUMER),
    ):
        email = f"{key}@example.com"
        user = await create_user(db_session, email=email, password=PASSWORD)
        membership = await create_membership(
            db_session, user=user, group=group, role=role, status=STATUS_ACTIVE
        )
        emails[key] = email
        membership_ids[key] = membership.id

    list_id = await _create_list(
        db_session,
        group_id=group_id,
        producer_membership_id=membership_ids["producer"],
        status=status,
        order_deadline=order_deadline,
    )
    item_ids = [
        await _create_item(db_session, list_id=list_id, name=name) for name in ("Domates", "Biber")
    ]
    return {
        "group_id": group_id,
        "emails": emails,
        "membership_ids": membership_ids,
        "list_id": list_id,
        "item_ids": item_ids,
    }


async def _create_list(
    db_session: AsyncSession,
    *,
    group_id: int,
    producer_membership_id: int,
    status: str,
    order_deadline: datetime,
) -> int:
    harvest_list = HarvestList(
        group_id=group_id,
        producer_membership_id=producer_membership_id,
        order_deadline=order_deadline,
        status=status,
    )
    db_session.add(harvest_list)
    await db_session.commit()
    await db_session.refresh(harvest_list)
    return harvest_list.id


async def _create_item(db_session: AsyncSession, *, list_id: int, name: str) -> int:
    product = CatalogProduct(name=f"{name} {list_id}", unit="kg", is_active=True)
    db_session.add(product)
    await db_session.commit()
    await db_session.refresh(product)
    item = HarvestListItem(
        harvest_list_id=list_id,
        product_id=product.id,
        unit="kg",
        price=Decimal("25.00"),
        quantity_available=10,
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)
    return item.id


async def _create_order(
    db_session: AsyncSession, *, list_id: int, consumer_membership_id: int, item_id: int
) -> tuple[int, int]:
    """UC5 kodu yok: sipariş ve kalemi doğrudan veritabanına yazılır; (order_id, order_item_id)."""
    order = Order(
        harvest_list_id=list_id,
        consumer_membership_id=consumer_membership_id,
        status="pending_payment",
        payment_status="unpaid",
        total_amount=Decimal("50.00"),
    )
    db_session.add(order)
    await db_session.commit()
    await db_session.refresh(order)
    order_id = order.id
    order_item = OrderItem(
        order_id=order_id,
        harvest_list_item_id=item_id,
        product_name="Domates",
        unit="kg",
        quantity=2,
        unit_price=Decimal("25.00"),
        line_total=Decimal("50.00"),
    )
    db_session.add(order_item)
    await db_session.commit()
    await db_session.refresh(order_item)
    return order_id, order_item.id


async def _item_ids(db_session: AsyncSession, list_id: int) -> set[int]:
    db_session.expire_all()
    result = await db_session.scalars(
        select(HarvestListItem.id).where(HarvestListItem.harvest_list_id == list_id)
    )
    return set(result)


async def _post_remove(
    client: AsyncClient, *, list_id: int, item_id: int, csrf_token: str | None = None
):
    if csrf_token is None:
        csrf_token = await _session_csrf(client)
    return await client.post(
        f"/harvest-lists/{list_id}/items/{item_id}/remove",
        data={"csrf_token": csrf_token},
        follow_redirects=False,
    )


# FR-4.5.30 ------------------------------------------------------------------


async def test_manager_removes_item_without_orders(async_client, db_session, fixed_now):
    """FR-4.5.30: yönetici, açık yayındaki listede siparişi olmayan kalemi kaldırır."""
    data = await _setup(db_session)
    list_id = data["list_id"]
    removed_id, kept_id = data["item_ids"]
    await _login(async_client, email=data["emails"]["manager"])
    page = await async_client.get(f"/harvest-lists/{list_id}")
    action = f"/harvest-lists/{list_id}/items/{removed_id}/remove"

    response = await _post_remove(
        async_client,
        list_id=list_id,
        item_id=removed_id,
        csrf_token=_extract_form_csrf(page.text, action),
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/harvest-lists/{list_id}"
    assert await _item_ids(db_session, list_id) == {kept_id}


# FR-4.5.31 ------------------------------------------------------------------


async def test_manager_cannot_remove_ordered_item(async_client, db_session, fixed_now):
    """FR-4.5.31: siparişi olan kalem 409 ve nedenini açıklayan ileti; liste ve sipariş değişmez."""
    data = await _setup(db_session)
    list_id = data["list_id"]
    ordered_id, other_id = data["item_ids"]
    order_id, order_item_id = await _create_order(
        db_session,
        list_id=list_id,
        consumer_membership_id=data["membership_ids"]["consumer"],
        item_id=ordered_id,
    )
    await _login(async_client, email=data["emails"]["manager"])

    response = await _post_remove(async_client, list_id=list_id, item_id=ordered_id)

    assert response.status_code == 409
    assert _error_messages(response.text) == [REMOVE_ORDERED_ITEM_MESSAGE]
    assert await _item_ids(db_session, list_id) == {ordered_id, other_id}
    order_row = (
        await db_session.execute(
            select(Order.status, Order.total_amount).where(Order.id == order_id)
        )
    ).one()
    assert (order_row.status, order_row.total_amount) == ("pending_payment", Decimal("50.00"))
    order_item_row = (
        await db_session.execute(
            select(OrderItem.harvest_list_item_id, OrderItem.quantity).where(
                OrderItem.id == order_item_id
            )
        )
    ).one()
    assert (order_item_row.harvest_list_item_id, order_item_row.quantity) == (ordered_id, 2)


# FR-4.5.32 ------------------------------------------------------------------


@pytest.mark.parametrize("user_key", ["producer", "other_producer", "consumer"])
async def test_remove_forbidden_for_non_managers(async_client, db_session, fixed_now, user_key):
    """FR-4.5.32: Grup Yöneticisi dışındakiler (sahip üretici dahil) 403 alır."""
    data = await _setup(db_session)
    list_id = data["list_id"]
    item_id = data["item_ids"][0]
    await _login(async_client, email=data["emails"][user_key])

    response = await _post_remove(async_client, list_id=list_id, item_id=item_id)

    assert response.status_code == 403
    assert await _item_ids(db_session, list_id) == set(data["item_ids"])


@pytest.mark.parametrize(
    ("status", "order_deadline"),
    [(STATUS_PUBLISHED, CLOSED_DEADLINE), (STATUS_PUBLISHED, FIXED_NOW)],
    ids=["after-deadline", "at-deadline"],
)
async def test_remove_on_closed_list_returns_403(
    async_client, db_session, fixed_now, status, order_deadline
):
    """Kapanmış listeyi yönetici göremez (FR-4.5.24): kaldırma 403, liste verisi gösterilmez."""
    data = await _setup(db_session, status=status, order_deadline=order_deadline)
    list_id = data["list_id"]
    await _login(async_client, email=data["emails"]["manager"])

    response = await _post_remove(async_client, list_id=list_id, item_id=data["item_ids"][0])

    assert response.status_code == 403
    assert _list_form_actions(response.text) == set()
    assert await _item_ids(db_session, list_id) == set(data["item_ids"])


async def test_remove_on_draft_list_returns_403(async_client, db_session, fixed_now):
    """Taslağı yalnız sahibi görür (FR-4.5.8): yöneticinin kaldırma isteği 403."""
    data = await _setup(db_session, status=STATUS_DRAFT)
    list_id = data["list_id"]
    await _login(async_client, email=data["emails"]["manager"])

    response = await _post_remove(async_client, list_id=list_id, item_id=data["item_ids"][0])

    assert response.status_code == 403
    assert await _item_ids(db_session, list_id) == set(data["item_ids"])


async def test_remove_item_of_other_list_returns_404(async_client, db_session, fixed_now):
    """Başka listenin kalemi bu listede yoktur: 404, iki liste de değişmez."""
    data = await _setup(db_session)
    list_id = data["list_id"]
    other_list_id = await _create_list(
        db_session,
        group_id=data["group_id"],
        producer_membership_id=data["membership_ids"]["other_producer"],
        status=STATUS_PUBLISHED,
        order_deadline=OPEN_DEADLINE,
    )
    other_item_id = await _create_item(db_session, list_id=other_list_id, name="Patates")
    await _login(async_client, email=data["emails"]["manager"])

    response = await _post_remove(async_client, list_id=list_id, item_id=other_item_id)

    assert response.status_code == 404
    assert await _item_ids(db_session, list_id) == set(data["item_ids"])
    assert await _item_ids(db_session, other_list_id) == {other_item_id}


async def test_remove_unknown_list_returns_404(async_client, db_session, fixed_now):
    """FR-4.5.2: bilinmeyen liste 404."""
    data = await _setup(db_session)
    await _login(async_client, email=data["emails"]["manager"])

    response = await _post_remove(async_client, list_id=999_999, item_id=data["item_ids"][0])

    assert response.status_code == 404


async def test_remove_without_csrf_returns_403(async_client, db_session, fixed_now):
    """Kaldırma CSRF doğrulamalıdır; kalem silinmez."""
    data = await _setup(db_session)
    list_id = data["list_id"]
    await _login(async_client, email=data["emails"]["manager"])

    response = await _post_remove(
        async_client, list_id=list_id, item_id=data["item_ids"][0], csrf_token="gecersiz"
    )

    assert response.status_code == 403
    assert await _item_ids(db_session, list_id) == set(data["item_ids"])


async def test_remove_button_visibility_for_manager_on_open_list(
    async_client, db_session, fixed_now
):
    """Yönetici açık yayındaki listede her kalem için yalnız "Kaldır" formunu görür."""
    data = await _setup(db_session)
    list_id = data["list_id"]
    await _login(async_client, email=data["emails"]["manager"])

    response = await async_client.get(f"/harvest-lists/{list_id}")

    assert response.status_code == 200
    assert _list_form_actions(response.text) == {
        f"/harvest-lists/{list_id}/items/{item_id}/remove" for item_id in data["item_ids"]
    }


@pytest.mark.parametrize("user_key", ["producer", "other_producer", "consumer"])
async def test_remove_button_hidden_for_non_managers(async_client, db_session, fixed_now, user_key):
    """Yönetici dışındakiler açık yayındaki listede "Kaldır" formu görmez."""
    data = await _setup(db_session)
    list_id = data["list_id"]
    await _login(async_client, email=data["emails"][user_key])

    response = await async_client.get(f"/harvest-lists/{list_id}")

    assert response.status_code == 200
    assert _list_form_actions(response.text) == set()
