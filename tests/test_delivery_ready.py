"""UC7 Teslim Listesini Oluştur: POST /orders/{order_id}/ready.

FR-4.8.2, FR-4.8.8 – FR-4.8.17, FR-4.8.19 – FR-4.8.21, FR-4.2.24, FR-4.10.14 ve
NFR-5.2.6. Testler ORM nesnesi tutmaz; kayıtlar sütun sorgularıyla okunur.
"""

import asyncio
import hashlib
import hmac
import logging
import re
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.config import get_settings
from app.errors import CSRF_ERROR_MESSAGE, UNEXPECTED_ERROR_MESSAGE
from app.models.delivery_codes import DeliveryCode
from app.models.groups import Group
from app.models.memberships import Membership
from app.models.notifications import Notification
from app.models.orders import Order
from app.services import delivery as delivery_service
from app.services import harvest_lists as harvest_service
from tests.order_helpers import element_text, has_form, order_state
from tests.test_collection import _add_producer
from tests.test_delivery import add_order, delivery_order_ids, delivery_url, ready_url
from tests.test_orders_concurrency import _new_client, _run_together
from tests.test_orders_create import (
    CLOSED_DEADLINE,
    FIXED_NOW,
    _csrf,
    _login,
    _remaining,
    _setup_group,
    _setup_list,
)

NOT_PAID = "Bu sipariş ödenmediği için teslim noktasına bırakılamaz."
ALREADY_READY = "Bu sipariş zaten teslim noktasına bırakıldı."
# Baştaki sıfır bilerek: kod sayı değil metin olarak taşınmalıdır.
CODE = "048213"


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


@pytest.fixture
def set_codes(monkeypatch):
    """Üretecin sırayla döndüreceği kodlar; son kod tekrarlanır. Çağrıları kaydeder."""

    def _set(*codes: str) -> list[str]:
        calls: list[str] = []

        def _generate() -> str:
            code = codes[min(len(calls), len(codes) - 1)]
            calls.append(code)
            return code

        monkeypatch.setattr(delivery_service, "generate_delivery_code", _generate)
        return calls

    return _set


