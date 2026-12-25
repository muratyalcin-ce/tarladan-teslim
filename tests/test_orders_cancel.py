"""UC5 Ön Sipariş Ver: okuma anında iptal ve stok geri yazımı (FR-4.6.31 – FR-4.6.33).

Sipariş açık listede gerçek akışla verilir (stok düşer), sonra istek zamanı son
sipariş zamanına taşınır. Eşzamanlı okuma test_orders_concurrency.py'dedir.
"""

from datetime import timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.exc import DataError

from app.errors import UNEXPECTED_ERROR_MESSAGE
from app.models.orders import Order
from app.services import harvest_lists as harvest_service
from app.services import orders as orders_service
from tests.order_helpers import (
    CANCELLED,
    element_text,
    latest_order_id,
    listed_order_ids,
    order_state,
    post_payment,
)
from tests.test_orders_create import (
    CLOSED_MESSAGE,
    FIXED_NOW,
    OPEN_DEADLINE,
    _csrf,
    _element_text,
    _login,
    _post_order,
    _remaining,
    _setup_group,
    _setup_list,
)

ORDERED = 3
INITIAL = 10


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


def _move_time(monkeypatch, now) -> None:
    monkeypatch.setattr(harvest_service, "utc_now", lambda: now)


async def _ordered_setup(async_client, db_session) -> dict:
    """Açık listede 3 birimlik ödeme bekleyen sipariş; kalan 10 → 7."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    response = await _post_order(
        async_client, list_id, csrf=csrf, quantities={item_ids[0]: str(ORDERED)}
    )
    assert response.status_code == 303
    order_id = await latest_order_id(db_session)
    assert await _remaining(db_session, item_ids[0]) == INITIAL - ORDERED
    return {
        **data,
        "list_id": list_id,
        "item_id": item_ids[0],
        "order_id": order_id,
        "csrf": csrf,
    }


# İptalin bağlandığı her istek: (ad, istek, beklenen durum kodu).
async def _get_orders(client, s):
    return await client.get("/orders")


async def _get_payment(client, s):
    return await client.get(f"/orders/{s['order_id']}/payment")


async def _post_payment(client, s):
    return await post_payment(client, s["order_id"], csrf=s["csrf"])


async def _get_list_detail(client, s):
    return await client.get(f"/harvest-lists/{s['list_id']}")


async def _get_group_lists(client, s):
    return await client.get(f"/groups/{s['group_id']}/harvest-lists")


async def _get_order_page(client, s):
    return await client.get(f"/harvest-lists/{s['list_id']}/order")


async def _post_order_page(client, s):
    return await _post_order(client, s["list_id"], csrf=s["csrf"], quantities={s["item_id"]: "1"})


READ_REQUESTS = [
    ("GET /orders", _get_orders, 200),
    ("GET /orders/{id}/payment", _get_payment, 409),
    ("POST /orders/{id}/payment", _post_payment, 409),
    ("GET /harvest-lists/{id}", _get_list_detail, 200),
    ("GET /groups/{gid}/harvest-lists", _get_group_lists, 200),
    ("GET /harvest-lists/{id}/order", _get_order_page, 409),
    ("POST /harvest-lists/{id}/order", _post_order_page, 409),
]


# FR-4.6.31 ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("request_fn", "expected_status"),
    [(fn, status) for _, fn, status in READ_REQUESTS],
    ids=[name for name, _, _ in READ_REQUESTS],
)
async def test_read_cancels_expired_pending_order(
    async_client, db_session, fixed_now, monkeypatch, request_fn, expected_status
):
    """FR-4.6.31: son sipariş zamanı geçince siparişi ya da listeyi okuyan ilk istekte
    ödeme bekleyen sipariş iptal edilir, ayrılan miktar kalana geri yazılır."""
    setup = await _ordered_setup(async_client, db_session)
    _move_time(monkeypatch, OPEN_DEADLINE + timedelta(hours=1))

    response = await request_fn(async_client, setup)

    assert response.status_code == expected_status
    assert await order_state(db_session, setup["order_id"]) == ("cancelled", "unpaid")
    assert await _remaining(db_session, setup["item_id"]) == INITIAL


async def test_payment_read_after_deadline_shows_cancelled(
    async_client, db_session, fixed_now, monkeypatch
):
    """FR-4.6.31, FR-4.6.24: kapanmış listenin ödeme sayfası "iptal edildi" iletisini gösterir."""
    setup = await _ordered_setup(async_client, db_session)
    _move_time(monkeypatch, OPEN_DEADLINE)

    get_response = await _get_payment(async_client, setup)
    post_response = await _post_payment(async_client, setup)

    for response in (get_response, post_response):
        assert response.status_code == 409
        assert element_text(response.text, "payment-error") == CANCELLED


async def test_order_page_after_deadline_still_409(
    async_client, db_session, fixed_now, monkeypatch
):
    """İptal, sipariş sayfasının 409 iletisini değiştirmez (FR-4.6.3)."""
    setup = await _ordered_setup(async_client, db_session)
    _move_time(monkeypatch, OPEN_DEADLINE)

    response = await _get_order_page(async_client, setup)

    assert response.status_code == 409
    assert _element_text(response.text, "order-error") == CLOSED_MESSAGE


async def test_orders_page_shows_cancelled_label(async_client, db_session, fixed_now, monkeypatch):
    """İptal edilen sipariş Siparişlerim'de "İptal edildi", ödeme bağlantısı yok."""
    setup = await _ordered_setup(async_client, db_session)
    _move_time(monkeypatch, OPEN_DEADLINE)

    response = await _get_orders(async_client, setup)

    order_id = setup["order_id"]
    assert listed_order_ids(response.text) == [order_id]
    assert element_text(response.text, f"order-{order_id}-status") == "İptal edildi"
    assert element_text(response.text, f"order-{order_id}-pay") is None


