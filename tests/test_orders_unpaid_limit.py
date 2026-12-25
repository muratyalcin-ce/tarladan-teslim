"""UC5 Ön Sipariş Ver: liste başına en çok 2 ödenmemiş sipariş kuralı."""

import pytest
from sqlalchemy import select

from app.errors import CSRF_ERROR_MESSAGE
from app.models.orders import Order
from app.services import harvest_lists as harvest_service
from tests.order_helpers import (
    element_text,
    latest_order_id,
    order_state,
    post_payment,
)
from tests.test_orders_create import (
    CLOSED_MESSAGE,
    EGG,
    FIXED_NOW,
    OPEN_DEADLINE,
    TOMATO,
    _csrf,
    _element_text,
    _input_value,
    _login,
    _order_count,
    _post_order,
    _remaining,
    _setup_group,
    _setup_list,
)

INITIAL = 10
LIMIT_MESSAGE = "Bu listede ödenmemiş 2 siparişiniz olduğu için yeni sipariş veremezsiniz."


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


def _move_time(monkeypatch, now) -> None:
    monkeypatch.setattr(harvest_service, "utc_now", lambda: now)


async def _place(client, list_id: int, item_id: int, csrf: str, quantity: str = "1"):
    return await _post_order(client, list_id, csrf=csrf, quantities={item_id: quantity})


async def _two_orders(client, list_id: int, item_id: int, csrf: str) -> None:
    assert (await _place(client, list_id, item_id, csrf, "1")).status_code == 303
    assert (await _place(client, list_id, item_id, csrf, "2")).status_code == 303


async def test_third_unpaid_order_rejected_and_values_preserved(
    async_client, db_session, fixed_now
):
    """İki ödenmemiş siparişten sonra üçüncü 409; girilen değerler ve toplam korunur."""
    data = await _setup_group(db_session)
    list_id, (item_id,) = await _setup_list(db_session, data, items=(TOMATO,))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    await _two_orders(async_client, list_id, item_id, csrf)
    assert await _remaining(db_session, item_id) == 7

    response = await _place(async_client, list_id, item_id, csrf, "3")

    assert response.status_code == 409
    assert _element_text(response.text, "order-error") == LIMIT_MESSAGE
    assert _input_value(response.text, f"quantity_{item_id}") == "3"
    assert _element_text(response.text, "order-total") == "75,00 TL"
    assert "Siparişi ver" not in response.text
    assert await _order_count(db_session) == 2
    assert await _remaining(db_session, item_id) == 7


async def test_order_page_at_limit_shows_message_and_hides_submit(
    async_client, db_session, fixed_now
):
    """GET sipariş sayfası limitte 200 döner, iletiyi gösterir ve gönder düğmesini gizler."""
    data = await _setup_group(db_session)
    list_id, (item_id,) = await _setup_list(db_session, data, items=(TOMATO,))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    await _two_orders(async_client, list_id, item_id, csrf)

    response = await async_client.get(f"/harvest-lists/{list_id}/order")

    assert response.status_code == 200
    assert _element_text(response.text, "order-error") == LIMIT_MESSAGE
    assert "Siparişi ver" not in response.text
    assert f'name="quantity_{item_id}"' in response.text
    assert '<span class="order-item__remaining">7</span>' in response.text


async def test_cancelled_for_non_payment_still_counts(
    async_client, db_session, fixed_now, monkeypatch
):
    """Ödenmemişken iptal edilen siparişler de limitte sayılır."""
    data = await _setup_group(db_session)
    list_id, (item_id,) = await _setup_list(db_session, data, items=(TOMATO,))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    await _two_orders(async_client, list_id, item_id, csrf)
    _move_time(monkeypatch, FIXED_NOW + (OPEN_DEADLINE - FIXED_NOW) / 2)
    assert (await async_client.get("/orders")).status_code == 200
    order_ids = list(await db_session.scalars(select(Order.id).order_by(Order.id)))
    for order_id in order_ids:
        assert await order_state(db_session, order_id) == ("cancelled", "unpaid")
    assert await _remaining(db_session, item_id) == INITIAL

    page = await async_client.get(f"/harvest-lists/{list_id}/order")
    post = await _place(async_client, list_id, item_id, csrf, "1")

    assert page.status_code == 200
    assert _element_text(page.text, "order-error") == LIMIT_MESSAGE
    assert post.status_code == 409
    assert _element_text(post.text, "order-error") == LIMIT_MESSAGE
    assert await _order_count(db_session) == 2


