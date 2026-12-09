"""UC5 Ön Sipariş Ver: eşzamanlı siparişlerde stok tutarlılığı (FR-4.6.13).

Kararlılık: iki istek de servisteki kilit fonksiyonundan (_lock_items) hemen önce
bir asyncio.Barrier'da buluşur. Böylece ikisi de bütün ön kontrolleri geçmiş olarak
aynı anda SELECT ... FOR UPDATE'e girer; biri kilidi alır, öteki veritabanında
bekler. Hangisinin kazandığından bağımsız sonuç aynıdır.

Her istek uygulamanın kendi oturumunu (app.db.SessionLocal) ve havuzdan ayrı bir
bağlantıyı kullanır; testlerde get_session override edilmez. Bekleme bu yüzden iki
ayrı PostgreSQL oturumu arasındaki gerçek satır kilidi beklemesidir.
"""

import asyncio
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.services import harvest_lists as harvest_service
from app.services import orders as orders_service
from tests.test_orders_create import (
    EGG,
    FIXED_NOW,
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
