"""UC6 Toplama Listesini Oluştur: GET /harvest-lists/{list_id}/collection.

FR-4.7.1 – FR-4.7.11, UC6 A1–A5 ve sayfanın okuma anında iptali (FR-4.6.31).
Siparişler insert_order ile doğrudan yazılır (stok değişmez); yardımcılar ORM
nesnesi değil id ya da düz değer döndürür.
"""

import html
import re
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.groups import Group
from app.models.order_items import OrderItem
from app.models.orders import Order
from app.permissions import ROLE_PRODUCER, STATUS_ACTIVE
from app.security import build_login_redirect_url
from app.services import harvest_lists as harvest_service
from app.services import orders as orders_service
from tests.factories import create_membership, create_user
from tests.order_helpers import (
    PAID_STATUSES,
    element_text,
    has_id,
    insert_order,
    order_state,
)
from tests.test_orders_create import (
    FIXED_NOW,
    OPEN_DEADLINE,
    PASSWORD,
    TOMATO,
    _csrf,
    _login,
    _remaining,
    _setup_group,
    _setup_list,
)

EMPTY_MESSAGE = "Bu listede ödenmiş sipariş yok."
HEADER = ["Ürün", "Birim", "Toplam miktar"]
OTHER_PRODUCER_EMAIL = "other_producer@example.com"
POTATO = ("Patates", "kg", Decimal("12.00"), 100)
STRAWBERRY = ("Çilek", "kg", Decimal("80.00"), 100)
OLIVE = ("Zeytin", "kg", Decimal("150.00"), 100)


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


def _url(list_id: int) -> str:
    return f"/harvest-lists/{list_id}/collection"


async def _add_producer(db_session: AsyncSession, group_id: int) -> str:
    """Gruba ikinci bir aktif Üretici ekler; e-postasını döndürür."""
    group = await db_session.get(Group, group_id)
    user = await create_user(db_session, email=OTHER_PRODUCER_EMAIL, password=PASSWORD)
    await create_membership(
        db_session, user=user, group=group, role=ROLE_PRODUCER, status=STATUS_ACTIVE
    )
    return OTHER_PRODUCER_EMAIL


async def _order(
    db_session: AsyncSession,
    data: dict,
    *,
    list_id: int,
    item_id: int,
    quantity: int,
    status: str,
    pickup_deadline=None,
) -> int:
    return await insert_order(
        db_session,
        list_id=list_id,
        membership_id=data["membership_ids"]["consumer"],
        lines=[(item_id, "Domates", "kg", quantity, Decimal("25.00"))],
        status=status,
        pickup_deadline=pickup_deadline,
    )


def _main(page_html: str) -> str:
    match = re.search(r'<main id="main"[^>]*>(.*?)</main>', page_html, re.DOTALL)
    assert match is not None, "<main> not found"
    return match.group(1)


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", fragment)).split())


def collection_rows(page_html: str) -> list[tuple[int, list[str]]]:
    """Tablo satırları sayfadaki sırayla: (harvest_list_item_id, [td metinleri])."""
    return [
        (int(item_id), [_text(cell) for cell in re.findall(r"<td>(.*?)</td>", body, re.DOTALL)])
        for item_id, body in re.findall(
            r'<tr id="collection-item-(\d+)">(.*?)</tr>', page_html, re.DOTALL
        )
    ]


def collection_totals(page_html: str) -> dict[int, int]:
    return {item_id: int(cells[2]) for item_id, cells in collection_rows(page_html)}


def collection_header(page_html: str) -> list[str]:
    match = re.search(r'<table id="collection-table">(.*?)</table>', page_html, re.DOTALL)
    assert match is not None, "collection table not found"
    return [_text(cell) for cell in re.findall(r"<th[^>]*>(.*?)</th>", match.group(1), re.DOTALL)]


