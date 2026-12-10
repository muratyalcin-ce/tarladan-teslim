"""UC8 Teslimi İşaretle: /pickup ekranı ve teslim kodu doğrulama.

FR-4.9.1 – FR-4.9.11, FR-4.9.17, FR-4.9.19, FR-4.9.20 (teslim kısmı), 4.10 CSRF ve 503,
NFR-5.2.2, NFR-5.2.6. Sayaç, kilit ve eşzamanlılık test_pickup_lock.py dosyasındadır.
Yardımcılar ORM nesnesi değil id ya da düz değer döndürür.
"""

import logging
import re
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

from app.errors import CONNECTION_ERROR_MESSAGE, CSRF_ERROR_MESSAGE, UNEXPECTED_ERROR_MESSAGE
from app.models.delivery_codes import DeliveryCode
from app.models.memberships import Membership
from app.models.notifications import Notification
from app.models.orders import Order
from app.models.users import User
from app.services import harvest_lists as harvest_service
from app.services import pickup as pickup_service
from app.services.delivery import hash_delivery_code
from tests.order_helpers import element_text, form_field_names, has_id, order_state
from tests.test_db_unavailable import _connect_failure
from tests.test_delivery import add_order
from tests.test_orders_create import (
    FIXED_NOW,
    PASSWORD,
    _csrf,
    _extract_form_csrf,
    _login,
    _setup_group,
    _setup_list,
)

VERIFY_URL = "/pickup/verify"
OPENED = "Bölme açıldı."
BAD_FORMAT = "Teslim kodu 6 haneli bir sayıdır."
REJECTED = "Teslim kodu doğrulanamadı. Kodu kontrol edip yeniden deneyin."
# Baştaki sıfır bilerek: kod sayı değil metin olarak işlenmelidir.
CODE = "048213"
OTHER_CODE = "730591"
UNKNOWN_CODE = "999999"
DEADLINE = FIXED_NOW + timedelta(days=7)


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


async def setup_pickup(db_session) -> dict:
    """_setup_group + yayında tek kalemli liste; data'ya list_id ve item_id eklenir."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    return {**data, "list_id": list_id, "item_id": item_ids[0]}


async def add_ready_order(
    db_session,
    data: dict,
    *,
    code: str = CODE,
    user_key: str = "consumer",
    expires_at: datetime = DEADLINE,
    used: bool = False,
) -> int:
    """Teslim noktasındaki sipariş, kodu ve bildirimi; used ise kod önceden kullanılmıştır."""
    membership_id = data["membership_ids"][user_key]
    order_id = await add_order(
        db_session,
        {"membership_ids": {"consumer": membership_id}},
        list_id=data["list_id"],
        item_id=data["item_id"],
        status="picked_up" if used else "ready_for_pickup",
        pickup_deadline=expires_at,
    )
    user_id = await db_session.scalar(
        select(Membership.user_id).where(Membership.id == membership_id)
    )
    db_session.add(
        DeliveryCode(
            order_id=order_id,
            code_hash=hash_delivery_code(code),
            expires_at=expires_at,
            used_at=FIXED_NOW - timedelta(hours=1) if used else None,
        )
    )
    db_session.add(
        Notification(user_id=user_id, order_id=order_id, delivery_code=None if used else code)
    )
    await db_session.commit()
    return order_id


async def post_code(client, code: str | None, *, csrf: str | None, htmx: bool = False):
    data = {}
    if code is not None:
        data["code"] = code
    if csrf is not None:
        data["csrf_token"] = csrf
    return await client.post(
        VERIFY_URL,
        data=data,
        headers={"HX-Request": "true"} if htmx else {},
        follow_redirects=False,
    )


async def attempts(db_session, data: dict, user_key: str = "consumer"):
    """(failed_pickup_count, pickup_locked_until)."""
    row = (
        await db_session.execute(
            select(User.failed_pickup_count, User.pickup_locked_until).where(
                User.email == data["emails"][user_key]
            )
        )
    ).one()
    return tuple(row)


async def pickup_record(db_session, order_id: int):
    """(picked_up_at, used_at, bildirimdeki kod)."""
    row = (
        await db_session.execute(
            select(Order.picked_up_at, DeliveryCode.used_at, Notification.delivery_code)
            .join(DeliveryCode, DeliveryCode.order_id == Order.id)
            .join(Notification, Notification.order_id == Order.id)
            .where(Order.id == order_id)
        )
    ).one()
    return tuple(row)


async def assert_not_picked_up(db_session, order_id: int, code: str = CODE) -> None:
    assert await order_state(db_session, order_id) == ("ready_for_pickup", "paid")
    assert await pickup_record(db_session, order_id) == (None, None, code)


def result_area(page_html: str) -> str:
    """Sonuç alanının ham HTML'i (birebir karşılaştırma için)."""
    match = re.search(r'<div id="pickup-result">.*?</div>', page_html, re.DOTALL)
    assert match is not None, "pickup-result not found"
    return match.group(0)


