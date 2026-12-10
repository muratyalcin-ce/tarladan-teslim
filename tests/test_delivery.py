"""UC7 Teslim Listesini Oluştur: GET /harvest-lists/{list_id}/delivery.

FR-4.8.1 – FR-4.8.7 ve sayfanın okuma anında iptali (FR-4.6.31). İşaretleme, teslim
kodu ve bildirim kaydı test_delivery_ready.py dosyasındadır. Siparişler insert_order
ile doğrudan yazılır (stok değişmez); yardımcılar id ya da düz değer döndürür.
"""

import html
import re
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from app.models.memberships import Membership
from app.models.order_items import OrderItem
from app.models.orders import Order
from app.models.users import User
from app.security import build_login_redirect_url
from app.services import harvest_lists as harvest_service
from app.services.harvest_lists import format_price_tr
from tests.order_helpers import (
    element_text,
    form_field_names,
    has_form,
    has_id,
    insert_order,
    order_item_rows,
    order_state,
)
from tests.test_collection import _add_producer
from tests.test_orders_create import (
    CLOSED_DEADLINE,
    EGG,
    FIXED_NOW,
    TOMATO,
    _login,
    _remaining,
    _setup_group,
    _setup_list,
)

EMPTY_MESSAGE = "Bu listede ödenmiş sipariş yok."
READY_BUTTON = "Teslim noktasına bırakıldı"
PRICE = Decimal("25.00")


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


def delivery_url(list_id: int) -> str:
    return f"/harvest-lists/{list_id}/delivery"


def ready_url(order_id: int) -> str:
    return f"/orders/{order_id}/ready"


def delivery_order_ids(page_html: str) -> list[int]:
    """Teslim listesindeki sipariş id'leri, sayfadaki sırayla."""
    return [int(value) for value in re.findall(r'<li id="delivery-order-(\d+)">', page_html)]


def delivery_lines(page_html: str, order_id: int) -> list[str]:
    """Bir siparişin satırındaki ürünler: "Ad: miktar birim"."""
    match = re.search(rf'<ul id="delivery-order-{order_id}-items">(.*?)</ul>', page_html, re.DOTALL)
    assert match is not None, f"items of order {order_id} not found"
    return [
        " ".join(html.unescape(text).split())
        for text in re.findall(r"<li>(.*?)</li>", match.group(1), re.DOTALL)
    ]


async def add_order(
    db_session,
    data: dict,
    *,
    list_id: int,
    item_id: int,
    status: str = "paid",
    pickup_deadline=None,
) -> int:
    """Tüketicinin 2 kg domateslik siparişi; sipariş id'sini döndürür."""
    return await insert_order(
        db_session,
        list_id=list_id,
        membership_id=data["membership_ids"]["consumer"],
        lines=[(item_id, "Domates", "kg", 2, PRICE)],
        status=status,
        pickup_deadline=pickup_deadline,
    )


async def _add_all_statuses(db_session, data, *, list_id: int, item_id: int) -> dict[str, int]:
    """Altı durumdan birer sipariş; {durum: sipariş id}."""
    ids = {}
    for key, status, pickup_deadline in (
        ("pending_payment", "pending_payment", None),
        ("paid", "paid", None),
        ("ready_for_pickup", "ready_for_pickup", FIXED_NOW + timedelta(days=3)),
        ("picked_up", "picked_up", FIXED_NOW + timedelta(days=3)),
        ("not_picked_up", "ready_for_pickup", FIXED_NOW - timedelta(hours=1)),
        ("cancelled", "cancelled", None),
    ):
        ids[key] = await add_order(
            db_session,
            data,
            list_id=list_id,
            item_id=item_id,
            status=status,
            pickup_deadline=pickup_deadline,
        )
    return ids


# FR-4.8.1 / FR-4.8.2 ----------------------------------------------------------


