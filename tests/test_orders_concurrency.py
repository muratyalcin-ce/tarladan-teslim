"""UC5 Ön Sipariş Ver: eşzamanlı sipariş, ödeme ve okuma anında iptal (FR-4.6.13,
FR-4.6.22, FR-4.6.24, FR-4.6.31).

Kararlılık: iki istek de servisteki kilit fonksiyonundan (_lock_items) hemen önce
bir asyncio.Barrier'da buluşur. Böylece ikisi de bütün ön kontrolleri geçmiş olarak
aynı anda SELECT ... FOR UPDATE'e girer; biri kilidi alır, öteki veritabanında
bekler. Hangisinin kazandığından bağımsız sonuç aynıdır.

Her istek uygulamanın kendi oturumunu (app.db.SessionLocal) ve havuzdan ayrı bir
bağlantıyı kullanır; testlerde get_session override edilmez. Bekleme bu yüzden iki
ayrı PostgreSQL oturumu arasındaki gerçek satır kilidi beklemesidir.
"""

import asyncio
from datetime import timedelta
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.services import harvest_lists as harvest_service
from app.services import orders as orders_service
from app.services.orders import UNPAID_ORDER_LIMIT_MESSAGE
from tests.order_helpers import (
    ALREADY_PAID,
    CANCELLED,
    element_text,
    insert_order,
    order_state,
    post_payment,
)
from tests.test_orders_create import (
    EGG,
    FIXED_NOW,
    OPEN_DEADLINE,
    TOMATO,
    _csrf,
    _element_text,
    _login,
    _order_count,
    _order_item_count,
    _post_order,
    _remaining,
    _setup_group,
    _setup_list,
)

TIMEOUT_SECONDS = 15


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


@pytest.fixture
def lock_barrier(monkeypatch):
    """İki isteği kilit sorgusundan hemen önce buluşturan bariyer."""
    barrier = asyncio.Barrier(2)
    original = orders_service._lock_items

    async def _wait_then_lock(db, **kwargs):
        await barrier.wait()
        return await original(db, **kwargs)

    monkeypatch.setattr(orders_service, "_lock_items", _wait_then_lock)
    return barrier


def _new_client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


