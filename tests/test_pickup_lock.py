"""UC8 Teslimi İşaretle: hatalı deneme sayacı, 15 dakikalık kilit ve eşzamanlı doğrulama.

FR-4.9.12 – FR-4.9.16, FR-4.9.18 ve K-027. Ekran ve doğrulama test_pickup.py dosyasındadır.
"""

import asyncio
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.models.users import User
from app.services import harvest_lists as harvest_service
from app.services import pickup as pickup_service
from tests.order_helpers import element_text, order_state
from tests.test_orders_concurrency import _new_client, _run_together
from tests.test_orders_create import FIXED_NOW, _csrf, _login
from tests.test_pickup import (
    BAD_FORMAT,
    CODE,
    OPENED,
    OTHER_CODE,
    REJECTED,
    UNKNOWN_CODE,
    add_ready_order,
    assert_not_picked_up,
    attempts,
    pickup_record,
    post_code,
    setup_pickup,
)

LOCK_END = FIXED_NOW + timedelta(minutes=15)


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


async def _set_attempts(
    db_session, data: dict, *, count: int, locked_until: datetime | None = None
) -> None:
    await db_session.execute(
        update(User)
        .where(User.email == data["emails"]["consumer"])
        .values(failed_pickup_count=count, pickup_locked_until=locked_until)
    )
    await db_session.commit()


async def test_fifth_failure_locks_for_15_minutes(async_client, db_session, fixed_now):
    """FR-4.9.12, FR-4.9.13: her hata sayılır; beşincide kilit, altıncıda doğru kod da ret."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    for number in range(1, 6):
        response = await post_code(async_client, UNKNOWN_CODE, csrf=csrf)
        assert response.status_code == 422
        assert await attempts(db_session, data) == (number, LOCK_END if number == 5 else None)

    sixth = await post_code(async_client, CODE, csrf=csrf)

    assert sixth.status_code == 422
    assert element_text(sixth.text, "pickup-result") == REJECTED
    await assert_not_picked_up(db_session, order_id)


async def test_locked_user_rejected_even_with_valid_code(async_client, db_session, fixed_now):
    """FR-4.9.14: kilidin bitmesine 1 saniye kala doğru kod da ret; kilit uzamaz."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    locked_until = FIXED_NOW + timedelta(seconds=1)
    await _set_attempts(db_session, data, count=5, locked_until=locked_until)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await post_code(async_client, CODE, csrf=await _csrf(async_client))

    assert response.status_code == 422
    assert element_text(response.text, "pickup-result") == REJECTED
    assert await attempts(db_session, data) == (5, locked_until)
    await assert_not_picked_up(db_session, order_id)


@pytest.mark.parametrize("code", ["", "123", "abcdef", UNKNOWN_CODE])
async def test_locked_user_malformed_code_generic(async_client, db_session, fixed_now, code):
    """FR-4.9.14: kilitliyken biçimsiz kod da genel ret alır; sayaç ve kilit değişmez."""
    data = await setup_pickup(db_session)
    await _set_attempts(db_session, data, count=5, locked_until=LOCK_END)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await post_code(async_client, code, csrf=await _csrf(async_client))

    assert response.status_code == 422
    assert element_text(response.text, "pickup-result") == REJECTED
    assert await attempts(db_session, data) == (5, LOCK_END)


async def test_lock_applies_only_to_that_user(async_client, db_session, fixed_now):
    """FR-4.9.15: biri kilitliyken öteki kullanıcı kendi koduyla başarılı olur."""
    data = await setup_pickup(db_session)
    locked_order = await add_ready_order(db_session, data)
    other_order = await add_ready_order(
        db_session, data, code=OTHER_CODE, user_key="other_consumer"
    )
    await _set_attempts(db_session, data, count=5, locked_until=LOCK_END)
    await _login(async_client, email=data["emails"]["consumer"])
    locked = await post_code(async_client, CODE, csrf=await _csrf(async_client))

    async with _new_client() as other:
        await _login(other, email=data["emails"]["other_consumer"])
        opened = await post_code(other, OTHER_CODE, csrf=await _csrf(other))

    assert (locked.status_code, opened.status_code) == (422, 200)
    assert element_text(opened.text, "pickup-result") == OPENED
    await assert_not_picked_up(db_session, locked_order)
    assert await order_state(db_session, other_order) == ("picked_up", "paid")
    assert await attempts(db_session, data) == (5, LOCK_END)