async def _setup_order(db_session, *, status: str = "paid", **list_kwargs):
    """Tek kalemli listede bir sipariş: (data, list_id, item_id, order_id)."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data, **list_kwargs)
    order_id = await add_order(
        db_session, data, list_id=list_id, item_id=item_ids[0], status=status
    )
    return data, list_id, item_ids[0], order_id


async def _post_ready(client, order_id: int, *, csrf: str | None, htmx: bool = False):
    return await client.post(
        ready_url(order_id),
        data={} if csrf is None else {"csrf_token": csrf},
        headers={"HX-Request": "true"} if htmx else {},
        follow_redirects=False,
    )


async def _codes(db_session) -> list[tuple[int, str, datetime, datetime | None]]:
    """(order_id, code_hash, expires_at, used_at) satırları."""
    rows = await db_session.execute(
        select(
            DeliveryCode.order_id,
            DeliveryCode.code_hash,
            DeliveryCode.expires_at,
            DeliveryCode.used_at,
        ).order_by(DeliveryCode.id)
    )
    return [tuple(row) for row in rows]


async def _notifications(db_session) -> list[tuple[int, int, str | None, datetime | None]]:
    """(user_id, order_id, delivery_code, read_at) satırları."""
    rows = await db_session.execute(
        select(
            Notification.user_id,
            Notification.order_id,
            Notification.delivery_code,
            Notification.read_at,
        ).order_by(Notification.id)
    )
    return [tuple(row) for row in rows]


async def _order_times(db_session, order_id: int) -> tuple[datetime | None, datetime | None]:
    """(ready_at, pickup_deadline)."""
    row = (
        await db_session.execute(
            select(Order.ready_at, Order.pickup_deadline).where(Order.id == order_id)
        )
    ).one()
    return row.ready_at, row.pickup_deadline


async def _insert_code(db_session, order_id: int, code: str, *, used_at=None) -> None:
    db_session.add(
        DeliveryCode(
            order_id=order_id,
            code_hash=delivery_service.hash_delivery_code(code),
            expires_at=FIXED_NOW + timedelta(days=1),
            used_at=used_at,
        )
    )
    await db_session.commit()


async def _set_pickup_window(db_session, group_id: int, days: int) -> None:
    await db_session.execute(
        update(Group).where(Group.id == group_id).values(pickup_window_days=days)
    )
    await db_session.commit()


async def _assert_nothing_marked(db_session, order_id: int, state: tuple[str, str]) -> None:
    assert await order_state(db_session, order_id) == state
    assert await _order_times(db_session, order_id) == (None, None)
    assert await _codes(db_session) == []
    assert await _notifications(db_session) == []


# FR-4.8.2 / FR-4.8.8 ----------------------------------------------------------


@pytest.mark.parametrize("user_key", ["consumer", "other_producer", "manager", "outsider"])
async def test_non_owner_forbidden(async_client, db_session, fixed_now, user_key):
    """FR-4.8.8: Tüketici, başka Üretici ve Grup Yöneticisi geçerli CSRF ile de 403 alır."""
    data, _, _, order_id = await _setup_order(db_session)
    if user_key == "other_producer":
        email = await _add_producer(db_session, data["group_id"])
    else:
        email = data["emails"][user_key]
    await _login(async_client, email=email)

    response = await _post_ready(async_client, order_id, csrf=await _csrf(async_client))

    assert response.status_code == 403
    await _assert_nothing_marked(db_session, order_id, ("paid", "paid"))


async def test_membership_checked_on_every_request(async_client, db_session, fixed_now):
    """FR-4.8.8: üyeliği artık aktif olmayan liste sahibi 403 alır."""
    data, _, _, order_id = await _setup_order(db_session)
    await _login(async_client, email=data["emails"]["producer"])
    csrf = await _csrf(async_client)
    await db_session.execute(
        update(Membership)
        .where(Membership.id == data["membership_ids"]["producer"])
        .values(status="rejected")
    )
    await db_session.commit()

    response = await _post_ready(async_client, order_id, csrf=csrf)

    assert response.status_code == 403
    await _assert_nothing_marked(db_session, order_id, ("paid", "paid"))


async def test_requires_login(async_client, db_session, fixed_now):
    """Oturumsuz POST girişe yönlenir; next eklenmez (K-040)."""
    _, _, _, order_id = await _setup_order(db_session)

    response = await _post_ready(async_client, order_id, csrf=None)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    await _assert_nothing_marked(db_session, order_id, ("paid", "paid"))


async def test_unknown_order_404(async_client, db_session, fixed_now):
    """FR-4.8.2: bilinmeyen sipariş 404."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["emails"]["producer"])

    response = await _post_ready(async_client, 999_999, csrf=await _csrf(async_client))

    assert response.status_code == 404


@pytest.mark.parametrize("htmx", [False, True], ids=["plain", "htmx"])
@pytest.mark.parametrize("csrf", [None, "gecersiz"], ids=["missing", "invalid"])
async def test_csrf_required(async_client, db_session, fixed_now, csrf, htmx):
    """CSRF belirteci yoksa ya da yanlışsa 403; sipariş değişmez, düğme kalır."""
    data, _, _, order_id = await _setup_order(db_session)
    await _login(async_client, email=data["emails"]["producer"])

    response = await _post_ready(async_client, order_id, csrf=csrf, htmx=htmx)

    assert response.status_code == 403
    error_id = f"delivery-order-{order_id}-error" if htmx else "delivery-error"
    assert element_text(response.text, error_id) == CSRF_ERROR_MESSAGE
    assert has_form(response.text, ready_url(order_id))
    await _assert_nothing_marked(db_session, order_id, ("paid", "paid"))


# FR-4.8.9 ---------------------------------------------------------------------