def _main(page_html: str) -> str:
    match = re.search(r'<main id="main".*?</main>', page_html, re.DOTALL)
    assert match is not None
    return match.group(0)


# FR-4.9.1 ---------------------------------------------------------------------


async def test_page_requires_login_and_returns_after_login(async_client, db_session):
    """FR-4.9.1: oturumsuz istek girişe yönlenir, girişten sonra /pickup'a dönülür."""
    data = await _setup_group(db_session)

    anonymous = await async_client.get("/pickup", follow_redirects=False)
    assert anonymous.status_code == 303
    assert anonymous.headers["location"] == "/login?next=/pickup"

    login_page = await async_client.get(anonymous.headers["location"])
    # Dönüş adresi giriş formunda gizli alan olarak taşınır.
    assert 'name="next" value="/pickup"' in login_page.text
    logged_in = await async_client.post(
        "/login",
        data={
            "email": data["emails"]["consumer"],
            "password": PASSWORD,
            "next": "/pickup",
            "csrf_token": _extract_form_csrf(login_page.text, "/login"),
        },
        follow_redirects=False,
    )
    assert logged_in.status_code == 303
    assert logged_in.headers["location"] == "/pickup"
    page = await async_client.get("/pickup")
    assert page.status_code == 200
    assert "<h1>Teslim noktası</h1>" in page.text


async def test_verify_requires_login(async_client, db_session, fixed_now):
    """Oturumsuz POST girişe yönlenir; next eklenmez (K-040), sipariş değişmez."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)

    response = await post_code(async_client, CODE, csrf=None)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    await assert_not_picked_up(db_session, order_id)


# FR-4.9.2 / FR-4.9.3 ----------------------------------------------------------


async def test_page_has_only_code_field(async_client, db_session, fixed_now):
    """FR-4.9.2, FR-4.9.3: yalnız kod alanı ve düğme; sipariş ya da Tüketici bilgisi yok."""
    data = await setup_pickup(db_session)
    await add_ready_order(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])

    page = await async_client.get("/pickup")

    assert page.status_code == 200
    main = _main(page.text)
    names = set(re.findall(r'<(?:input|select|textarea)[^>]*\sname="([^"]+)"', main))
    assert names == {"csrf_token", "code"}
    assert form_field_names(page.text, VERIFY_URL) == names
    assert re.findall(r"<button[^>]*>(.*?)</button>", main, re.DOTALL) == ["Kodu doğrula"]
    assert element_text(page.text, "pickup-result") == ""
    for text in (CODE, "Domates", "50,00", "Kızılay", "Örnek Kullanıcı", "consumer@example.com"):
        assert text not in main, text


# FR-4.9.4 ---------------------------------------------------------------------


@pytest.mark.parametrize("htmx", [False, True], ids=["plain", "htmx"])
@pytest.mark.parametrize(
    "code",
    [None, "", "04821", "0482130", "04821a", "٠٤٨٢١٣", " 048213", "048213\n"],
    ids=[
        "missing",
        "blank",
        "five-digits",
        "seven-digits",
        "letter",
        "arabic-digits",
        "leading-space",
        "trailing-newline",
    ],
)
async def test_malformed_code_422_keeps_counter(async_client, db_session, fixed_now, code, htmx):
    """FR-4.9.4: 6 ASCII rakam değilse 422 ve biçim iletisi; hatalı deneme sayılmaz."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await post_code(async_client, code, csrf=await _csrf(async_client), htmx=htmx)

    assert response.status_code == 422
    assert element_text(response.text, "pickup-result") == BAD_FORMAT
    if code:
        assert code.strip() not in response.text
    assert await attempts(db_session, data) == (0, None)
    await assert_not_picked_up(db_session, order_id)


