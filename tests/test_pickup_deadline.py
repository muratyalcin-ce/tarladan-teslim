"""UC8 Teslimi İşaretle: alma süresi kuralları.

FR-4.9.20 (süre kısmı), FR-4.9.21, FR-4.9.23, FR-4.9.24, FR-4.10.17. Grup Yöneticisinin
"Alınmadı" sayfası test_uncollected.py dosyasındadır. Yardımcılar id ya da düz değer döndürür.
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.models.notifications import Notification
from app.models.orders import Order
from app.services import harvest_lists as harvest_service
from app.services.notifications import list_user_notifications
from tests.order_helpers import element_text, has_form, has_id, order_state
from tests.test_delivery import delivery_order_ids, delivery_url, ready_url
from tests.test_orders_create import _login
from tests.test_pickup import CODE, DEADLINE, OTHER_CODE, add_ready_order, setup_pickup

MINUTE = timedelta(minutes=1)
DAY = timedelta(hours=24)
# DEADLINE 17.12.2026 12.00 UTC, Türkiye'de 15.00'tir.
REMINDER = "Hatırlatma: alma süresi 17.12.2026 15:00 tarihinde bitiyor."


def set_now(monkeypatch, now: datetime) -> None:
    monkeypatch.setattr(harvest_service, "utc_now", lambda: now)


async def notification_of(db_session, order_id: int) -> tuple[int, int, str | None]:
    """Siparişin bildirimi: (id, user_id, kod)."""
    row = (
        await db_session.execute(
            select(Notification.id, Notification.user_id, Notification.delivery_code).where(
                Notification.order_id == order_id
            )
        )
    ).one()
    return tuple(row)


async def stored_code(db_session, order_id: int) -> str | None:
    return (await notification_of(db_session, order_id))[2]


async def set_status(db_session, order_id: int, status: str) -> None:
    await db_session.execute(update(Order).where(Order.id == order_id).values(status=status))
    await db_session.commit()


# FR-4.9.20 --------------------------------------------------------------------


async def test_code_visible_until_deadline(async_client, db_session, monkeypatch):
    """FR-4.9.20: bitişten 1 dakika önce kod görünür ve kayıtta durur."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    notification_id, _, _ = await notification_of(db_session, order_id)
    set_now(monkeypatch, DEADLINE - MINUTE)
    await _login(async_client, email=data["emails"]["consumer"])

    page = await async_client.get("/notifications")

    assert element_text(page.text, f"notification-{notification_id}-code") == CODE
    assert await stored_code(db_session, order_id) == CODE


@pytest.mark.parametrize("offset", [timedelta(0), MINUTE], ids=["exact-end", "minute-after"])
async def test_expired_code_is_cleared(async_client, db_session, monkeypatch, offset):
    """FR-4.9.20, FR-4.10.17: bitiş anında ve sonra kod sayfada yok, kayıttan silinmiş."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    notification_id, _, _ = await notification_of(db_session, order_id)
    set_now(monkeypatch, DEADLINE + offset)
    await _login(async_client, email=data["emails"]["consumer"])

    page = await async_client.get("/notifications")

    assert page.status_code == 200
    assert has_id(page.text, f"notification-{notification_id}")
    assert not has_id(page.text, f"notification-{notification_id}-code")
    assert CODE not in page.text
    assert await stored_code(db_session, order_id) is None
    # "Alınmadı" ayrı bir durum olarak yazılmaz.
    assert await order_state(db_session, order_id) == ("ready_for_pickup", "paid")


async def test_orders_page_clears_expired_code(async_client, db_session, monkeypatch):
    """FR-4.9.20: Siparişlerim okuması yalnız süresi dolan siparişin kodunu siler."""
    data = await setup_pickup(db_session)
    expired_id = await add_ready_order(db_session, data)
    valid_id = await add_ready_order(
        db_session, data, code=OTHER_CODE, expires_at=DEADLINE + MINUTE
    )
    set_now(monkeypatch, DEADLINE)
    await _login(async_client, email=data["emails"]["consumer"])

    page = await async_client.get("/orders")

    assert page.status_code == 200
    assert await stored_code(db_session, expired_id) is None
    assert await stored_code(db_session, valid_id) == OTHER_CODE


@pytest.mark.parametrize("path", ["/notifications", "/orders"])
async def test_other_notifications_not_cleared(async_client, db_session, monkeypatch, path):
    """FR-4.9.20: teslim edilmiş siparişin ve başka kullanıcının bildirimi değişmez."""
    data = await setup_pickup(db_session)
    picked_up_id = await add_ready_order(db_session, data, code="111111")
    other_id = await add_ready_order(db_session, data, code=OTHER_CODE, user_key="other_consumer")
    # Teslimde kod zaten silinir; burada bilerek durur ki süre kuralının dokunmadığı görülsün.
    await set_status(db_session, picked_up_id, "picked_up")
    set_now(monkeypatch, DEADLINE + MINUTE)
    await _login(async_client, email=data["emails"]["consumer"])

    page = await async_client.get(path)

    assert page.status_code == 200
    assert await stored_code(db_session, picked_up_id) == "111111"
    assert await stored_code(db_session, other_id) == OTHER_CODE


async def test_service_hides_expired_code_not_yet_cleared(db_session):
    """FR-4.9.20: kayıttan henüz silinmemiş süresi dolmuş kod da döndürülmez."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    _, user_id, _ = await notification_of(db_session, order_id)

    before = await list_user_notifications(db_session, user_id=user_id, now=DEADLINE - MINUTE)
    after = await list_user_notifications(db_session, user_id=user_id, now=DEADLINE)

    assert [row["delivery_code"] for row in before] == [CODE]
    assert [row["delivery_code"] for row in after] == [None]
    assert await stored_code(db_session, order_id) == CODE