async def _db_paid_sums(db_session: AsyncSession, list_id: int) -> dict[int, int]:
    """Testin kendi SUM'ı: ödenmiş siparişlerin kalem başına miktar toplamı."""
    db_session.expire_all()
    rows = (
        await db_session.execute(
            select(OrderItem.harvest_list_item_id, func.sum(OrderItem.quantity))
            .join(Order, Order.id == OrderItem.order_id)
            .where(Order.harvest_list_id == list_id, Order.status.in_(PAID_STATUSES))
            .group_by(OrderItem.harvest_list_item_id)
        )
    ).all()
    return {item_id: int(total) for item_id, total in rows}


# FR-4.7.1 / FR-4.7.2 / A3 -----------------------------------------------------


async def test_owner_gets_collection(async_client, db_session, fixed_now):
    """FR-4.7.1: listenin sahibi Üretici toplama listesini açar."""
    data = await _setup_group(db_session)
    list_id, _ = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(_url(list_id))

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("user_key", ["other_producer", "manager", "consumer"])
async def test_non_owner_forbidden(async_client, db_session, fixed_now, user_key):
    """FR-4.7.1, UC6 A1: başka Üretici, Grup Yöneticisi ve Tüketici 403 alır."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    await _order(db_session, data, list_id=list_id, item_id=item_ids[0], quantity=2, status="paid")
    if user_key == "other_producer":
        email = await _add_producer(db_session, data["group_id"])
    else:
        email = data["emails"][user_key]
    await _login(async_client, email=email)

    response = await async_client.get(_url(list_id))

    assert response.status_code == 403
    assert has_id(response.text, "collection-table") is False


async def test_unknown_list_404(async_client, db_session, fixed_now):
    """FR-4.7.2, UC6 A2: bilinmeyen liste 404."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(_url(999_999))

    assert response.status_code == 404