async def test_paid_orders_do_not_count(async_client, db_session, fixed_now):
    """Ödenmiş siparişler sayılmaz; iki ödemeden sonra yeniden iki sipariş verilebilir."""
    data = await _setup_group(db_session)
    list_id, (item_id,) = await _setup_list(db_session, data, items=(TOMATO,))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    for _ in range(2):
        assert (await _place(async_client, list_id, item_id, csrf)).status_code == 303
        order_id = await latest_order_id(db_session)
        assert (await post_payment(async_client, order_id, csrf=csrf)).status_code == 303
        assert await order_state(db_session, order_id) == ("paid", "paid")

    third = await _place(async_client, list_id, item_id, csrf)
    fourth = await _place(async_client, list_id, item_id, csrf)
    fifth = await _place(async_client, list_id, item_id, csrf)

    assert (third.status_code, fourth.status_code, fifth.status_code) == (303, 303, 409)
    assert _element_text(fifth.text, "order-error") == LIMIT_MESSAGE
    assert await _order_count(db_session) == 4
    assert await _remaining(db_session, item_id) == INITIAL - 4


async def test_other_list_and_other_consumer_unaffected(async_client, db_session, fixed_now):
    """Limit aynı liste ve aynı tüketiciyle sınırlıdır."""
    data = await _setup_group(db_session)
    list_id, (item_id,) = await _setup_list(db_session, data, items=(TOMATO,))
    other_list_id, (other_item_id,) = await _setup_list(db_session, data, items=(TOMATO,))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    await _two_orders(async_client, list_id, item_id, csrf)
    assert (await _place(async_client, list_id, item_id, csrf)).status_code == 409

    async_client.cookies.clear()
    await _login(async_client, email=data["emails"]["other_consumer"])
    other_csrf = await _csrf(async_client)
    other_consumer_same_list = await _place(async_client, list_id, item_id, other_csrf)

    async_client.cookies.clear()
    await _login(async_client, email=data["emails"]["consumer"])
    same_consumer_other_list = await _place(
        async_client, other_list_id, other_item_id, await _csrf(async_client)
    )

    assert other_consumer_same_list.status_code == 303
    assert same_consumer_other_list.status_code == 303
    assert await _order_count(db_session) == 4


async def test_limit_checked_before_validation_and_stock(async_client, db_session, fixed_now):
    """Limit, biçim doğrulamasından ve stok kontrolünden önce 409 döner; değerler korunur."""
    data = await _setup_group(db_session)
    list_id, (item_id, _) = await _setup_list(db_session, data, items=(TOMATO, EGG))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    await _two_orders(async_client, list_id, item_id, csrf)

    missing_ack = await _post_order(
        async_client,
        list_id,
        csrf=csrf,
        quantities={item_id: "3"},
        ack=False,
    )
    over_stock = await _place(async_client, list_id, item_id, csrf, "99")

    for response in (missing_ack, over_stock):
        assert response.status_code == 409
        assert _element_text(response.text, "order-error") == LIMIT_MESSAGE
        assert _element_text(response.text, f"quantity_{item_id}-error") is None
    assert _input_value(over_stock.text, f"quantity_{item_id}") == "99"
    assert await _order_count(db_session) == 2
    assert await _remaining(db_session, item_id) == 7


async def test_csrf_checked_before_limit(async_client, db_session, fixed_now):
    """Geçersiz CSRF, limite ulaşılmış olsa da 403 CSRF iletisi döner."""
    data = await _setup_group(db_session)
    list_id, (item_id,) = await _setup_list(db_session, data, items=(TOMATO,))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    await _two_orders(async_client, list_id, item_id, csrf)

    response = await _place(async_client, list_id, item_id, "bozuk", "3")

    assert response.status_code == 403
    assert _element_text(response.text, "order-error") == CSRF_ERROR_MESSAGE
    assert await _order_count(db_session) == 2


async def test_closed_list_checked_before_limit(async_client, db_session, fixed_now, monkeypatch):
    """Kapanmış liste limitten önce 409 kapalı listesi iletisi döner; iptal kalıcıdır."""
    data = await _setup_group(db_session)
    list_id, (item_id,) = await _setup_list(db_session, data, items=(TOMATO,))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    await _two_orders(async_client, list_id, item_id, csrf)
    _move_time(monkeypatch, OPEN_DEADLINE)

    page = await async_client.get(f"/harvest-lists/{list_id}/order")
    post = await _place(async_client, list_id, item_id, csrf)

    for response in (page, post):
        assert response.status_code == 409
        assert _element_text(response.text, "order-error") == CLOSED_MESSAGE
    order_ids = list(await db_session.scalars(select(Order.id).order_by(Order.id)))
    for order_id in order_ids:
        assert await order_state(db_session, order_id) == ("cancelled", "unpaid")
    assert await _remaining(db_session, item_id) == INITIAL
    assert await _order_count(db_session) == 2
    assert element_text(post.text, "order-error") == CLOSED_MESSAGE