# FR-4.9.21 --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("offset", "label"),
    [(-MINUTE, "Teslimata hazır"), (timedelta(0), "Alınmadı")],
    ids=["minute-before", "exact-end"],
)
async def test_not_picked_up_label(async_client, db_session, monkeypatch, offset, label):
    """FR-4.9.21, FR-4.10.17: Siparişlerim'de bitiş anından itibaren "Alınmadı"."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    set_now(monkeypatch, DEADLINE + offset)
    await _login(async_client, email=data["emails"]["consumer"])

    page = await async_client.get("/orders")

    assert element_text(page.text, f"order-{order_id}-status") == label


async def test_not_picked_up_is_computed_on_read_without_status_write(
    async_client, db_session, monkeypatch
):
    """FR-4.9.22: "Alınmadı" okuma anında hesaplanır; arka plan işi durumu yazmaz."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    set_now(monkeypatch, DEADLINE)
    await _login(async_client, email=data["emails"]["consumer"])

    page = await async_client.get("/orders")

    assert element_text(page.text, f"order-{order_id}-status") == "Alınmadı"
    assert await order_state(db_session, order_id) == ("ready_for_pickup", "paid")


# FR-4.9.23 --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("offset", "expected"),
    [(-DAY - MINUTE, None), (-DAY, REMINDER), (-MINUTE, REMINDER), (timedelta(0), None)],
    ids=["over-24h", "exact-24h", "minute-before", "exact-end"],
)
async def test_reminder_window(async_client, db_session, monkeypatch, offset, expected):
    """FR-4.9.23: hatırlatma yalnız bitişe 24 saat ve daha az kala, iki sayfada da."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    notification_id, _, _ = await notification_of(db_session, order_id)
    set_now(monkeypatch, DEADLINE + offset)
    await _login(async_client, email=data["emails"]["consumer"])

    orders = await async_client.get("/orders")
    notifications = await async_client.get("/notifications")

    assert has_id(orders.text, f"order-{order_id}")
    assert has_id(notifications.text, f"notification-{notification_id}")
    assert element_text(orders.text, f"order-{order_id}-reminder") == expected
    reminder = element_text(notifications.text, f"notification-{notification_id}-reminder")
    assert reminder == expected


@pytest.mark.parametrize("status", ["paid", "picked_up"])
async def test_no_reminder_for_other_statuses(async_client, db_session, monkeypatch, status):
    """FR-4.9.23: teslimata hazır olmayan siparişte hatırlatma yok."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    notification_id, _, _ = await notification_of(db_session, order_id)
    await set_status(db_session, order_id, status)
    set_now(monkeypatch, DEADLINE - MINUTE)
    await _login(async_client, email=data["emails"]["consumer"])

    orders = await async_client.get("/orders")
    notifications = await async_client.get("/notifications")

    assert has_id(orders.text, f"order-{order_id}")
    assert has_id(notifications.text, f"notification-{notification_id}")
    assert not has_id(orders.text, f"order-{order_id}-reminder")
    assert not has_id(notifications.text, f"notification-{notification_id}-reminder")


# FR-4.9.24 --------------------------------------------------------------------


async def test_not_picked_up_in_delivery_list(async_client, db_session, monkeypatch):
    """FR-4.9.24: Üreticinin teslim listesinde satır durur, "Alınmadı" yazar, düğmesi yok."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    set_now(monkeypatch, DEADLINE)
    await _login(async_client, email=data["emails"]["producer"])

    page = await async_client.get(delivery_url(data["list_id"]))

    assert delivery_order_ids(page.text) == [order_id]
    assert element_text(page.text, f"delivery-order-{order_id}-status") == "Alınmadı"
    assert not has_form(page.text, ready_url(order_id))
