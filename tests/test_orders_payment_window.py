"""UC5 Ön Sipariş Ver: 30 dakikalık ödeme süresi.

Ödeme sonu, siparişin oluşturulma zamanı + 30 dakika ile listenin son sipariş
zamanından erken olanıdır. Süre dolunca ödeme bekleyen sipariş okuma anında
iptal edilir, stok bir kez geri yazılır; açık listelerde de geçerlidir.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models.orders import Order
from app.services import harvest_lists as harvest_service
from tests.order_helpers import (
    CANCELLED,
    element_text,
    latest_order_id,
    order_state,
    post_payment,
)
from tests.test_orders_create import (
    ACK_REQUIRED_MESSAGE,
    FIXED_NOW,
    TOMATO,
    _csrf,
    _element_text,
    _login,
    _order_count,
    _post_order,
    _remaining,
    _setup_group,
    _setup_list,
)

ORDERED = 3
INITIAL = 10
LIMIT_MESSAGE = "Bu listede ödenmemiş 2 siparişiniz olduğu için yeni sipariş veremezsiniz."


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


async def _pay(client, setup):
    return await post_payment(client, setup["order_id"], csrf=setup["csrf"])


# Ödeme sonu gösterimi ---------------------------------------------------------


async def test_payment_page_shows_payment_window_deadline(async_client, db_session, fixed_now):
    """Ödeme sayfası 30 dakikalık sınırı Türkiye saatinde gösterir."""
    setup = await _ordered_setup(async_client, db_session)

    response = await async_client.get(f"/orders/{setup['order_id']}/payment")

    assert response.status_code == 200
    assert element_text(response.text, "payment-deadline") == "Son ödeme zamanı: 10.12.2026 15:30"


async def test_payment_page_shows_earlier_list_deadline(async_client, db_session, fixed_now):
    """Liste son sipariş zamanı 30 dakikadan önceyse ödeme sonu o zamandır."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(
        db_session, data, order_deadline=FIXED_NOW + timedelta(minutes=10)
    )
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    assert (
        await _post_order(async_client, list_id, csrf=csrf, quantities={item_ids[0]: "1"})
    ).status_code == 303
    order_id = await latest_order_id(db_session)

    response = await async_client.get(f"/orders/{order_id}/payment")

    assert response.status_code == 200
    assert element_text(response.text, "payment-deadline") == "Son ödeme zamanı: 10.12.2026 15:10"


# Sınır ve açık listede okuma anında iptal -------------------------------------


async def test_open_list_payment_window_boundary(async_client, db_session, fixed_now, monkeypatch):
    """29. dakikada bekliyor; tam 30. dakikada açık listede iptal ve stok geri yazılır."""
    setup = await _ordered_setup(async_client, db_session)

    _move_time(monkeypatch, FIXED_NOW + timedelta(minutes=29))
    before = await async_client.get("/orders")
    assert before.status_code == 200
    assert await order_state(db_session, setup["order_id"]) == ("pending_payment", "unpaid")
    assert await _remaining(db_session, setup["item_id"]) == INITIAL - ORDERED

    _move_time(monkeypatch, FIXED_NOW + timedelta(minutes=30))
    at_boundary = await async_client.get(f"/harvest-lists/{setup['list_id']}")
    assert at_boundary.status_code == 200
    assert await order_state(db_session, setup["order_id"]) == ("cancelled", "unpaid")
    assert await _remaining(db_session, setup["item_id"]) == INITIAL
    assert '<span class="harvest-item__remaining">10</span>' in at_boundary.text

    # İkinci ve sonraki okumalar stoğu tekrar artırmaz.
    for path in ("/orders", f"/harvest-lists/{setup['list_id']}/order"):
        assert (await async_client.get(path)).status_code == 200
    assert await _remaining(db_session, setup["item_id"]) == INITIAL


async def _get_orders(client, s):
    return await client.get("/orders")


async def _get_home(client, s):
    return await client.get("/")


async def _get_group_detail(client, s):
    return await client.get(f"/groups/{s['group_id']}")


async def _get_group_lists(client, s):
    return await client.get(f"/groups/{s['group_id']}/harvest-lists")


async def _get_list_detail(client, s):
    return await client.get(f"/harvest-lists/{s['list_id']}")


async def _get_order_page(client, s):
    return await client.get(f"/harvest-lists/{s['list_id']}/order")


async def _get_order_total(client, s):
    return await client.get(
        f"/harvest-lists/{s['list_id']}/order/total",
        params={f"quantity_{s['item_id']}": "2"},
    )


async def _get_collection(client, s):
    return await client.get(f"/harvest-lists/{s['list_id']}/collection")


async def _get_delivery(client, s):
    return await client.get(f"/harvest-lists/{s['list_id']}/delivery")


READ_REQUESTS = [
    ("orders", _get_orders, "consumer", 200),
    ("home", _get_home, "consumer", 200),
    ("group-detail", _get_group_detail, "consumer", 200),
    ("group-lists", _get_group_lists, "consumer", 200),
    ("list-detail", _get_list_detail, "consumer", 200),
    ("order-page", _get_order_page, "consumer", 200),
    ("order-total", _get_order_total, "consumer", 200),
    ("collection", _get_collection, "producer", 200),
    ("delivery", _get_delivery, "producer", 200),
]


