"""UC7 Teslim Listesini Oluştur: bildirimler sayfası, okundu işareti, okunmamış sayısı.

FR-4.8.16, FR-4.8.17, FR-4.8.22 – FR-4.8.26, NFR-5.2.2 ve NFR-5.2.6. Bildirimin teslim
noktasına bırakma işleminde yazılması test_delivery_ready.py dosyasındadır. Yardımcılar
ORM nesnesi değil id ya da düz değer döndürür.
"""

import logging
import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.errors import CSRF_ERROR_MESSAGE, FORBIDDEN_MESSAGE, NOT_FOUND_MESSAGE
from app.models.groups import Group
from app.models.memberships import Membership
from app.models.notifications import Notification
from app.security import build_login_redirect_url
from app.services import harvest_lists as harvest_service
from app.services import notifications as notifications_service
from tests.order_helpers import element_text, form_field_names, has_form, has_id
from tests.test_delivery import add_order
from tests.test_orders_concurrency import _new_client
from tests.test_orders_create import FIXED_NOW, _csrf, _login, _setup_group, _setup_list

TITLE = "Siparişiniz teslim noktasına bırakıldı."
EMPTY_MESSAGE = "Henüz bildiriminiz yok."
READ_BUTTON = "Okundu olarak işaretle"
# Baştaki sıfır bilerek: kod sayı değil metin olarak gösterilmelidir.
CODE = "048213"
OTHER_CODE = "730591"


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


def read_url(notification_id: int) -> str:
    return f"/notifications/{notification_id}/read"


def notification_ids(page_html: str) -> list[int]:
    """Sayfadaki bildirim id'leri, sayfadaki sırayla."""
    return [int(value) for value in re.findall(r'<li id="notification-(\d+)">', page_html)]


async def _setup(db_session) -> dict:
    """_setup_group + yayında tek kalemli liste; data'ya list_id ve item_id eklenir."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    return {**data, "list_id": list_id, "item_id": item_ids[0]}


async def _add_notification(
    db_session,
    data: dict,
    *,
    user_key: str = "consumer",
    code: str | None = CODE,
    created_at: datetime = FIXED_NOW,
    read_at: datetime | None = None,
    pickup_deadline: datetime = FIXED_NOW + timedelta(days=7),
) -> int:
    """Teslimata hazır bir sipariş ve bildirimi; bildirim id'sini döndürür."""
    membership_id = data["membership_ids"][user_key]
    order_id = await add_order(
        db_session,
        {"membership_ids": {"consumer": membership_id}},
        list_id=data["list_id"],
        item_id=data["item_id"],
        status="ready_for_pickup",
        pickup_deadline=pickup_deadline,
    )
    user_id = await db_session.scalar(
        select(Membership.user_id).where(Membership.id == membership_id)
    )
    notification = Notification(
        user_id=user_id,
        order_id=order_id,
        delivery_code=code,
        created_at=created_at,
        read_at=read_at,
    )
    db_session.add(notification)
    await db_session.commit()
    return notification.id


async def _read_at(db_session, notification_id: int) -> datetime | None:
    return await db_session.scalar(
        select(Notification.read_at).where(Notification.id == notification_id)
    )


async def _post_read(client, notification_id: int, *, csrf: str | None):
    return await client.post(
        read_url(notification_id),
        data={} if csrf is None else {"csrf_token": csrf},
        follow_redirects=False,
    )


# FR-4.8.23 --------------------------------------------------------------------


async def test_lists_only_own_notifications_newest_first(async_client, db_session, fixed_now):
    """FR-4.8.23: yalnız kendi bildirimleri; created_at azalan, eşitlikte id azalan."""
    data = await _setup(db_session)
    middle = await _add_notification(db_session, data, created_at=FIXED_NOW - timedelta(hours=2))
    newest = await _add_notification(db_session, data, created_at=FIXED_NOW - timedelta(hours=1))
    oldest = await _add_notification(db_session, data, created_at=FIXED_NOW - timedelta(days=1))
    middle_tie = await _add_notification(
        db_session, data, created_at=FIXED_NOW - timedelta(hours=2)
    )
    other = await _add_notification(db_session, data, user_key="other_consumer")
    await _login(async_client, email=data["emails"]["consumer"])

    page = await async_client.get("/notifications")

    assert page.status_code == 200
    assert notification_ids(page.text) == [newest, middle_tie, middle, oldest]

    async with _new_client() as other_client:
        await _login(other_client, email=data["emails"]["other_consumer"])
        other_page = await other_client.get("/notifications")
    assert notification_ids(other_page.text) == [other]