@pytest.mark.parametrize("htmx", [False, True], ids=["plain", "htmx"])
@pytest.mark.parametrize("status", ["pending_payment", "cancelled"])
async def test_unpaid_order_409(async_client, db_session, fixed_now, status, htmx):
    """FR-4.8.9: ödeme bekleyen ya da iptal edilen sipariş 409; kod üretilmez."""
    data, _, _, order_id = await _setup_order(db_session, status=status)
    await _login(async_client, email=data["emails"]["producer"])

    response = await _post_ready(async_client, order_id, csrf=await _csrf(async_client), htmx=htmx)

    assert response.status_code == 409
    error_id = f"delivery-order-{order_id}-error" if htmx else "delivery-error"
    assert element_text(response.text, error_id) == NOT_PAID
    # Ödenmemiş sipariş teslim listesinde olmadığı için verisi gösterilmez.
    assert element_text(response.text, f"delivery-order-{order_id}-consumer") is None
    await _assert_nothing_marked(db_session, order_id, (status, "unpaid"))


async def test_pending_order_on_closed_list_cancelled_first(async_client, db_session, fixed_now):
    """FR-4.8.9, FR-4.6.31: kapanmış listede bekleyen sipariş önce iptal edilir, sonra 409."""
    data, _, item_id, order_id = await _setup_order(
        db_session, status="pending_payment", order_deadline=CLOSED_DEADLINE
    )
    await _login(async_client, email=data["emails"]["producer"])

    response = await _post_ready(async_client, order_id, csrf=await _csrf(async_client))

    assert response.status_code == 409
    assert element_text(response.text, "delivery-error") == NOT_PAID
    # insert_order stoktan düşmez: 10 + geri yazılan 2.
    assert await _remaining(db_session, item_id) == 12
    await _assert_nothing_marked(db_session, order_id, ("cancelled", "unpaid"))


# FR-4.8.10 / FR-4.8.15 / FR-4.2.24 --------------------------------------------


async def test_paid_order_becomes_ready(async_client, db_session, fixed_now):
    """FR-4.8.10, FR-4.8.15: teslimata hazır; bitiş = işaretleme anı + grubun alma süresi."""
    data, _, _, order_id = await _setup_order(db_session)
    await _set_pickup_window(db_session, data["group_id"], 3)
    await _login(async_client, email=data["emails"]["producer"])

    response = await _post_ready(async_client, order_id, csrf=await _csrf(async_client))

    assert response.status_code == 303
    assert await order_state(db_session, order_id) == ("ready_for_pickup", "paid")
    deadline = FIXED_NOW + timedelta(days=3)
    assert await _order_times(db_session, order_id) == (FIXED_NOW, deadline)
    [(code_order_id, _, expires_at, used_at)] = await _codes(db_session)
    assert (code_order_id, expires_at, used_at) == (order_id, deadline, None)


async def test_window_change_applies_only_to_later_orders(async_client, db_session, fixed_now):
    """FR-4.2.24: alma süresi değişikliği yalnız sonra işaretlenen siparişe uygulanır."""
    data, list_id, item_id, first_id = await _setup_order(db_session)
    second_id = await add_order(db_session, data, list_id=list_id, item_id=item_id)
    await _login(async_client, email=data["emails"]["producer"])
    csrf = await _csrf(async_client)

    await _set_pickup_window(db_session, data["group_id"], 5)
    first = await _post_ready(async_client, first_id, csrf=csrf)
    await _set_pickup_window(db_session, data["group_id"], 2)
    second = await _post_ready(async_client, second_id, csrf=csrf)

    assert (first.status_code, second.status_code) == (303, 303)
    first_deadline = FIXED_NOW + timedelta(days=5)
    second_deadline = FIXED_NOW + timedelta(days=2)
    assert await _order_times(db_session, first_id) == (FIXED_NOW, first_deadline)
    assert await _order_times(db_session, second_id) == (FIXED_NOW, second_deadline)
    assert [(row[0], row[2]) for row in await _codes(db_session)] == [
        (first_id, first_deadline),
        (second_id, second_deadline),
    ]


# FR-4.8.11 --------------------------------------------------------------------


def test_generated_codes_are_six_digits():
    """FR-4.8.11: çok sayıda kodun hepsi 6 haneli rakam dizisidir ve kodlar değişir."""
    codes = [delivery_service.generate_delivery_code() for _ in range(2000)]

    assert all(re.fullmatch(r"[0-9]{6}", code) for code in codes)
    assert len(set(codes)) > 1900


