"""UC5 Ön Sipariş Ver: simüle ödeme (FR-4.6.19 – FR-4.6.25), 4.10 yetki ve CSRF."""

import logging

import pytest
from sqlalchemy import select, update

from app.errors import CSRF_ERROR_MESSAGE, FORBIDDEN_MESSAGE, NOT_FOUND_MESSAGE
from app.models.memberships import Membership
from app.models.orders import Order
from app.services import harvest_lists as harvest_service
from tests.order_helpers import (
    ALREADY_PAID,
    CANCELLED,
    PAYMENT_SIMULATION,
    element_text,
    form_field_names,
    has_form,
    has_id,
    latest_order_id,
    order_item_rows,
    order_state,
    payment_item_rows,
    post_payment,
)
from tests.test_orders_create import (
    EGG,
    FIXED_NOW,
    TOMATO,
    _csrf,
    _login,
    _post_order,
    _setup_group,
    _setup_list,
)


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


async def _place_order(async_client, db_session, data, *, quantities=None) -> tuple[int, int]:
    """Tüketici açık listeden gerçek akışla sipariş verir; (list_id, order_id)."""
    list_id, item_ids = await _setup_list(db_session, data, items=(TOMATO, EGG))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    response = await _post_order(
        async_client,
        list_id,
        csrf=csrf,
        quantities=quantities or {item_ids[0]: "3", item_ids[1]: "2"},
    )
    assert response.status_code == 303
    return list_id, await latest_order_id(db_session)


async def _set_status(db_session, order_id: int, status: str) -> None:
    payment = "paid" if status in ("paid", "ready_for_pickup", "picked_up") else "unpaid"
    await db_session.execute(
        update(Order).where(Order.id == order_id).values(status=status, payment_status=payment)
    )
    await db_session.commit()


# FR-4.6.19 / FR-4.6.20 ------------------------------------------------------


async def test_payment_page_shows_order(async_client, db_session, fixed_now):
    """FR-4.6.19: ödeme sayfası siparişin ürünlerini, miktarlarını ve toplamını gösterir."""
    data = await _setup_group(db_session)
    _, order_id = await _place_order(async_client, db_session, data)

    response = await async_client.get(f"/orders/{order_id}/payment")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert payment_item_rows(response.text) == await order_item_rows(db_session, order_id)
    # 3 × 25,00 + 2 × 7,50
    assert element_text(response.text, "payment-total") == "90,00 TL"
    assert not has_id(response.text, "payment-error")


async def test_payment_page_is_simulation_without_card_fields(async_client, db_session, fixed_now):
    """FR-4.6.20: simülasyon metni; formda yalnız csrf_token; düğme "Ödemeyi tamamla"."""
    data = await _setup_group(db_session)
    _, order_id = await _place_order(async_client, db_session, data)

    response = await async_client.get(f"/orders/{order_id}/payment")

    action = f"/orders/{order_id}/payment"
    assert element_text(response.text, "payment-simulation") == PAYMENT_SIMULATION
    assert form_field_names(response.text, action) == {"csrf_token"}
    assert element_text(response.text, "payment-items") is not None
    assert '<button type="submit">Ödemeyi tamamla</button>' in response.text


# FR-4.6.21 / FR-4.6.2 / FR-4.10.2 -------------------------------------------


@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("user_key", ["other_consumer", "producer", "manager", "outsider"])
async def test_payment_forbidden_for_others(async_client, db_session, fixed_now, user_key, method):
    """FR-4.6.21: sayfa ve ödeme isteği yalnız sahibine açık; diğerleri 403, durum değişmez."""
    data = await _setup_group(db_session)
    _, order_id = await _place_order(async_client, db_session, data)
    async_client.cookies.clear()
    await _login(async_client, email=data["emails"][user_key])

    if method == "get":
        response = await async_client.get(f"/orders/{order_id}/payment")
    else:
        response = await post_payment(async_client, order_id, csrf=await _csrf(async_client))

    assert response.status_code == 403
    assert FORBIDDEN_MESSAGE in response.text
    assert payment_item_rows(response.text) == {}
    assert await order_state(db_session, order_id) == ("pending_payment", "unpaid")


@pytest.mark.parametrize("method", ["get", "post"])
async def test_payment_unknown_order_404(async_client, db_session, fixed_now, method):
    """FR-4.6.2: bilinmeyen sipariş 404."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["emails"]["consumer"])

    if method == "get":
        response = await async_client.get("/orders/999999/payment")
    else:
        response = await post_payment(async_client, 999999, csrf=await _csrf(async_client))

    assert response.status_code == 404
    assert NOT_FOUND_MESSAGE in response.text


async def test_payment_requires_login(async_client, db_session, fixed_now):
    """Oturumsuz GET girişe (geri dönüş adresiyle), POST düz /login'e yönlenir."""
    data = await _setup_group(db_session)
    _, order_id = await _place_order(async_client, db_session, data)
    async_client.cookies.clear()

    get_response = await async_client.get(f"/orders/{order_id}/payment", follow_redirects=False)
    post_response = await post_payment(async_client, order_id, csrf=None)

    assert get_response.status_code == 303
    assert get_response.headers["location"] == f"/login?next=/orders/{order_id}/payment"
    assert post_response.status_code == 303
    assert post_response.headers["location"] == "/login"
    assert await order_state(db_session, order_id) == ("pending_payment", "unpaid")