# FR-4.9.5 / FR-4.9.11 / K-031 ---------------------------------------------------


@pytest.mark.parametrize("htmx", [False, True], ids=["plain", "htmx"])
async def test_rejected_codes_look_identical(async_client, db_session, fixed_now, htmx):
    """FR-4.9.11, FR-4.9.12: ret nedeni ne olursa olsun yanıt aynı; her biri sayacı artırır.

    Beşinci denemeden sonra kullanıcı kilitlidir; geçerli kodun yanıtı da aynıdır.
    """
    data = await setup_pickup(db_session)
    await add_ready_order(db_session, data, code="111111", user_key="other_consumer")
    await add_ready_order(db_session, data, code="222222", used=True)
    await add_ready_order(
        db_session, data, code="333333", expires_at=FIXED_NOW - timedelta(minutes=1)
    )
    await add_ready_order(db_session, data, code=CODE)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    responses = []
    # Bilinmeyen, başkasının, kullanılmış, süresi dolmuş, bilinmeyen.
    for number, code in enumerate((UNKNOWN_CODE, "111111", "222222", "333333", "888888"), 1):
        responses.append(await post_code(async_client, code, csrf=csrf, htmx=htmx))
        assert (await attempts(db_session, data))[0] == number, code
    responses.append(await post_code(async_client, CODE, csrf=csrf, htmx=htmx))

    assert [response.status_code for response in responses] == [422] * 6
    assert len({result_area(response.text) for response in responses}) == 1
    assert element_text(responses[0].text, "pickup-result") == REJECTED


async def test_other_users_code_keeps_order_ready(async_client, db_session, fixed_now):
    """FR-4.9.5, K-031: A'nın kodunu B girerse ret; A'nın siparişi teslimata hazır kalır."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    await _login(async_client, email=data["emails"]["other_consumer"])

    response = await post_code(async_client, CODE, csrf=await _csrf(async_client))

    assert response.status_code == 422
    assert element_text(response.text, "pickup-result") == REJECTED
    await assert_not_picked_up(db_session, order_id)
    assert await attempts(db_session, data, "other_consumer") == (1, None)
    assert await attempts(db_session, data) == (0, None)


async def test_inactive_membership_rejected(async_client, db_session, fixed_now):
    """FR-4.9.5: sahiplik aktif Tüketici üyeliğidir (require_order_owner ile aynı)."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    await db_session.execute(
        update(Membership)
        .where(Membership.id == data["membership_ids"]["consumer"])
        .values(status="rejected")
    )
    await db_session.commit()
    await _login(async_client, email=data["emails"]["consumer"])

    response = await post_code(async_client, CODE, csrf=await _csrf(async_client))

    assert response.status_code == 422
    assert element_text(response.text, "pickup-result") == REJECTED
    await assert_not_picked_up(db_session, order_id)


# FR-4.9.6 – FR-4.9.9 / FR-4.9.20 ------------------------------------------------


async def test_valid_code_marks_picked_up(async_client, db_session, fixed_now):
    """FR-4.9.6, FR-4.9.7, FR-4.9.20: durum, zamanlar ve bildirimdeki kodun silinmesi.

    Aynı kullanıcının öteki siparişi ve kodu değişmez.
    """
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    other_id = await add_ready_order(db_session, data, code=OTHER_CODE)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await post_code(async_client, CODE, csrf=await _csrf(async_client))

    assert response.status_code == 200
    assert element_text(response.text, "pickup-result") == OPENED
    assert await order_state(db_session, order_id) == ("picked_up", "paid")
    assert await pickup_record(db_session, order_id) == (FIXED_NOW, FIXED_NOW, None)
    await assert_not_picked_up(db_session, other_id, OTHER_CODE)

    notifications = await async_client.get("/notifications")
    assert CODE not in notifications.text
    assert OTHER_CODE in notifications.text