def test_generated_code_uses_secrets_and_keeps_leading_zeros(monkeypatch):
    """FR-4.8.11: kod secrets ile bütün aralıktan seçilir, baştaki sıfırlar korunur."""
    limits: list[int] = []

    def _randbelow(limit: int) -> int:
        limits.append(limit)
        return 42

    monkeypatch.setattr(delivery_service.secrets, "randbelow", _randbelow)

    assert delivery_service.generate_delivery_code() == "000042"
    assert limits == [1_000_000]


# FR-4.8.12 / FR-4.8.13 / FR-4.10.14 -------------------------------------------


@pytest.mark.parametrize("skip_precheck", [False, True], ids=["precheck", "unique-index"])
async def test_colliding_code_regenerated(
    async_client, db_session, fixed_now, monkeypatch, set_codes, skip_precheck
):
    """FR-4.8.12: aktif kodla çakışan kod yerine yenisi üretilir.

    unique-index: ön kontrol çakışmayı kaçırmış gibi davranır; veritabanı kısıtı yakalar
    ve savepoint sayesinde işlem sürer.
    """
    data, list_id, item_id, first_id = await _setup_order(db_session)
    second_id = await add_order(db_session, data, list_id=list_id, item_id=item_id)
    await _insert_code(db_session, first_id, "111111")
    calls = set_codes("111111", "222222")
    if skip_precheck:

        async def _never_in_use(db, code_hash):
            return False

        monkeypatch.setattr(delivery_service, "_is_code_in_use", _never_in_use)
    await _login(async_client, email=data["emails"]["producer"])

    response = await _post_ready(async_client, second_id, csrf=await _csrf(async_client))

    assert response.status_code == 303
    assert calls == ["111111", "222222"]
    assert await order_state(db_session, second_id) == ("ready_for_pickup", "paid")
    assert [(row[0], row[1]) for row in await _codes(db_session)] == [
        (first_id, delivery_service.hash_delivery_code("111111")),
        (second_id, delivery_service.hash_delivery_code("222222")),
    ]
    assert [row[2] for row in await _notifications(db_session)] == ["222222"]


async def test_code_attempts_exhausted_500(async_client, db_session, fixed_now, set_codes):
    """FR-4.8.12, FR-4.8.19: 5 deneme de çakışırsa 500; sipariş ödendi kalır."""
    data, list_id, item_id, first_id = await _setup_order(db_session)
    second_id = await add_order(db_session, data, list_id=list_id, item_id=item_id)
    await _insert_code(db_session, first_id, "111111")
    calls = set_codes("111111")
    await _login(async_client, email=data["emails"]["producer"])

    response = await _post_ready(async_client, second_id, csrf=await _csrf(async_client))

    assert response.status_code == 500
    assert element_text(response.text, "delivery-error") == UNEXPECTED_ERROR_MESSAGE
    assert len(calls) == 5
    assert await order_state(db_session, second_id) == ("paid", "paid")
    assert await _order_times(db_session, second_id) == (None, None)
    assert [row[0] for row in await _codes(db_session)] == [first_id]
    assert await _notifications(db_session) == []


async def test_used_code_can_be_generated_again(async_client, db_session, fixed_now, set_codes):
    """FR-4.8.12, FR-4.10.14: benzersizlik yalnız aktif kodlar arasındadır."""
    data, list_id, item_id, first_id = await _setup_order(db_session)
    second_id = await add_order(db_session, data, list_id=list_id, item_id=item_id)
    await _insert_code(db_session, first_id, "111111", used_at=FIXED_NOW)
    calls = set_codes("111111")
    await _login(async_client, email=data["emails"]["producer"])

    response = await _post_ready(async_client, second_id, csrf=await _csrf(async_client))

    assert response.status_code == 303
    assert calls == ["111111"]
    assert [row[0] for row in await _codes(db_session)] == [first_id, second_id]


async def test_db_rejects_duplicate_active_code(db_session, fixed_now):
    """FR-4.10.14: iki aktif kodun aynı özeti taşımasını veritabanı engeller."""
    data, list_id, item_id, first_id = await _setup_order(db_session)
    second_id = await add_order(db_session, data, list_id=list_id, item_id=item_id)
    await _insert_code(db_session, first_id, "111111")

    with pytest.raises(IntegrityError, match="uq_delivery_codes_active_code_hash"):
        await _insert_code(db_session, second_id, "111111")
    await db_session.rollback()