async def test_payment_membership_checked_every_request(async_client, db_session, fixed_now):
    """FR-4.10.2: üyelik pasifleşince sahibi de 403 alır (her istekte veritabanından)."""
    data = await _setup_group(db_session)
    _, order_id = await _place_order(async_client, db_session, data)
    await db_session.execute(
        update(Membership)
        .where(Membership.id == data["membership_ids"]["consumer"])
        .values(status="rejected")
    )
    await db_session.commit()

    response = await async_client.get(f"/orders/{order_id}/payment")

    assert response.status_code == 403


# CSRF -----------------------------------------------------------------------


@pytest.mark.parametrize("token", [None, "gecersiz"])
async def test_payment_csrf_403(async_client, db_session, fixed_now, token):
    """CSRF doğrulanamazsa 403 ve yalnız ileti; sipariş ödeme bekliyor kalır."""
    data = await _setup_group(db_session)
    _, order_id = await _place_order(async_client, db_session, data)

    response = await post_payment(async_client, order_id, csrf=token)

    assert response.status_code == 403
    assert element_text(response.text, "payment-error") == CSRF_ERROR_MESSAGE
    assert payment_item_rows(response.text) == {}
    assert not has_form(response.text, f"/orders/{order_id}/payment")
    assert await order_state(db_session, order_id) == ("pending_payment", "unpaid")


# FR-4.6.22 / FR-4.6.25 ------------------------------------------------------


async def test_payment_marks_paid_and_redirects(async_client, db_session, fixed_now):
    """FR-4.6.22, FR-4.6.25: ödeme bekliyor → ödendi (payment_status paid), 303 /orders."""
    data = await _setup_group(db_session)
    _, order_id = await _place_order(async_client, db_session, data)

    response = await post_payment(async_client, order_id, csrf=await _csrf(async_client))

    assert response.status_code == 303
    assert response.headers["location"] == "/orders"
    assert await order_state(db_session, order_id) == ("paid", "paid")


# FR-4.6.23 ------------------------------------------------------------------


async def test_card_data_is_ignored(async_client, db_session, fixed_now, caplog):
    """FR-4.6.23: kart verisi gelse bile işlenmez, saklanmaz, günlüğe yazılmaz."""
    data = await _setup_group(db_session)
    _, order_id = await _place_order(async_client, db_session, data)
    card = {"card_number": "4111111111111111", "cvv": "737", "expiry": "12/30"}
    caplog.set_level(logging.DEBUG)

    response = await post_payment(
        async_client, order_id, csrf=await _csrf(async_client), extra=card
    )

    assert response.status_code == 303
    assert await order_state(db_session, order_id) == ("paid", "paid")
    row = (await db_session.execute(select(Order).where(Order.id == order_id))).scalar_one()
    stored = {str(getattr(row, column.key)) for column in Order.__table__.columns}
    logged = " ".join(record.getMessage() for record in caplog.records)
    for value in card.values():
        assert value not in stored
        assert value not in logged


# FR-4.6.24 ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "message"),
    [
        ("paid", ALREADY_PAID),
        ("ready_for_pickup", ALREADY_PAID),
        ("picked_up", ALREADY_PAID),
        ("cancelled", CANCELLED),
    ],
)
@pytest.mark.parametrize("method", ["get", "post"])
async def test_payment_conflict_409(async_client, db_session, fixed_now, status, message, method):
    """FR-4.6.24, UC5 A10: ödendi/sonraki durum ya da iptal → 409, yalnız ileti."""
    data = await _setup_group(db_session)
    _, order_id = await _place_order(async_client, db_session, data)
    await _set_status(db_session, order_id, status)

    if method == "get":
        response = await async_client.get(f"/orders/{order_id}/payment")
    else:
        response = await post_payment(async_client, order_id, csrf=await _csrf(async_client))

    assert response.status_code == 409
    assert element_text(response.text, "payment-error") == message
    assert payment_item_rows(response.text) == {}
    assert not has_id(response.text, "payment-items")
    assert not has_id(response.text, "payment-total")
    assert not has_form(response.text, f"/orders/{order_id}/payment")
    expected_payment = "unpaid" if status == "cancelled" else "paid"
    assert await order_state(db_session, order_id) == (status, expected_payment)


async def test_second_payment_409(async_client, db_session, fixed_now):
    """FR-4.6.24: ikinci ödeme isteği 409 "zaten yapıldı"."""
    data = await _setup_group(db_session)
    _, order_id = await _place_order(async_client, db_session, data)
    csrf = await _csrf(async_client)

    first = await post_payment(async_client, order_id, csrf=csrf)
    second = await post_payment(async_client, order_id, csrf=csrf)

    assert first.status_code == 303
    assert second.status_code == 409
    assert element_text(second.text, "payment-error") == ALREADY_PAID