@pytest.mark.parametrize("htmx", [False, True], ids=["plain", "htmx"])
async def test_success_shows_no_order_or_locker_info(async_client, db_session, fixed_now, htmx):
    """FR-4.9.8: başarıda yalnız ileti; sipariş bilgisi, bölme numarası ve kod yok."""
    data = await setup_pickup(db_session)
    await add_ready_order(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await post_code(async_client, CODE, csrf=await _csrf(async_client), htmx=htmx)

    assert response.status_code == 200
    # Tam eşitlik: alanda iletiden başka hiçbir metin (ör. bölme numarası) yok.
    assert element_text(response.text, "pickup-result") == OPENED
    assert CODE not in response.text
    content = response.text if htmx else _main(response.text)
    for text in ("Domates", "50,00", "Kızılay", "Örnek Kullanıcı"):
        assert text not in content, text


@pytest.mark.parametrize(
    ("code", "status_code", "text"), [(CODE, 200, OPENED), (UNKNOWN_CODE, 422, REJECTED)]
)
async def test_htmx_returns_only_result_area(
    async_client, db_session, fixed_now, code, status_code, text
):
    """FR-4.9.9: HTMX isteğinde yalnız sonuç alanı döner ve hedefine gider."""
    data = await setup_pickup(db_session)
    await add_ready_order(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await post_code(async_client, code, csrf=await _csrf(async_client), htmx=True)

    assert response.status_code == status_code
    assert element_text(response.text, "pickup-result") == text
    assert response.text.strip() == result_area(response.text)
    assert "hx-retarget" not in response.headers


@pytest.mark.parametrize(
    ("code", "status_code", "text"), [(CODE, 200, OPENED), (UNKNOWN_CODE, 422, REJECTED)]
)
async def test_plain_post_returns_page(
    async_client, db_session, fixed_now, code, status_code, text
):
    """FR-4.9.9: HTMX dışında /pickup sayfası aynı durum koduyla döner; kod geri basılmaz."""
    data = await setup_pickup(db_session)
    await add_ready_order(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await post_code(async_client, code, csrf=await _csrf(async_client))

    assert response.status_code == status_code
    assert "<html" in response.text
    assert element_text(response.text, "pickup-result") == text
    assert form_field_names(response.text, VERIFY_URL) == {"csrf_token", "code"}
    assert code not in response.text


# FR-4.9.10 --------------------------------------------------------------------


@pytest.mark.parametrize("htmx", [False, True], ids=["plain", "htmx"])
async def test_failure_rolls_everything_back(
    async_client, db_session, fixed_now, monkeypatch, htmx
):
    """FR-4.9.10: son yazımdan sonraki hata durum, kullanım zamanı, kod ve sayacı geri alır."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    original = pickup_service._clear_notification_code
    written: list[tuple] = []

    async def _write_then_fail(db, *, order_id):
        await original(db, order_id=order_id)
        # Hatadan hemen önce bütün kayıtlar bu işlemde yazılmış durumda.
        written.append(await pickup_record(db, order_id))
        raise SQLAlchemyError("forced")

    monkeypatch.setattr(pickup_service, "_clear_notification_code", _write_then_fail)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    await post_code(async_client, UNKNOWN_CODE, csrf=csrf)

    response = await post_code(async_client, CODE, csrf=csrf, htmx=htmx)

    assert written == [(FIXED_NOW, FIXED_NOW, None)]
    assert response.status_code == 500
    assert element_text(response.text, "pickup-result") == UNEXPECTED_ERROR_MESSAGE
    await assert_not_picked_up(db_session, order_id)
    assert await attempts(db_session, data) == (1, None)


# FR-4.9.17 / FR-4.9.19 / FR-4.10.17 ---------------------------------------------


async def test_code_is_single_use(async_client, db_session, fixed_now):
    """FR-4.9.17: aynı kod ikinci girişte reddedilir; ilk teslim kaydı değişmez."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    first = await post_code(async_client, CODE, csrf=csrf)
    record = await pickup_record(db_session, order_id)
    second = await post_code(async_client, CODE, csrf=csrf)

    assert (first.status_code, second.status_code) == (200, 422)
    assert element_text(second.text, "pickup-result") == REJECTED
    assert await pickup_record(db_session, order_id) == record


@pytest.mark.parametrize(
    ("offset", "accepted"),
    [(timedelta(minutes=-1), True), (timedelta(0), False), (timedelta(minutes=1), False)],
    ids=["minute-before", "exact-end", "minute-after"],
)
async def test_code_expiry_boundary(async_client, db_session, monkeypatch, offset, accepted):
    """FR-4.9.19, FR-4.10.17: bitişten 1 dakika önce kabul; bitiş anında ve sonra ret."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    monkeypatch.setattr(harvest_service, "utc_now", lambda: DEADLINE + offset)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await post_code(async_client, CODE, csrf=await _csrf(async_client))

    if accepted:
        assert response.status_code == 200
        assert await order_state(db_session, order_id) == ("picked_up", "paid")
    else:
        assert response.status_code == 422
        assert element_text(response.text, "pickup-result") == REJECTED
        assert await order_state(db_session, order_id) == ("ready_for_pickup", "paid")


# 4.10 / NFR-5.2.2 / NFR-5.2.6 ---------------------------------------------------


@pytest.mark.parametrize("code", [CODE, UNKNOWN_CODE], ids=["valid-code", "unknown-code"])
@pytest.mark.parametrize("htmx", [False, True], ids=["plain", "htmx"])
@pytest.mark.parametrize("csrf", [None, "gecersiz"], ids=["missing", "invalid"])
async def test_csrf_required_keeps_counter(async_client, db_session, fixed_now, csrf, htmx, code):
    """CSRF belirteci yoksa ya da yanlışsa 403; sipariş ve sayaç değişmez."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await post_code(async_client, code, csrf=csrf, htmx=htmx)

    assert response.status_code == 403
    assert element_text(response.text, "pickup-result") == CSRF_ERROR_MESSAGE
    assert ("<html" in response.text) is not htmx
    assert await attempts(db_session, data) == (0, None)
    await assert_not_picked_up(db_session, order_id)


async def test_connection_error_503(async_client, db_session, fixed_now, monkeypatch):
    """FR-4.10.22: veritabanına ulaşılamazsa 503; HTMX'te ortak hata alanına gider."""
    data = await setup_pickup(db_session)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    async def _fail(db, user_id):
        raise _connect_failure()

    monkeypatch.setattr(pickup_service, "_lock_user", _fail)

    response = await post_code(async_client, CODE, csrf=csrf, htmx=True)

    assert response.status_code == 503
    assert CONNECTION_ERROR_MESSAGE in response.text
    assert response.headers["hx-retarget"] == "#htmx-error"
    assert not has_id(response.text, "pickup-result")


async def test_responses_are_not_cached(async_client, db_session, fixed_now):
    """NFR-5.2.2: sayfa ve bütün doğrulama yanıtları no-store taşır."""
    data = await setup_pickup(db_session)
    await add_ready_order(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    responses = [
        await async_client.get("/pickup"),
        await post_code(async_client, CODE, csrf=None),
        await post_code(async_client, "12", csrf=csrf),
        await post_code(async_client, UNKNOWN_CODE, csrf=csrf, htmx=True),
        await post_code(async_client, CODE, csrf=csrf),
    ]

    assert [response.status_code for response in responses] == [200, 403, 422, 422, 200]
    for response in responses:
        assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    ("case", "status_code"), [("success", 200), ("rejected", 422), ("db-error", 500)]
)
async def test_code_not_logged(
    async_client, db_session, fixed_now, monkeypatch, caplog, case, status_code
):
    """NFR-5.2.6: kod başarıda, rette ve kodu taşıyan veritabanı hatasında günlüğe yazılmaz."""
    data = await setup_pickup(db_session)
    if case != "rejected":
        await add_ready_order(db_session, data)
    if case == "db-error":

        async def _fail(db, *, user_id, code, now):
            raise SQLAlchemyError(f"parameters: {code}")

        monkeypatch.setattr(pickup_service, "_lock_matching_code", _fail)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    caplog.set_level(logging.DEBUG, logger="app")

    response = await post_code(async_client, CODE, csrf=csrf)

    assert response.status_code == status_code
    assert ("Pickup verification database error" in caplog.text) is (case == "db-error")
    assert CODE not in caplog.text