async def test_requires_login(async_client, db_session, fixed_now):
    """UC6 A3: oturumsuz istek giriş sayfasına yönlendirilir."""
    data = await _setup_group(db_session)
    list_id, _ = await _setup_list(db_session, data)

    response = await async_client.get(_url(list_id), follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == build_login_redirect_url(_url(list_id))


# FR-4.7.3 ---------------------------------------------------------------------


async def test_only_paid_orders_counted(async_client, db_session, fixed_now):
    """FR-4.7.3: yalnız ödendi, teslimata hazır, teslim edildi ve Alınmadı sayılır.

    Miktarlar ikinin kuvvetleri: toplam hangi siparişlerin sayıldığını tek başına gösterir.
    """
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    item_id = item_ids[0]
    for quantity, status, pickup_deadline in (
        (1, "pending_payment", None),
        (2, "paid", None),
        (4, "ready_for_pickup", FIXED_NOW + timedelta(days=3)),
        (8, "picked_up", None),
        (16, "ready_for_pickup", FIXED_NOW - timedelta(hours=1)),  # Alınmadı
        (32, "cancelled", None),
    ):
        await _order(
            db_session,
            data,
            list_id=list_id,
            item_id=item_id,
            quantity=quantity,
            status=status,
            pickup_deadline=pickup_deadline,
        )
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(_url(list_id))

    assert response.status_code == 200
    assert collection_totals(response.text) == {item_id: 2 + 4 + 8 + 16}


# FR-4.7.4 / FR-4.7.7 ----------------------------------------------------------


async def test_totals_equal_db_sum(async_client, db_session, fixed_now):
    """FR-4.7.4, FR-4.7.7: aynı kalemin ödenmiş siparişleri toplanır; DB SUM ile birebir."""
    data = await _setup_group(db_session)
    list_id, (item_a, item_b) = await _setup_list(db_session, data, items=(TOMATO, POTATO))
    for item_id, quantity, status in (
        (item_a, 3, "paid"),
        (item_a, 5, "picked_up"),
        (item_b, 2, "paid"),
        (item_b, 7, "pending_payment"),
    ):
        await _order(
            db_session, data, list_id=list_id, item_id=item_id, quantity=quantity, status=status
        )
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(_url(list_id))

    totals = collection_totals(response.text)
    assert totals == {item_a: 8, item_b: 2}
    assert totals == await _db_paid_sums(db_session, list_id)


# FR-4.7.5 / FR-4.7.6 ----------------------------------------------------------


async def test_row_content(async_client, db_session, fixed_now):
    """FR-4.7.5: başlık satırı ve satırda ürün adı, birim, toplam miktar."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    await _order(db_session, data, list_id=list_id, item_id=item_ids[0], quantity=3, status="paid")
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(_url(list_id))

    assert collection_header(response.text) == HEADER
    # _create_item katalog adını "<ad> <list_id>" yapar.
    assert collection_rows(response.text) == [(item_ids[0], [f"Domates {list_id}", "kg", "3"])]


async def test_item_without_paid_order_not_listed(async_client, db_session, fixed_now):
    """FR-4.7.6: siparişsiz ve yalnız ödenmemiş siparişli kalem listeye girmez."""
    data = await _setup_group(db_session)
    list_id, (paid_item, _no_order_item, unpaid_item) = await _setup_list(
        db_session, data, items=(TOMATO, POTATO, OLIVE)
    )
    await _order(db_session, data, list_id=list_id, item_id=paid_item, quantity=1, status="paid")
    await _order(
        db_session,
        data,
        list_id=list_id,
        item_id=unpaid_item,
        quantity=1,
        status="pending_payment",
    )
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(_url(list_id))

    assert [item_id for item_id, _ in collection_rows(response.text)] == [paid_item]


# FR-4.7.8 ---------------------------------------------------------------------


async def test_no_edit_fields(async_client, db_session, fixed_now):
    """FR-4.7.8: sayfa içeriğinde form ya da düzenleme alanı yok."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    await _order(db_session, data, list_id=list_id, item_id=item_ids[0], quantity=3, status="paid")
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(_url(list_id))

    assert response.status_code == 200
    fields = re.findall(r"<(form|input|select|textarea|button)\b", _main(response.text))
    assert fields == []


@pytest.mark.parametrize("with_csrf", [False, True], ids=["no-csrf", "valid-csrf"])
async def test_post_405(async_client, db_session, fixed_now, with_csrf):
    """FR-4.7.8: sayfaya POST 405 döner (geçerli CSRF ile de); miktarlar değişmez."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    await _order(db_session, data, list_id=list_id, item_id=item_ids[0], quantity=3, status="paid")
    await _login(async_client, email=data["emails"]["producer"])
    form = {"csrf_token": await _csrf(async_client)} if with_csrf else {}
    form[f"quantity_{item_ids[0]}"] = "99"

    response = await async_client.post(_url(list_id), data=form, follow_redirects=False)

    assert response.status_code == 405
    assert await _db_paid_sums(db_session, list_id) == {item_ids[0]: 3}


# FR-4.7.9 / A5 ----------------------------------------------------------------


async def test_recomputed_each_request(async_client, db_session, fixed_now):
    """FR-4.7.9, UC6 A5: yeni sipariş ödenince yenilemede toplam değişir."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    item_id = item_ids[0]
    await _order(db_session, data, list_id=list_id, item_id=item_id, quantity=3, status="paid")
    pending_id = await _order(
        db_session,
        data,
        list_id=list_id,
        item_id=item_id,
        quantity=2,
        status="pending_payment",
    )
    await _login(async_client, email=data["emails"]["producer"])

    first = await async_client.get(_url(list_id))
    payment = await orders_service.pay_order(db_session, order_id=pending_id, now=FIXED_NOW)
    second = await async_client.get(_url(list_id))

    assert collection_totals(first.text) == {item_id: 3}
    assert payment.is_success is True
    assert collection_totals(second.text) == {item_id: 5}


# FR-4.7.10 --------------------------------------------------------------------


@pytest.mark.parametrize("with_unpaid", [False, True], ids=["no-orders", "only-unpaid"])
async def test_empty_message(async_client, db_session, fixed_now, with_unpaid):
    """FR-4.7.10, UC6 A4: ödenmiş sipariş yoksa tablo yok, ileti var."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    if with_unpaid:
        for status in ("pending_payment", "cancelled"):
            await _order(
                db_session, data, list_id=list_id, item_id=item_ids[0], quantity=1, status=status
            )
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(_url(list_id))

    assert response.status_code == 200
    assert has_id(response.text, "collection-table") is False
    assert element_text(response.text, "collection-empty") == EMPTY_MESSAGE


# FR-4.7.11 --------------------------------------------------------------------


async def test_sorted_by_name(async_client, db_session, fixed_now):
    """FR-4.7.11: satırlar Türkçe ürün adına göre sıralı (Ç, C ile D arasında)."""
    data = await _setup_group(db_session)
    list_id, (potato, strawberry, olive) = await _setup_list(
        db_session, data, items=(POTATO, STRAWBERRY, OLIVE)
    )
    for item_id in (potato, strawberry, olive):
        await _order(db_session, data, list_id=list_id, item_id=item_id, quantity=1, status="paid")
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(_url(list_id))

    assert [cells[0] for _, cells in collection_rows(response.text)] == [
        f"Çilek {list_id}",
        f"Patates {list_id}",
        f"Zeytin {list_id}",
    ]
    assert [item_id for item_id, _ in collection_rows(response.text)] == [
        strawberry,
        potato,
        olive,
    ]


# FR-4.6.31 --------------------------------------------------------------------


async def test_read_time_cancel(async_client, db_session, fixed_now, monkeypatch):
    """FR-4.6.31: süresi geçmiş listenin ödeme bekleyen siparişi bu GET'te iptal edilir,
    ayrılan miktar kalana geri yazılır; iptal edilen sipariş toplama girmez."""
    data = await _setup_group(db_session)
    # Kalan 7: 3'lük bekleyen siparişin stoktan düşmüş hali (insert_order stoğa dokunmaz).
    list_id, item_ids = await _setup_list(
        db_session, data, items=(("Domates", "kg", Decimal("25.00"), 7),)
    )
    item_id = item_ids[0]
    order_id = await _order(
        db_session, data, list_id=list_id, item_id=item_id, quantity=3, status="pending_payment"
    )
    await _login(async_client, email=data["emails"]["producer"])
    monkeypatch.setattr(harvest_service, "utc_now", lambda: OPEN_DEADLINE + timedelta(hours=1))

    response = await async_client.get(_url(list_id))

    assert response.status_code == 200
    assert await order_state(db_session, order_id) == ("cancelled", "unpaid")
    assert await _remaining(db_session, item_id) == 10
    assert element_text(response.text, "collection-empty") == EMPTY_MESSAGE


# Detay sayfası bağlantısı -----------------------------------------------------


@pytest.mark.parametrize(
    ("user_key", "expected_link"),
    [
        ("producer", True),
        ("other_producer", False),
        ("manager", False),
        ("consumer", False),
    ],
)
async def test_detail_collection_link(async_client, db_session, fixed_now, user_key, expected_link):
    """FR-4.7.1: "Toplama listesi" bağlantısı yalnız listenin sahibine gösterilir."""
    data = await _setup_group(db_session)
    list_id, _ = await _setup_list(db_session, data)
    if user_key == "other_producer":
        email = await _add_producer(db_session, data["group_id"])
    else:
        email = data["emails"][user_key]
    await _login(async_client, email=email)

    response = await async_client.get(f"/harvest-lists/{list_id}")

    assert response.status_code == 200
    links = re.findall(r'<a id="collection-link" href="([^"]+)"', response.text)
    assert links == ([_url(list_id)] if expected_link else [])