async def test_db_rejects_second_code_for_order(db_session, fixed_now):
    """FR-4.8.13: bir siparişin ikinci kodunu veritabanı engeller (ilki kullanılmış olsa da)."""
    _, _, _, order_id = await _setup_order(db_session)
    await _insert_code(db_session, order_id, "111111", used_at=FIXED_NOW)

    with pytest.raises(IntegrityError, match="uq_delivery_codes_order"):
        await _insert_code(db_session, order_id, "222222")
    await db_session.rollback()


# FR-4.8.14 / FR-4.8.16 / FR-4.8.17 / NFR-5.2.6 --------------------------------


async def test_only_hash_stored_and_code_in_owner_notification(
    async_client, db_session, fixed_now, set_codes
):
    """FR-4.8.14, FR-4.8.16: kod tablosunda yalnız HMAC özeti; düz kod yalnız sahibinde."""
    data, _, _, order_id = await _setup_order(db_session)
    consumer_user_id = await db_session.scalar(
        select(Membership.user_id).where(Membership.id == data["membership_ids"]["consumer"])
    )
    set_codes(CODE)
    await _login(async_client, email=data["emails"]["producer"])

    response = await _post_ready(async_client, order_id, csrf=await _csrf(async_client))

    assert response.status_code == 303
    expected_hash = hmac.new(
        get_settings().session_secret.encode(), CODE.encode(), hashlib.sha256
    ).hexdigest()
    [(_, code_hash, _, _)] = await _codes(db_session)
    assert code_hash == expected_hash
    assert await _notifications(db_session) == [(consumer_user_id, order_id, CODE, None)]


async def test_notification_data_is_complete(async_client, db_session, fixed_now):
    """FR-4.8.16: bildirimden teslim noktası, kod ve alma süresi bitişi okunabilir."""
    data, _, _, order_id = await _setup_order(db_session)
    await _login(async_client, email=data["emails"]["producer"])

    await _post_ready(async_client, order_id, csrf=await _csrf(async_client))

    row = (
        await db_session.execute(
            select(Notification.delivery_code, Order.pickup_deadline, Group.pickup_point)
            .join(Order, Order.id == Notification.order_id)
            .join(Membership, Membership.id == Order.consumer_membership_id)
            .join(Group, Group.id == Membership.group_id)
        )
    ).one()
    assert re.fullmatch(r"[0-9]{6}", row.delivery_code)
    assert row.pickup_deadline == FIXED_NOW + timedelta(days=7)
    assert row.pickup_point == "Kızılay"


@pytest.mark.parametrize("htmx", [False, True], ids=["plain", "htmx"])
async def test_code_not_shown_to_producer_or_manager(
    async_client, db_session, fixed_now, set_codes, htmx
):
    """FR-4.8.17: kod işaretleme yanıtında, teslim listesinde ve öteki sayfalarda yok."""
    data, list_id, _, order_id = await _setup_order(db_session)
    set_codes(CODE)
    await _login(async_client, email=data["emails"]["producer"])

    marked = await _post_ready(async_client, order_id, csrf=await _csrf(async_client), htmx=htmx)
    repeated = await _post_ready(async_client, order_id, csrf=await _csrf(async_client), htmx=htmx)

    assert [row[2] for row in await _notifications(db_session)] == [CODE]
    assert CODE not in marked.text
    assert CODE not in repeated.text
    shared_paths = [
        f"/harvest-lists/{list_id}",
        f"/groups/{data['group_id']}",
        f"/groups/{data['group_id']}/harvest-lists",
    ]
    for path in [delivery_url(list_id), f"/harvest-lists/{list_id}/collection", *shared_paths]:
        page = await async_client.get(path)
        assert page.status_code == 200, path
        assert CODE not in page.text, path

    async with _new_client() as manager:
        await _login(manager, email=data["emails"]["manager"])
        for path in shared_paths:
            page = await manager.get(path)
            assert page.status_code == 200, path
            assert CODE not in page.text, path