async def test_owner_gets_delivery_list(async_client, db_session, fixed_now):
    """FR-4.8.1: listenin sahibi Üretici teslim listesini açar."""
    data = await _setup_group(db_session)
    list_id, _ = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(delivery_url(list_id))

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("user_key", ["other_producer", "manager", "consumer", "outsider"])
async def test_non_owner_forbidden(async_client, db_session, fixed_now, user_key):
    """FR-4.8.1: liste sahibi olmayan 403 alır; sipariş verisi görünmez."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    await add_order(db_session, data, list_id=list_id, item_id=item_ids[0])
    if user_key == "other_producer":
        email = await _add_producer(db_session, data["group_id"])
    else:
        email = data["emails"][user_key]
    await _login(async_client, email=email)

    response = await async_client.get(delivery_url(list_id))

    assert response.status_code == 403
    assert delivery_order_ids(response.text) == []


async def test_requires_login(async_client, db_session, fixed_now):
    """FR-4.8.1: oturumsuz istek dönüş adresiyle girişe yönlenir."""
    data = await _setup_group(db_session)
    list_id, _ = await _setup_list(db_session, data)

    response = await async_client.get(delivery_url(list_id), follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == build_login_redirect_url(delivery_url(list_id))


async def test_unknown_list_404(async_client, db_session, fixed_now):
    """FR-4.8.2: bilinmeyen liste 404."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(delivery_url(999_999))

    assert response.status_code == 404


# FR-4.8.3 ---------------------------------------------------------------------


async def test_only_paid_orders_listed(async_client, db_session, fixed_now):
    """FR-4.8.3: altı durumdan yalnız ödenmiş dördü, sipariş id sırasıyla birer satır."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    ids = await _add_all_statuses(db_session, data, list_id=list_id, item_id=item_ids[0])
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(delivery_url(list_id))

    assert delivery_order_ids(response.text) == [
        ids["paid"],
        ids["ready_for_pickup"],
        ids["picked_up"],
        ids["not_picked_up"],
    ]


async def test_other_lists_orders_not_listed(async_client, db_session, fixed_now):
    """FR-4.8.3: aynı Üreticinin başka listesindeki sipariş bu listede yer almaz."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    other_list_id, other_item_ids = await _setup_list(db_session, data)
    own = await add_order(db_session, data, list_id=list_id, item_id=item_ids[0])
    await add_order(db_session, data, list_id=other_list_id, item_id=other_item_ids[0])
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(delivery_url(list_id))

    assert delivery_order_ids(response.text) == [own]


# FR-4.8.4 / FR-4.8.5 ----------------------------------------------------------


async def test_row_matches_order_records(async_client, db_session, fixed_now):
    """FR-4.8.4, FR-4.8.5: ad soyad, ürünler, miktarlar, toplam ve durum kayıtlarla birebir."""
    data = await _setup_group(db_session)
    consumer_user_id = await db_session.scalar(
        select(Membership.user_id).where(Membership.id == data["membership_ids"]["consumer"])
    )
    await db_session.execute(
        update(User).where(User.id == consumer_user_id).values(display_name="Ayşe Yılmaz")
    )
    await db_session.commit()
    list_id, item_ids = await _setup_list(db_session, data, items=(TOMATO, EGG))
    order_id = await insert_order(
        db_session,
        list_id=list_id,
        membership_id=data["membership_ids"]["consumer"],
        lines=[
            (item_ids[0], "Domates", "kg", 50, PRICE),
            (item_ids[1], "Yumurta", "adet", 12, Decimal("7.50")),
        ],
        status="paid",
    )
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(delivery_url(list_id))

    prefix = f"delivery-order-{order_id}"
    assert element_text(response.text, f"{prefix}-consumer") == "Ayşe Yılmaz"
    assert delivery_lines(response.text, order_id) == ["Domates: 50 kg", "Yumurta: 12 adet"]
    assert delivery_lines(response.text, order_id) == list(
        (await order_item_rows(db_session, order_id)).values()
    )
    total = await db_session.scalar(select(Order.total_amount).where(Order.id == order_id))
    assert element_text(response.text, f"{prefix}-total") == "1.340,00 TL"
    assert element_text(response.text, f"{prefix}-total") == format_price_tr(total)
    assert element_text(response.text, f"{prefix}-status") == "Ödendi"