async def test_login_lock_fields_untouched(async_client, db_session, fixed_now):
    """K-027: teslim kodu kilidi giriş sayacını değiştirmez ve girişi engellemez."""
    data = await setup_pickup(db_session)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    for _ in range(5):
        await post_code(async_client, UNKNOWN_CODE, csrf=csrf)

    assert await attempts(db_session, data) == (5, LOCK_END)
    row = (
        await db_session.execute(
            select(User.failed_login_count, User.locked_until).where(
                User.email == data["emails"]["consumer"]
            )
        )
    ).one()
    assert tuple(row) == (0, None)
    async with _new_client() as second:
        await _login(second, email=data["emails"]["consumer"])


async def test_success_resets_counter(async_client, db_session, fixed_now):
    """FR-4.9.16: başarılı doğrulama sayacı sıfırlar; sonraki hata yeniden 1'den sayılır."""
    data = await setup_pickup(db_session)
    await add_ready_order(db_session, data)
    await _set_attempts(db_session, data, count=4)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    success = await post_code(async_client, CODE, csrf=csrf)
    assert success.status_code == 200
    assert await attempts(db_session, data) == (0, None)

    await post_code(async_client, UNKNOWN_CODE, csrf=csrf)
    assert await attempts(db_session, data) == (1, None)


@pytest.mark.parametrize(
    ("code", "status_code", "text", "count"),
    [(CODE, 200, OPENED, 0), (UNKNOWN_CODE, 422, REJECTED, 1), ("12", 422, BAD_FORMAT, 0)],
    ids=["valid", "unknown", "malformed"],
)
@pytest.mark.parametrize("elapsed", [timedelta(0), timedelta(minutes=1)], ids=["exact", "after"])
async def test_expired_lock_resets_counter(
    async_client, db_session, fixed_now, code, status_code, text, count, elapsed
):
    """FR-4.9.16, FR-4.10.17: kilit bitiş anında kalkar ve sayaç sıfırdan başlar."""
    data = await setup_pickup(db_session)
    await add_ready_order(db_session, data)
    await _set_attempts(db_session, data, count=5, locked_until=FIXED_NOW - elapsed)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await post_code(async_client, code, csrf=await _csrf(async_client))

    assert response.status_code == status_code
    assert element_text(response.text, "pickup-result") == text
    assert await attempts(db_session, data) == (count, None)


async def test_concurrent_posts_one_wins(db_session, fixed_now, monkeypatch):
    """FR-4.9.18: aynı kodla eşzamanlı iki POST → biri 200, öteki 422; tek teslim kaydı.

    İki istek kullanıcı kilidinden hemen önce bir bariyerde buluşur; kaybeden satır
    kilidini veritabanında bekler.
    """
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data)
    barrier = asyncio.Barrier(2)
    original = pickup_service._lock_user

    async def _wait_then_lock(db, user_id):
        await barrier.wait()
        return await original(db, user_id)

    monkeypatch.setattr(pickup_service, "_lock_user", _wait_then_lock)

    async with _new_client() as first, _new_client() as second:
        await _login(first, email=data["emails"]["consumer"])
        await _login(second, email=data["emails"]["consumer"])
        first_csrf = await _csrf(first)
        second_csrf = await _csrf(second)

        responses = await _run_together(
            post_code(first, CODE, csrf=first_csrf),
            post_code(second, CODE, csrf=second_csrf),
        )

    assert sorted(response.status_code for response in responses) == [200, 422]
    loser = next(response for response in responses if response.status_code == 422)
    assert element_text(loser.text, "pickup-result") == REJECTED
    assert await order_state(db_session, order_id) == ("picked_up", "paid")
    assert await pickup_record(db_session, order_id) == (FIXED_NOW, FIXED_NOW, None)
    # Kazanan sayacı sıfırlar, kaybeden bir hatalı deneme sayılır.
    assert await attempts(db_session, data) == (1, None)