@pytest.mark.parametrize("fail", [False, True], ids=["success", "db-error"])
async def test_code_not_logged(
    async_client, db_session, fixed_now, monkeypatch, caplog, set_codes, fail
):
    """NFR-5.2.6: kod başarıda da, kodu taşıyan veritabanı hatasında da günlüğe yazılmaz."""
    data, _, _, order_id = await _setup_order(db_session)
    set_codes(CODE)
    if fail:

        async def _fail(db, *, user_id, order_id, code):
            raise SQLAlchemyError(f"parameters: {code}")

        monkeypatch.setattr(delivery_service, "_create_notification", _fail)
    await _login(async_client, email=data["emails"]["producer"])
    csrf = await _csrf(async_client)
    caplog.set_level(logging.DEBUG, logger="app")

    response = await _post_ready(async_client, order_id, csrf=csrf)

    assert response.status_code == (500 if fail else 303)
    assert ("Order ready database error" in caplog.text) is fail
    assert CODE not in caplog.text


# FR-4.8.19 --------------------------------------------------------------------


@pytest.mark.parametrize("htmx", [False, True], ids=["plain", "htmx"])
async def test_failure_rolls_everything_back(
    async_client, db_session, fixed_now, monkeypatch, htmx
):
    """FR-4.8.19: bildirim yazıldıktan sonraki hata durum, süre, kod ve bildirimi geri alır."""
    data, _, _, order_id = await _setup_order(db_session)
    original = delivery_service._create_notification
    written: list[tuple[int, int]] = []

    async def _write_then_fail(db, **kwargs):
        await original(db, **kwargs)
        # Hatadan hemen önce kod ve bildirim bu işlemde yazılmış durumda.
        written.append(
            (
                await db.scalar(select(func.count()).select_from(DeliveryCode)),
                await db.scalar(select(func.count()).select_from(Notification)),
            )
        )
        raise SQLAlchemyError("forced")

    monkeypatch.setattr(delivery_service, "_create_notification", _write_then_fail)
    await _login(async_client, email=data["emails"]["producer"])

    response = await _post_ready(async_client, order_id, csrf=await _csrf(async_client), htmx=htmx)

    assert written == [(1, 1)]
    assert response.status_code == 500
    error_id = f"delivery-order-{order_id}-error" if htmx else "delivery-error"
    assert element_text(response.text, error_id) == UNEXPECTED_ERROR_MESSAGE
    assert element_text(response.text, f"delivery-order-{order_id}-status") == "Ödendi"
    assert has_form(response.text, ready_url(order_id))
    await _assert_nothing_marked(db_session, order_id, ("paid", "paid"))


# FR-4.8.20 --------------------------------------------------------------------


async def test_second_mark_409_keeps_code(async_client, db_session, fixed_now, monkeypatch):
    """FR-4.8.20: ikinci POST 409; kod, bildirim ve alma süresi değişmez."""
    data, _, _, order_id = await _setup_order(db_session)
    await _login(async_client, email=data["emails"]["producer"])
    csrf = await _csrf(async_client)

    first = await _post_ready(async_client, order_id, csrf=csrf)
    codes = await _codes(db_session)
    notifications = await _notifications(db_session)
    times = await _order_times(db_session, order_id)
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW + timedelta(hours=2))
    second = await _post_ready(async_client, order_id, csrf=csrf)

    assert (first.status_code, second.status_code) == (303, 409)
    assert element_text(second.text, "delivery-error") == ALREADY_READY
    assert (len(codes), len(notifications)) == (1, 1)
    assert await _codes(db_session) == codes
    assert await _notifications(db_session) == notifications
    assert await _order_times(db_session, order_id) == times


@pytest.mark.parametrize("status", ["ready_for_pickup", "picked_up"])
async def test_later_statuses_409(async_client, db_session, fixed_now, status):
    """FR-4.8.20: teslimata hazır ve teslim edildi durumlarında 409; yeni kod üretilmez."""
    data, _, _, order_id = await _setup_order(db_session, status=status)
    await _login(async_client, email=data["emails"]["producer"])

    response = await _post_ready(async_client, order_id, csrf=await _csrf(async_client))

    assert response.status_code == 409
    assert element_text(response.text, "delivery-error") == ALREADY_READY
    await _assert_nothing_marked(db_session, order_id, (status, "paid"))