async def _run_together(*requests):
    """İstekleri birlikte çalıştırır; takılırsa zaman aşımıyla düşer, asılı kalmaz.

    Zaman aşımında görevler iptal edilir; uygulamanın oturumu async with çıkışında
    kapanır ve açık işlem geri alınır, sonraki testin TRUNCATE'i kilide takılmaz.
    """
    async with asyncio.timeout(TIMEOUT_SECONDS):
        results = await asyncio.gather(*requests, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return results


async def test_concurrent_orders_for_last_unit(db_session, fixed_now, lock_barrier):
    """FR-4.6.13: son birim için iki eşzamanlı sipariş → biri 303, öteki 409; kalan 0."""
    data = await _setup_group(db_session)
    list_id, (item_id,) = await _setup_list(
        db_session, data, items=(("Domates", "kg", Decimal("25.00"), 1),)
    )

    async with _new_client() as first, _new_client() as second:
        await _login(first, email=data["emails"]["consumer"])
        await _login(second, email=data["emails"]["other_consumer"])
        first_csrf = await _csrf(first)
        second_csrf = await _csrf(second)

        responses = await _run_together(
            _post_order(first, list_id, csrf=first_csrf, quantities={item_id: "1"}),
            _post_order(second, list_id, csrf=second_csrf, quantities={item_id: "1"}),
        )

    assert sorted(response.status_code for response in responses) == [303, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert (
        _element_text(loser.text, f"quantity_{item_id}-error")
        == "En çok 0 kg sipariş verebilirsiniz."
    )
    assert await _remaining(db_session, item_id) == 0
    assert await _order_count(db_session) == 1
    assert await _order_item_count(db_session) == 1


async def test_concurrent_multi_item_orders_no_deadlock(db_session, fixed_now, lock_barrier):
    """FR-4.6.13: aynı iki kalemi farklı alan sırasıyla isteyen eşzamanlı siparişler
    kimlik sırasıyla kilitlendiği için kilitlenmeden ikisi de kaydedilir."""
    data = await _setup_group(db_session)
    list_id, (tomato_id, egg_id) = await _setup_list(db_session, data, items=(TOMATO, EGG))

    async with _new_client() as first, _new_client() as second:
        await _login(first, email=data["emails"]["consumer"])
        await _login(second, email=data["emails"]["other_consumer"])
        first_csrf = await _csrf(first)
        second_csrf = await _csrf(second)

        responses = await _run_together(
            _post_order(first, list_id, csrf=first_csrf, quantities={tomato_id: "2", egg_id: "1"}),
            _post_order(
                second, list_id, csrf=second_csrf, quantities={egg_id: "1", tomato_id: "3"}
            ),
        )

    assert [response.status_code for response in responses] == [303, 303]
    assert await _remaining(db_session, tomato_id) == 5
    assert await _remaining(db_session, egg_id) == 1
    assert await _order_count(db_session) == 2
    assert await _order_item_count(db_session) == 4


@pytest.fixture
def order_lock_barrier(monkeypatch):
    """Ödeme (sipariş kilidi) ve okuma anında iptal (süresi geçmiş sipariş kilidi)
    isteklerini kilit sorgusundan hemen önce buluşturan bariyer."""
    barrier = asyncio.Barrier(2)
    original_lock_order = orders_service._lock_order
    original_lock_expired = orders_service._lock_expired_orders

    async def _wait_then_lock_order(db, *args, **kwargs):
        await barrier.wait()
        return await original_lock_order(db, *args, **kwargs)

    async def _wait_then_lock_expired(db, *args, **kwargs):
        await barrier.wait()
        return await original_lock_expired(db, *args, **kwargs)

    monkeypatch.setattr(orders_service, "_lock_order", _wait_then_lock_order)
    monkeypatch.setattr(orders_service, "_lock_expired_orders", _wait_then_lock_expired)
    return barrier


async def _pending_order(db_session, client, data) -> tuple[int, int]:
    """Açık listede 3 birimlik ödeme bekleyen sipariş (kalan 10 → 7); (item_id, order_id).

    Kurulum, kilitleme bariyerine takılmamak için servisten doğrudan yazılır; istek
    yarışı yalnız aşağıdaki eşzamanlı çağrılarda başlar.
    """
    list_id, (item_id,) = await _setup_list(db_session, data)
    result = await orders_service.create_order(
        db_session,
        harvest_list_id=list_id,
        consumer_membership_id=data["membership_ids"]["consumer"],
        quantities={item_id: 3},
    )
    assert result.order_id is not None
    return item_id, result.order_id


async def test_concurrent_payments_one_wins(db_session, fixed_now, order_lock_barrier):
    """FR-4.6.22, FR-4.6.24: aynı siparişe iki eşzamanlı ödeme → biri 303, öteki 409."""
    data = await _setup_group(db_session)

    async with _new_client() as first, _new_client() as second:
        await _login(first, email=data["emails"]["consumer"])
        await _login(second, email=data["emails"]["consumer"])
        _, order_id = await _pending_order(db_session, first, data)

        responses = await _run_together(
            post_payment(first, order_id, csrf=await _csrf(first)),
            post_payment(second, order_id, csrf=await _csrf(second)),
        )

    assert sorted(response.status_code for response in responses) == [303, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert element_text(loser.text, "payment-error") == ALREADY_PAID
    assert await order_state(db_session, order_id) == ("paid", "paid")


async def test_payment_and_read_cancel_race(db_session, fixed_now, monkeypatch, order_lock_barrier):
    """FR-4.6.31, FR-4.6.24: kapanmış listede ödeme ile okuma anında iptal yarışı →
    sipariş iptal edilir, ödeme 409 "iptal edildi", stok bir kez geri yazılır."""
    data = await _setup_group(db_session)

    async with _new_client() as payer, _new_client() as reader:
        await _login(payer, email=data["emails"]["consumer"])
        await _login(reader, email=data["emails"]["consumer"])
        item_id, order_id = await _pending_order(db_session, payer, data)
        payer_csrf = await _csrf(payer)
        monkeypatch.setattr(harvest_service, "utc_now", lambda: OPEN_DEADLINE)

        payment, read = await _run_together(
            post_payment(payer, order_id, csrf=payer_csrf),
            reader.get("/orders"),
        )

    assert payment.status_code == 409
    assert element_text(payment.text, "payment-error") == CANCELLED
    assert read.status_code == 200
    assert await order_state(db_session, order_id) == ("cancelled", "unpaid")
    assert await _remaining(db_session, item_id) == 10


async def test_concurrent_reads_restore_stock_once(
    db_session, fixed_now, monkeypatch, order_lock_barrier
):
    """FR-4.6.31, FR-4.6.32: iki istek aynı anda okuma anında iptali tetikler →
    sipariş iptal edilir, kalan miktar yalnız bir kez geri yazılır, kilitlenme olmaz."""
    data = await _setup_group(db_session)

    async with _new_client() as first, _new_client() as second:
        await _login(first, email=data["emails"]["consumer"])
        await _login(second, email=data["emails"]["consumer"])
        item_id, order_id = await _pending_order(db_session, first, data)
        monkeypatch.setattr(harvest_service, "utc_now", lambda: OPEN_DEADLINE)

        responses = await _run_together(first.get("/orders"), second.get("/orders"))

    assert [response.status_code for response in responses] == [200, 200]
    assert await order_state(db_session, order_id) == ("cancelled", "unpaid")
    assert await _remaining(db_session, item_id) == 10


async def test_concurrent_same_consumer_orders_cannot_bypass_unpaid_limit(
    db_session, fixed_now, lock_barrier
):
    """Aynı tüketicinin farklı kalemlerden eşzamanlı iki siparişi limitten kaçamaz.

    İki istek de _lock_items öncesi bariyerde buluşur; farklı kalemleri kilitledikten
    sonra tüketici üyeliği kilidinde sıraya girer. Biri ikinci siparişi oluşturur,
    öteki 409 limit iletisi alır.
    """
    data = await _setup_group(db_session)
    list_id, (tomato_id, egg_id) = await _setup_list(db_session, data, items=(TOMATO, EGG))
    await insert_order(
        db_session,
        list_id=list_id,
        membership_id=data["membership_ids"]["consumer"],
        lines=[(tomato_id, "Domates", "kg", 1, Decimal("25.00"))],
        created_at=FIXED_NOW,
    )

    async with _new_client() as first, _new_client() as second:
        await _login(first, email=data["emails"]["consumer"])
        await _login(second, email=data["emails"]["consumer"])
        first_csrf = await _csrf(first)
        second_csrf = await _csrf(second)

        responses = await _run_together(
            _post_order(first, list_id, csrf=first_csrf, quantities={tomato_id: "1"}),
            _post_order(second, list_id, csrf=second_csrf, quantities={egg_id: "1"}),
        )

    assert sorted(response.status_code for response in responses) == [303, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert _element_text(loser.text, "order-error") == UNPAID_ORDER_LIMIT_MESSAGE
    assert await _order_count(db_session) == 2
    assert await _order_item_count(db_session) == 2
    tomato_remaining = await _remaining(db_session, tomato_id)
    egg_remaining = await _remaining(db_session, egg_id)
    assert (tomato_remaining, egg_remaining) in ((9, 3), (10, 2))


async def test_payment_and_open_list_window_cancel_race(
    db_session, fixed_now, monkeypatch, order_lock_barrier
):
    """Açık listede 30 dk dolunca ödeme ile okuma anında iptal yarışı: iptal, 409, stok bir kez."""
    data = await _setup_group(db_session)

    async with _new_client() as payer, _new_client() as reader:
        await _login(payer, email=data["emails"]["consumer"])
        await _login(reader, email=data["emails"]["consumer"])
        item_id, order_id = await _pending_order(db_session, payer, data)
        payer_csrf = await _csrf(payer)
        monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW + timedelta(minutes=30))

        payment, read = await _run_together(
            post_payment(payer, order_id, csrf=payer_csrf),
            reader.get("/orders"),
        )

    assert payment.status_code == 409
    assert element_text(payment.text, "payment-error") == CANCELLED
    assert read.status_code == 200
    assert await order_state(db_session, order_id) == ("cancelled", "unpaid")
    assert await _remaining(db_session, item_id) == 10