async def test_page_requires_login(async_client):
    """FR-4.8.23: oturumsuz istek, dönüş adresiyle girişe yönlenir."""
    response = await async_client.get("/notifications", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == build_login_redirect_url("/notifications")


# FR-4.8.16 / FR-4.8.17 / NFR-5.2.2 ----------------------------------------------


async def test_notification_content(async_client, db_session, fixed_now):
    """FR-4.8.16: teslim noktası, kod ve bitiş zamanı (gg.aa.yyyy ss:dd, UTC+03:00)."""
    data = await _setup(db_session)
    await db_session.execute(
        update(Group).where(Group.id == data["group_id"]).values(pickup_point="Beşevler Kampüsü")
    )
    await db_session.commit()
    # 22.30 UTC, Türkiye'de ertesi gün 01.30'dur.
    notification_id = await _add_notification(
        db_session, data, pickup_deadline=datetime(2026, 12, 17, 22, 30, tzinfo=UTC)
    )
    await _login(async_client, email=data["emails"]["consumer"])

    page = await async_client.get("/notifications")

    prefix = f"notification-{notification_id}"
    assert has_id(page.text, "notifications-list")
    assert TITLE in page.text
    assert element_text(page.text, f"{prefix}-pickup-point") == "Beşevler Kampüsü"
    assert element_text(page.text, f"{prefix}-code") == CODE
    assert element_text(page.text, f"{prefix}-deadline") == "18.12.2026 01:30"
    assert element_text(page.text, f"{prefix}-status") == "Okunmadı"
    assert form_field_names(page.text, read_url(notification_id)) == {"csrf_token"}
    assert READ_BUTTON in page.text


async def test_cleared_code_is_not_rendered(async_client, db_session, fixed_now):
    """Kod kayıttan silinmişse kod öğesi yok; bildirimin kalanı görünür."""
    data = await _setup(db_session)
    notification_id = await _add_notification(db_session, data, code=None)
    await _login(async_client, email=data["emails"]["consumer"])

    page = await async_client.get("/notifications")

    assert notification_ids(page.text) == [notification_id]
    assert not has_id(page.text, f"notification-{notification_id}-code")
    assert element_text(page.text, f"notification-{notification_id}-pickup-point") == "Kızılay"


@pytest.mark.parametrize("user_key", ["other_consumer", "producer", "manager", "outsider"])
async def test_code_visible_only_to_order_owner(async_client, db_session, fixed_now, user_key):
    """FR-4.8.17: başka kullanıcının bildirimler sayfasında siparişin kodu yok."""
    data = await _setup(db_session)
    await _add_notification(db_session, data, code=CODE)
    await _add_notification(db_session, data, user_key="other_consumer", code=OTHER_CODE)
    await _login(async_client, email=data["emails"][user_key])

    page = await async_client.get("/notifications")

    assert page.status_code == 200
    assert CODE not in page.text
    assert (OTHER_CODE in page.text) is (user_key == "other_consumer")


async def test_page_is_not_cached(async_client, db_session, fixed_now):
    """NFR-5.2.2: kod içeren sayfa önbelleğe alınmaz."""
    data = await _setup(db_session)
    await _add_notification(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])

    page = await async_client.get("/notifications")

    assert CODE in page.text
    assert page.headers["cache-control"] == "no-store"


