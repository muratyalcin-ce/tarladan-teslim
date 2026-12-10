"""UC5 Ön Sipariş Ver: Siparişlerim (FR-4.6.26 – FR-4.6.30)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.users import User
from app.permissions import ROLE_CONSUMER, ROLE_PRODUCER, STATUS_ACTIVE
from app.services import harvest_lists as harvest_service
from tests.factories import create_group, create_membership
from tests.order_helpers import (
    NO_ORDERS,
    element_text,
    has_id,
    insert_order,
    listed_order_ids,
    order_lines,
    pay_link_ids,
)
from tests.test_orders_create import (
    FIXED_NOW,
    _login,
    _setup_group,
    _setup_list,
)

PRICE = Decimal("25.00")


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


def _line(item_id: int, quantity: int = 1, name: str = "Domates") -> tuple:
    return (item_id, name, "kg", quantity, PRICE)


async def _second_group_list(db_session, data: dict) -> tuple[int, int, int]:
    """Aynı tüketicinin ikinci gruptaki üyeliği ve o gruptaki açık liste.

    Dönüş: (consumer_membership_id, list_id, item_id).
    """
    users = {
        row.email: row
        for row in (
            await db_session.scalars(
                select(User).where(
                    User.email.in_([data["emails"]["consumer"], data["emails"]["producer"]])
                )
            )
        )
    }
    consumer = users[data["emails"]["consumer"]]
    producer = users[data["emails"]["producer"]]
    group = await create_group(db_session, creator=producer, name="İkinci Grup")
    consumer_membership = await create_membership(
        db_session, user=consumer, group=group, role=ROLE_CONSUMER, status=STATUS_ACTIVE
    )
    producer_membership = await create_membership(
        db_session, user=producer, group=group, role=ROLE_PRODUCER, status=STATUS_ACTIVE
    )
    consumer_membership_id = consumer_membership.id
    second = {"group_id": group.id, "membership_ids": {"producer": producer_membership.id}}
    list_id, item_ids = await _setup_list(db_session, second)
    return consumer_membership_id, list_id, item_ids[0]


# FR-4.6.26 ------------------------------------------------------------------


async def test_only_own_orders_across_groups(async_client, db_session, fixed_now):
    """FR-4.6.26: bütün gruplardaki Tüketici üyelikleri üzerinden yalnız kendi siparişleri."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    own_first = await insert_order(
        db_session,
        list_id=list_id,
        membership_id=data["membership_ids"]["consumer"],
        lines=[_line(item_ids[0])],
    )
    await insert_order(
        db_session,
        list_id=list_id,
        membership_id=data["membership_ids"]["other_consumer"],
        lines=[_line(item_ids[0])],
    )
    membership_id, second_list_id, second_item_id = await _second_group_list(db_session, data)
    own_second = await insert_order(
        db_session,
        list_id=second_list_id,
        membership_id=membership_id,
        lines=[_line(second_item_id)],
    )
    await _login(async_client, email=data["emails"]["consumer"])

    response = await async_client.get("/orders")

    assert response.status_code == 200
    assert set(listed_order_ids(response.text)) == {own_first, own_second}