async def test_row_uses_order_item_copies(async_client, db_session, fixed_now):
    """FR-4.8.5: ad ve birim katalogdan değil, sipariş anındaki kopyadan okunur."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    order_id = await add_order(db_session, data, list_id=list_id, item_id=item_ids[0])
    await db_session.execute(
        update(OrderItem)
        .where(OrderItem.order_id == order_id)
        .values(product_name="Pembe domates", unit="kasa")
    )
    await db_session.commit()
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(delivery_url(list_id))

    assert delivery_lines(response.text, order_id) == ["Pembe domates: 2 kasa"]


async def test_status_labels(async_client, db_session, fixed_now):
    """FR-4.8.4: durum metinleri; süresi geçmiş sipariş "Alınmadı" görünür."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    ids = await _add_all_statuses(db_session, data, list_id=list_id, item_id=item_ids[0])
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(delivery_url(list_id))

    labels = {
        key: element_text(response.text, f"delivery-order-{ids[key]}-status")
        for key in ("paid", "ready_for_pickup", "picked_up", "not_picked_up")
    }
    assert labels == {
        "paid": "Ödendi",
        "ready_for_pickup": "Teslimata hazır",
        "picked_up": "Teslim edildi",
        "not_picked_up": "Alınmadı",
    }


# FR-4.8.6 ---------------------------------------------------------------------


async def test_button_only_on_paid_rows(async_client, db_session, fixed_now):
    """FR-4.8.6: düğme yalnız ödendi satırında; formda yalnız csrf_token var."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    ids = await _add_all_statuses(db_session, data, list_id=list_id, item_id=item_ids[0])
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(delivery_url(list_id))

    with_form = {key for key, value in ids.items() if has_form(response.text, ready_url(value))}
    assert with_form == {"paid"}
    assert response.text.count(READY_BUTTON) == 1
    assert form_field_names(response.text, ready_url(ids["paid"])) == {"csrf_token"}


# FR-4.8.7 ---------------------------------------------------------------------


@pytest.mark.parametrize("with_unpaid", [False, True], ids=["no-orders", "only-unpaid"])
async def test_empty_message(async_client, db_session, fixed_now, with_unpaid):
    """FR-4.8.7: ödenmiş sipariş yoksa liste yerine ileti gösterilir."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    if with_unpaid:
        for status in ("pending_payment", "cancelled"):
            await add_order(db_session, data, list_id=list_id, item_id=item_ids[0], status=status)
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(delivery_url(list_id))

    assert response.status_code == 200
    assert element_text(response.text, "delivery-empty") == EMPTY_MESSAGE
    assert has_id(response.text, "delivery-list") is False


# FR-4.6.31 --------------------------------------------------------------------


async def test_read_time_cancel(async_client, db_session, fixed_now):
    """FR-4.6.31: kapanmış listenin ödeme bekleyen siparişi bu GET'te iptal edilir."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data, order_deadline=CLOSED_DEADLINE)
    order_id = await add_order(
        db_session, data, list_id=list_id, item_id=item_ids[0], status="pending_payment"
    )
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(delivery_url(list_id))

    assert response.status_code == 200
    assert await order_state(db_session, order_id) == ("cancelled", "unpaid")
    # insert_order stoktan düşmez: 10 + geri yazılan 2.
    assert await _remaining(db_session, item_ids[0]) == 12


# Detay sayfası bağlantısı -----------------------------------------------------


@pytest.mark.parametrize(
    ("user_key", "expected_link"),
    [("producer", True), ("other_producer", False), ("manager", False), ("consumer", False)],
)
async def test_detail_delivery_link(async_client, db_session, fixed_now, user_key, expected_link):
    """FR-4.8.1: "Teslim listesi" bağlantısı yalnız listenin sahibine gösterilir."""
    data = await _setup_group(db_session)
    list_id, _ = await _setup_list(db_session, data)
    if user_key == "other_producer":
        email = await _add_producer(db_session, data["group_id"])
    else:
        email = data["emails"][user_key]
    await _login(async_client, email=email)

    response = await async_client.get(f"/harvest-lists/{list_id}")

    assert response.status_code == 200
    links = re.findall(r'<a id="delivery-link" href="([^"]+)"', response.text)
    assert links == ([delivery_url(list_id)] if expected_link else [])