async def test_code_not_logged(async_client, db_session, fixed_now, caplog):
    """NFR-5.2.6: sayfayı açmak ve okundu işaretlemek kodu günlüğe yazmaz."""
    data = await _setup(db_session)
    notification_id = await _add_notification(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    caplog.set_level(logging.DEBUG, logger="app")

    page = await async_client.get("/notifications")
    response = await _post_read(async_client, notification_id, csrf=csrf)

    assert CODE in page.text
    assert response.status_code == 303
    assert CODE not in caplog.text


# FR-4.8.24 --------------------------------------------------------------------


async def test_owner_marks_notification_read(async_client, db_session, fixed_now):
    """FR-4.8.24: sahibi okundu yapar; yalnız o bildirim değişir, düğmesi kalkar."""
    data = await _setup(db_session)
    notification_id = await _add_notification(db_session, data)
    untouched = await _add_notification(db_session, data, code=OTHER_CODE)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await _post_read(async_client, notification_id, csrf=await _csrf(async_client))

    assert response.status_code == 303
    assert response.headers["location"] == "/notifications"
    assert await _read_at(db_session, notification_id) == FIXED_NOW
    assert await _read_at(db_session, untouched) is None
    page = await async_client.get("/notifications")
    assert element_text(page.text, f"notification-{notification_id}-status") == "Okundu"
    assert not has_form(page.text, read_url(notification_id))
    # Okunmuş bildirimde kod görünmeye devam eder.
    assert element_text(page.text, f"notification-{notification_id}-code") == CODE
    assert element_text(page.text, f"notification-{untouched}-status") == "Okunmadı"
    assert has_form(page.text, read_url(untouched))


async def test_reading_again_changes_nothing(async_client, db_session, fixed_now):
    """FR-4.8.24: okunmuş bildirimde hata yok, ilk okunma zamanı korunur."""
    data = await _setup(db_session)
    first_read = FIXED_NOW - timedelta(hours=3)
    notification_id = await _add_notification(db_session, data, read_at=first_read)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await _post_read(async_client, notification_id, csrf=await _csrf(async_client))

    assert response.status_code == 303
    assert response.headers["location"] == "/notifications"
    assert await _read_at(db_session, notification_id) == first_read


@pytest.mark.parametrize("user_key", ["other_consumer", "producer", "manager"])
async def test_non_owner_cannot_mark_read(async_client, db_session, fixed_now, user_key):
    """FR-4.8.24: başkasının bildirimi geçerli CSRF ile de 403."""
    data = await _setup(db_session)
    notification_id = await _add_notification(db_session, data)
    await _login(async_client, email=data["emails"][user_key])

    response = await _post_read(async_client, notification_id, csrf=await _csrf(async_client))

    assert response.status_code == 403
    assert FORBIDDEN_MESSAGE in response.text
    assert CODE not in response.text
    assert await _read_at(db_session, notification_id) is None


async def test_unknown_notification_404(async_client, db_session, fixed_now):
    """FR-4.8.24: bilinmeyen bildirim 404."""
    data = await _setup(db_session)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await _post_read(async_client, 999_999, csrf=await _csrf(async_client))

    assert response.status_code == 404
    assert NOT_FOUND_MESSAGE in response.text


@pytest.mark.parametrize("csrf", [None, "gecersiz"], ids=["missing", "invalid"])
async def test_mark_read_requires_csrf(async_client, db_session, fixed_now, csrf):
    """FR-4.8.24: CSRF belirteci yoksa ya da yanlışsa 403; bildirim okunmamış kalır."""
    data = await _setup(db_session)
    notification_id = await _add_notification(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await _post_read(async_client, notification_id, csrf=csrf)

    assert response.status_code == 403
    assert CSRF_ERROR_MESSAGE in response.text
    assert await _read_at(db_session, notification_id) is None


async def test_mark_read_requires_login(async_client, db_session, fixed_now):
    """Oturumsuz POST girişe yönlenir; next eklenmez (K-040)."""
    data = await _setup(db_session)
    notification_id = await _add_notification(db_session, data)

    response = await _post_read(async_client, notification_id, csrf=None)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    assert await _read_at(db_session, notification_id) is None


# FR-4.8.22 / FR-4.8.25 ----------------------------------------------------------


async def test_unread_count_in_top_bar(async_client, db_session, fixed_now):
    """FR-4.8.22, FR-4.8.25: sayı başka sayfada da görünür; 0 → 2 → okuyunca 1."""
    data = await _setup(db_session)
    group_url = f"/groups/{data['group_id']}"
    # Başkasının bildirimi ve önceden okunmuş bildirim sayılmaz.
    await _add_notification(db_session, data, user_key="other_consumer")
    await _add_notification(db_session, data, read_at=FIXED_NOW)
    await _login(async_client, email=data["emails"]["consumer"])

    page = await async_client.get(group_url)
    assert page.status_code == 200
    assert element_text(page.text, "unread-count") == "0"
    assert element_text(page.text, "notifications-link") == "Bildirimler 0"
    assert re.search(r'<a id="notifications-link" href="/notifications">', page.text)

    first = await _add_notification(db_session, data)
    await _add_notification(db_session, data)
    page = await async_client.get(group_url)
    assert element_text(page.text, "unread-count") == "2"

    response = await _post_read(async_client, first, csrf=await _csrf(async_client))
    assert response.status_code == 303
    for path in (group_url, "/notifications"):
        page = await async_client.get(path)
        assert element_text(page.text, "unread-count") == "1", path


async def test_unread_count_shown_on_error_page(async_client, db_session, fixed_now):
    """FR-4.8.22: oturumdaki kullanıcının gördüğü hata sayfasında da sayı vardır."""
    data = await _setup(db_session)
    await _add_notification(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])

    page = await async_client.get("/groups/999999")

    assert page.status_code == 404
    assert element_text(page.text, "unread-count") == "1"


async def test_no_unread_count_when_logged_out(async_client):
    """FR-4.8.22: oturumsuz ziyaretçide sayı ve bağlantı yok."""
    page = await async_client.get("/")

    assert page.status_code == 200
    assert not has_id(page.text, "notifications-link")
    assert not has_id(page.text, "unread-count")


async def test_static_files_do_not_query_unread_count(
    async_client, db_session, fixed_now, monkeypatch
):
    """Sayı sorgusu sayfa isteğinde çalışır, /static isteğinde çalışmaz."""
    data = await _setup(db_session)
    await _login(async_client, email=data["emails"]["consumer"])
    calls: list[int] = []
    original = notifications_service.count_unread

    async def _counting(db, *, user_id):
        calls.append(user_id)
        return await original(db, user_id=user_id)

    monkeypatch.setattr(notifications_service, "count_unread", _counting)

    static = await async_client.get("/static/css/style.css")
    assert static.status_code == 200
    assert calls == []

    page = await async_client.get("/")
    assert page.status_code == 200
    assert len(calls) == 1


# FR-4.8.26 --------------------------------------------------------------------


async def test_empty_page_message(async_client, db_session, fixed_now):
    """FR-4.8.26: bildirim yoksa boş ileti; başkasının bildirimi iletiyi değiştirmez."""
    data = await _setup(db_session)
    await _add_notification(db_session, data, user_key="other_consumer")
    await _login(async_client, email=data["emails"]["consumer"])

    page = await async_client.get("/notifications")

    assert page.status_code == 200
    assert element_text(page.text, "notifications-empty") == EMPTY_MESSAGE
    assert not has_id(page.text, "notifications-list")