@pytest.mark.parametrize(
    ("request_fn", "user_key", "expected_status"),
    [(fn, key, code) for _, fn, key, code in READ_REQUESTS],
    ids=[name for name, _, _, _ in READ_REQUESTS],
)
async def test_open_list_reads_cancel_expired_order(
    async_client,
    db_session,
    fixed_now,
    monkeypatch,
    request_fn,
    user_key,
    expected_status,
):
    """Açık listeyi okuyan her yol 30 dakikası dolan siparişi iptal eder ve stoğu geri yazar."""
    setup = await _ordered_setup(async_client, db_session)
    async_client.cookies.clear()
    await _login(async_client, email=setup["emails"][user_key])
    _move_time(monkeypatch, FIXED_NOW + timedelta(minutes=30))

    response = await request_fn(async_client, setup)

    assert response.status_code == expected_status
    assert await order_state(db_session, setup["order_id"]) == ("cancelled", "unpaid")
    assert await _remaining(db_session, setup["item_id"]) == INITIAL
    if request_fn is _get_list_detail:
        assert '<span class="harvest-item__remaining">10</span>' in response.text
    elif request_fn is _get_order_page:
        assert '<span class="order-item__remaining">10</span>' in response.text
    elif request_fn in (_get_home, _get_group_detail):
        assert "10 kg kaldı" in response.text


async def test_open_list_expiry_persists_on_422(async_client, db_session, fixed_now, monkeypatch):
    """Süre dolan sipariş, istek 422 ile bitse de iptal edilmiş ve stok geri yazılmış kalır."""
    setup = await _ordered_setup(async_client, db_session)
    _move_time(monkeypatch, FIXED_NOW + timedelta(minutes=30))

    response = await _post_order(
        async_client,
        setup["list_id"],
        csrf=setup["csrf"],
        quantities={setup["item_id"]: "2"},
        ack=False,
    )

    assert response.status_code == 422
    assert _element_text(response.text, "withdrawal_ack-error") == ACK_REQUIRED_MESSAGE
    assert await order_state(db_session, setup["order_id"]) == ("cancelled", "unpaid")
    assert await _remaining(db_session, setup["item_id"]) == INITIAL
    assert await _order_count(db_session) == 1


# Ödeme süresi dolmuş siparişi ödeme -------------------------------------------


@pytest.mark.parametrize("method", ["get", "post"])
async def test_expired_order_payment_409_cancels_and_restores_stock(
    async_client, db_session, fixed_now, monkeypatch, method
):
    """Süresi dolmuş siparişi ödeme sayfası/isteği iptal eder, 409 "iptal edildi" döner."""
    setup = await _ordered_setup(async_client, db_session)
    _move_time(monkeypatch, FIXED_NOW + timedelta(minutes=30))

    if method == "get":
        response = await async_client.get(f"/orders/{setup['order_id']}/payment")
    else:
        response = await _pay(async_client, setup)

    assert response.status_code == 409
    assert element_text(response.text, "payment-error") == CANCELLED
    assert await order_state(db_session, setup["order_id"]) == ("cancelled", "unpaid")
    assert await _remaining(db_session, setup["item_id"]) == INITIAL


async def test_paid_order_not_cancelled_by_payment_window(
    async_client, db_session, fixed_now, monkeypatch
):
    """Ödenmiş sipariş 30 dakika geçse de iptal edilmez; stok geri yazılmaz."""
    setup = await _ordered_setup(async_client, db_session)
    assert (await _pay(async_client, setup)).status_code == 303
    _move_time(monkeypatch, FIXED_NOW + timedelta(minutes=31))

    response = await async_client.get("/orders")

    assert response.status_code == 200
    assert await order_state(db_session, setup["order_id"]) == ("paid", "paid")
    assert await _remaining(db_session, setup["item_id"]) == INITIAL - ORDERED
    assert element_text(response.text, f"order-{setup['order_id']}-status") == "Ödendi"


async def test_delivery_ready_on_expired_order_cancels_first(
    async_client, db_session, fixed_now, monkeypatch
):
    """Ödeme süresi dolmuş siparişi teslimata hazırlamak iptal eder ve 409 döner."""
    setup = await _ordered_setup(async_client, db_session)
    async_client.cookies.clear()
    await _login(async_client, email=setup["emails"]["producer"])
    csrf = await _csrf(async_client)
    _move_time(monkeypatch, FIXED_NOW + timedelta(minutes=30))

    response = await async_client.post(
        f"/orders/{setup['order_id']}/ready",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 409
    assert element_text(response.text, "delivery-error") == (
        "Bu sipariş ödenmediği için teslim noktasına bırakılamaz."
    )
    assert await order_state(db_session, setup["order_id"]) == ("cancelled", "unpaid")
    assert await _remaining(db_session, setup["item_id"]) == INITIAL


# Ek: limitin 409/422 öncesi iptal kuralıyla birlikte çalışması -----------------


async def test_limit_409_keeps_expired_cancellation(
    async_client, db_session, fixed_now, monkeypatch
):
    """30 dakikada iki sipariş birlikte iptal edilir; yeni sipariş limit 409 ile reddedilir."""
    data = await _setup_group(db_session)
    list_id, (item_id,) = await _setup_list(db_session, data, items=(TOMATO,))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    for quantity in ("1", "2"):
        assert (
            await _post_order(async_client, list_id, csrf=csrf, quantities={item_id: quantity})
        ).status_code == 303
    order_ids = list(await db_session.scalars(select(Order.id).order_by(Order.id)))
    _move_time(monkeypatch, FIXED_NOW + timedelta(minutes=30))

    response = await _post_order(async_client, list_id, csrf=csrf, quantities={item_id: "3"})

    assert response.status_code == 409
    assert _element_text(response.text, "order-error") == LIMIT_MESSAGE
    for order_id in order_ids:
        assert await order_state(db_session, order_id) == ("cancelled", "unpaid")
    assert await _remaining(db_session, item_id) == INITIAL
    assert await _order_count(db_session) == 2