@pytest.mark.parametrize(
    ("offset", "expected_status", "expected_remaining"),
    [
        (timedelta(minutes=-1), "pending_payment", INITIAL - ORDERED),
        (timedelta(0), "cancelled", INITIAL),
    ],
    ids=["one-minute-before", "deadline-instant"],
)
async def test_deadline_boundary(
    async_client,
    db_session,
    fixed_now,
    monkeypatch,
    offset,
    expected_status,
    expected_remaining,
):
    """Liste son sipariş sınırı: now ≥ deadline iptal eder; 1 dk önce iptal yok.

    Sipariş son sipariş zamanına yakın oluşturulmuş gibi created_at ayarlanır;
    30 dakikalık ödeme penceresi bu sınırın önüne geçmez.
    """
    setup = await _ordered_setup(async_client, db_session)
    await db_session.execute(
        update(Order)
        .where(Order.id == setup["order_id"])
        .values(created_at=OPEN_DEADLINE - timedelta(minutes=10))
    )
    await db_session.commit()
    _move_time(monkeypatch, OPEN_DEADLINE + offset)

    response = await _get_orders(async_client, setup)

    assert response.status_code == 200
    assert (await order_state(db_session, setup["order_id"]))[0] == expected_status
    assert await _remaining(db_session, setup["item_id"]) == expected_remaining


async def test_paid_order_not_cancelled(async_client, db_session, fixed_now, monkeypatch):
    """FR-4.6.31: yalnız ödeme bekleyen sipariş iptal edilir; ödenmiş siparişe dokunulmaz."""
    setup = await _ordered_setup(async_client, db_session)
    paid = await _post_payment(async_client, setup)
    assert paid.status_code == 303
    _move_time(monkeypatch, OPEN_DEADLINE + timedelta(days=1))

    response = await _get_orders(async_client, setup)

    order_id = setup["order_id"]
    assert element_text(response.text, f"order-{order_id}-status") == "Ödendi"
    assert await order_state(db_session, order_id) == ("paid", "paid")
    assert await _remaining(db_session, setup["item_id"]) == INITIAL - ORDERED


async def test_second_read_does_not_restore_twice(async_client, db_session, fixed_now, monkeypatch):
    """FR-4.6.31: aynı sipariş iki kez iptal edilmez; stok bir kez geri yazılır."""
    setup = await _ordered_setup(async_client, db_session)
    _move_time(monkeypatch, OPEN_DEADLINE)

    for request_fn in (_get_orders, _get_list_detail, _get_orders):
        assert (await request_fn(async_client, setup)).status_code == 200

    assert await order_state(db_session, setup["order_id"]) == ("cancelled", "unpaid")
    assert await _remaining(db_session, setup["item_id"]) == INITIAL


# FR-4.6.32 ------------------------------------------------------------------


async def test_cancel_is_atomic(async_client, db_session, fixed_now, monkeypatch):
    """FR-4.6.32: geri yazım sırasında hata olursa ne durum ne stok değişir; yanıt 500."""
    setup = await _ordered_setup(async_client, db_session)
    original = orders_service._cancel_locked

    async def _fail_after_write(db, order_ids):
        await original(db, order_ids)
        raise DataError("injected", None, Exception("injected"))

    monkeypatch.setattr(orders_service, "_cancel_locked", _fail_after_write)
    _move_time(monkeypatch, OPEN_DEADLINE)

    response = await _get_orders(async_client, setup)

    assert response.status_code == 500
    assert UNEXPECTED_ERROR_MESSAGE in response.text
    assert await order_state(db_session, setup["order_id"]) == ("pending_payment", "unpaid")
    assert await _remaining(db_session, setup["item_id"]) == INITIAL - ORDERED


# FR-4.6.33 ------------------------------------------------------------------


async def test_no_change_without_read(async_client, db_session, fixed_now, monkeypatch):
    """FR-4.6.33: arka plan işi yok; okuma olmadan deadline geçse de durum değişmez."""
    setup = await _ordered_setup(async_client, db_session)
    _move_time(monkeypatch, OPEN_DEADLINE + timedelta(days=2))

    assert await order_state(db_session, setup["order_id"]) == ("pending_payment", "unpaid")
    assert await _remaining(db_session, setup["item_id"]) == INITIAL - ORDERED