@pytest.mark.parametrize("user_key", ["manager", "producer", "outsider"])
async def test_no_orders_shows_empty_message(async_client, db_session, fixed_now, user_key):
    """FR-4.6.26, FR-4.6.30: siparişi olmayan kullanıcı 403 almaz; boş ileti görür."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["emails"][user_key])

    response = await async_client.get("/orders")

    assert response.status_code == 200
    assert element_text(response.text, "orders-empty") == NO_ORDERS
    assert listed_order_ids(response.text) == []
    assert not has_id(response.text, "orders-list")


async def test_orders_requires_login(async_client):
    """Oturumsuz istek girişe yönlenir."""
    response = await async_client.get("/orders", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login?next=/orders"


# FR-4.6.27 ------------------------------------------------------------------


async def test_items_quantities_and_total(async_client, db_session, fixed_now):
    """FR-4.6.27: her siparişte ürünler, miktarlar ve toplam."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(
        db_session,
        data,
        items=(("Domates", "kg", PRICE, 10), ("Yumurta", "adet", Decimal("7.50"), 30)),
    )
    order_id = await insert_order(
        db_session,
        list_id=list_id,
        membership_id=data["membership_ids"]["consumer"],
        lines=[
            (item_ids[0], "Domates", "kg", 3, PRICE),
            (item_ids[1], "Yumurta", "adet", 12, Decimal("7.50")),
        ],
    )
    await _login(async_client, email=data["emails"]["consumer"])

    response = await async_client.get("/orders")

    assert order_lines(response.text, order_id) == ["Domates: 3 kg", "Yumurta: 12 adet"]
    # 3 × 25,00 + 12 × 7,50
    assert element_text(response.text, f"order-{order_id}-total") == "165,00 TL"


async def test_status_labels(async_client, db_session, fixed_now):
    """FR-4.6.27: durum metinleri; "Alınmadı" hesaplanır, sınır anı dolmuş sayılır."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    membership_id = data["membership_ids"]["consumer"]
    cases = [
        ("pending_payment", None, "Ödeme bekliyor"),
        ("paid", None, "Ödendi"),
        ("ready_for_pickup", FIXED_NOW + timedelta(minutes=1), "Teslimata hazır"),
        ("ready_for_pickup", FIXED_NOW, "Alınmadı"),
        ("ready_for_pickup", FIXED_NOW - timedelta(days=1), "Alınmadı"),
        ("picked_up", None, "Teslim edildi"),
        ("cancelled", None, "İptal edildi"),
    ]
    expected = {}
    for status, pickup_deadline, label in cases:
        order_id = await insert_order(
            db_session,
            list_id=list_id,
            membership_id=membership_id,
            lines=[_line(item_ids[0])],
            status=status,
            pickup_deadline=pickup_deadline,
        )
        expected[order_id] = label
    await _login(async_client, email=data["emails"]["consumer"])

    response = await async_client.get("/orders")

    labels = {
        order_id: element_text(response.text, f"order-{order_id}-status")
        for order_id in listed_order_ids(response.text)
    }
    assert labels == expected


# FR-4.6.28 ------------------------------------------------------------------


async def test_newest_first_with_id_tiebreak(async_client, db_session, fixed_now):
    """FR-4.6.28: created_at azalan; eşitlikte id azalan."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    membership_id = data["membership_ids"]["consumer"]
    base = FIXED_NOW - timedelta(hours=3)
    order_ids = []
    for created_at in (base, base + timedelta(hours=1), base, base - timedelta(hours=1)):
        order_ids.append(
            await insert_order(
                db_session,
                list_id=list_id,
                membership_id=membership_id,
                lines=[_line(item_ids[0])],
                created_at=created_at,
            )
        )
    await _login(async_client, email=data["emails"]["consumer"])

    response = await async_client.get("/orders")

    first, newest, same_as_first, oldest = order_ids
    assert listed_order_ids(response.text) == [newest, same_as_first, first, oldest]


# FR-4.6.29 ------------------------------------------------------------------


async def test_pay_link_only_on_pending(async_client, db_session, fixed_now):
    """FR-4.6.29: ödeme bekleyen siparişin satırında ödeme sayfasına bağlantı; diğerlerinde yok."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    membership_id = data["membership_ids"]["consumer"]
    pending = set()
    for status in ("pending_payment", "paid", "pending_payment", "cancelled", "picked_up"):
        order_id = await insert_order(
            db_session,
            list_id=list_id,
            membership_id=membership_id,
            lines=[_line(item_ids[0])],
            status=status,
        )
        if status == "pending_payment":
            pending.add(order_id)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await async_client.get("/orders")

    assert pay_link_ids(response.text) == pending
    for order_id in pending:
        assert f'id="order-{order_id}-pay" href="/orders/{order_id}/payment"' in response.text