async def test_concurrent_marks_create_one_code(db_session, fixed_now, monkeypatch):
    """FR-4.8.20, FR-4.8.13: eşzamanlı iki POST → biri 303, öteki 409; tek kod, tek bildirim.

    İki istek kilit sorgusundan hemen önce bir bariyerde buluşur; kaybeden satır
    kilidini veritabanında bekler.
    """
    data, _, _, order_id = await _setup_order(db_session)
    barrier = asyncio.Barrier(2)
    original = delivery_service._lock_order

    async def _wait_then_lock(db, *args, **kwargs):
        await barrier.wait()
        return await original(db, *args, **kwargs)

    monkeypatch.setattr(delivery_service, "_lock_order", _wait_then_lock)

    async with _new_client() as first, _new_client() as second:
        await _login(first, email=data["emails"]["producer"])
        await _login(second, email=data["emails"]["producer"])
        first_csrf = await _csrf(first)
        second_csrf = await _csrf(second)

        responses = await _run_together(
            _post_ready(first, order_id, csrf=first_csrf),
            _post_ready(second, order_id, csrf=second_csrf),
        )

    assert sorted(response.status_code for response in responses) == [303, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert element_text(loser.text, "delivery-error") == ALREADY_READY
    assert await order_state(db_session, order_id) == ("ready_for_pickup", "paid")
    assert len(await _codes(db_session)) == 1
    assert len(await _notifications(db_session)) == 1


# FR-4.8.21 --------------------------------------------------------------------


async def test_htmx_returns_only_the_row(async_client, db_session, fixed_now):
    """FR-4.8.21: HTMX isteğinde yalnız o siparişin güncel satırı döner; düğme kalkar."""
    data, list_id, item_id, order_id = await _setup_order(db_session)
    await add_order(db_session, data, list_id=list_id, item_id=item_id)
    await _login(async_client, email=data["emails"]["producer"])

    response = await _post_ready(async_client, order_id, csrf=await _csrf(async_client), htmx=True)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "<html" not in response.text
    assert delivery_order_ids(response.text) == [order_id]
    assert element_text(response.text, f"delivery-order-{order_id}-status") == "Teslimata hazır"
    assert not has_form(response.text, ready_url(order_id))


async def test_htmx_conflict_returns_only_the_row(async_client, db_session, fixed_now):
    """FR-4.8.21, FR-4.8.20: HTMX 409 yanıtı ileti taşıyan satırdır; satırın yerine geçer."""
    data, _, _, order_id = await _setup_order(db_session, status="ready_for_pickup")
    await _login(async_client, email=data["emails"]["producer"])

    response = await _post_ready(async_client, order_id, csrf=await _csrf(async_client), htmx=True)

    assert response.status_code == 409
    assert "<html" not in response.text
    # Satıra gider; ortak #htmx-error alanına yönlendirilmez.
    assert "hx-retarget" not in response.headers
    assert delivery_order_ids(response.text) == [order_id]
    assert element_text(response.text, f"delivery-order-{order_id}-error") == ALREADY_READY


async def test_plain_post_returns_to_delivery_page(async_client, db_session, fixed_now):
    """FR-4.8.21: HTMX dışı istek teslim listesine döner; bütün satırlar görünür."""
    data, list_id, item_id, order_id = await _setup_order(db_session)
    other_id = await add_order(db_session, data, list_id=list_id, item_id=item_id)
    await _login(async_client, email=data["emails"]["producer"])

    response = await _post_ready(async_client, order_id, csrf=await _csrf(async_client))

    assert response.status_code == 303
    assert response.headers["location"] == delivery_url(list_id)
    page = await async_client.get(response.headers["location"])
    assert "<html" in page.text
    assert delivery_order_ids(page.text) == [order_id, other_id]
    assert element_text(page.text, f"delivery-order-{order_id}-status") == "Teslimata hazır"
    assert has_form(page.text, ready_url(other_id))
