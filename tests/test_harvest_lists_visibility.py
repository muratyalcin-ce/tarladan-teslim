"""UC4 Hasat Listesi Aç: liste görünürlüğü, liste sayfası ve grubun hasat listeleri sayfası.

FR-4.5.23 – FR-4.5.29, UC4 10. adım ve A11.
"""

import html
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog_products import CatalogProduct
from app.models.harvest_list_items import HarvestListItem
from app.models.harvest_lists import HarvestList
from app.models.order_items import OrderItem
from app.models.orders import Order
from app.permissions import (
    ROLE_CONSUMER,
    ROLE_MANAGER,
    ROLE_PRODUCER,
    STATUS_ACTIVE,
    STATUS_PENDING,
)
from app.services import harvest_lists as harvest_service
from app.services.harvest_lists import (
    NO_HARVEST_LISTS_MESSAGE,
    STATUS_DRAFT,
    STATUS_PUBLISHED,
)
from tests.factories import create_group, create_membership, create_user

PASSWORD = "GucluParola123!"
FIXED_NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
# 11.12.2026 12:00 UTC = 11.12.2026 15:00 (UTC+03:00)
OPEN_DEADLINE = FIXED_NOW + timedelta(days=1)
OPEN_DEADLINE_LABEL = "11.12.2026 15:00"
# 10.12.2026 11:00 UTC = 10.12.2026 14:00 (UTC+03:00)
CLOSED_DEADLINE = FIXED_NOW - timedelta(hours=1)
CLOSED_DEADLINE_LABEL = "10.12.2026 14:00"

DISPLAY_NAMES = {
    "manager": "Yönetici Ayşe",
    "producer": "Üretici Mehmet",
    "other_producer": "Üretici Zeynep",
    "consumer": "Tüketici Ali",
    "other_consumer": "Tüketici Elif",
    "pending_producer": "Bekleyen Üretici",
    "outsider": "Grup Dışı",
}


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


def _extract_form_csrf(page_html: str, action: str) -> str:
    form_match = re.search(
        rf'<form[^>]*\saction="{re.escape(action)}"[^>]*>(.*?)</form>',
        page_html,
        re.DOTALL,
    )
    assert form_match is not None, f"Form with action={action!r} not found"
    token_match = re.search(
        r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"',
        form_match.group(1),
    )
    assert token_match is not None, f"CSRF token not found in form action={action!r}"
    return token_match.group(1)


async def _login(client: AsyncClient, *, email: str) -> None:
    login_page = await client.get("/login")
    assert login_page.status_code == 200
    response = await client.post(
        "/login",
        data={
            "email": email,
            "password": PASSWORD,
            "csrf_token": _extract_form_csrf(login_page.text, "/login"),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


def _list_form_actions(page_html: str) -> set[str]:
    """Sayfadaki hasat listesi formlarının action değerleri (üst menüdeki çıkış formu hariç)."""
    return set(re.findall(r'<form[^>]*\saction="(/harvest-lists/[^"]*)"', page_html))


def _dd(page_html: str, element_id: str) -> str:
    match = re.search(rf'<dd id="{re.escape(element_id)}">(.*?)</dd>', page_html, re.DOTALL)
    assert match is not None, f"{element_id} not found"
    return html.unescape(match.group(1).strip())


def _span(row_html: str, css_class: str) -> str:
    match = re.search(rf'<span class="{re.escape(css_class)}">(.*?)</span>', row_html, re.DOTALL)
    assert match is not None, f"span {css_class!r} not found"
    return html.unescape(match.group(1).strip())


def _item_rows(page_html: str) -> list[tuple[str, str, str, str]]:
    rows = re.findall(r'<li id="harvest-item-\d+">(.*?)</li>', page_html, re.DOTALL)
    return [
        (
            _span(row, "harvest-item__name"),
            _span(row, "harvest-item__unit"),
            _span(row, "harvest-item__price"),
            _span(row, "harvest-item__remaining"),
        )
        for row in rows
    ]


def _linked_list_ids(page_html: str) -> set[int]:
    return {int(value) for value in re.findall(r'<a href="/harvest-lists/(\d+)">', page_html)}


def _table_rows(page_html: str) -> dict[int, list[str]]:
    rows = re.findall(r'<tr id="harvest-list-(\d+)">(.*?)</tr>', page_html, re.DOTALL)
    return {
        int(list_id): [
            html.unescape(re.sub(r"<[^>]+>", "", cell).strip())
            for cell in re.findall(r"<td>(.*?)</td>", row, re.DOTALL)
        ]
        for list_id, row in rows
    }


# Yardımcılar ORM nesnesi değil kimlik döndürür: uygulama commit atınca test
# oturumundaki nesneler expire olabilir; sonradan özniteliğe dokunmak async
# oturumda örtük sorgu (MissingGreenlet) demektir.


async def _setup_group(db_session: AsyncSession) -> dict:
    """Grup; yönetici, iki üretici, iki tüketici, onay bekleyen üretici ve grup dışı kullanıcı."""
    manager = await create_user(
        db_session,
        email="manager@example.com",
        display_name=DISPLAY_NAMES["manager"],
        password=PASSWORD,
    )
    group = await create_group(db_session, creator=manager)
    group_id = group.id
    manager_membership = await create_membership(
        db_session, user=manager, group=group, role=ROLE_MANAGER, status=STATUS_ACTIVE
    )
    emails = {"manager": "manager@example.com"}
    membership_ids = {"manager": manager_membership.id}
    for key, role, status in (
        ("producer", ROLE_PRODUCER, STATUS_ACTIVE),
        ("other_producer", ROLE_PRODUCER, STATUS_ACTIVE),
        ("consumer", ROLE_CONSUMER, STATUS_ACTIVE),
        ("other_consumer", ROLE_CONSUMER, STATUS_ACTIVE),
        ("pending_producer", ROLE_PRODUCER, STATUS_PENDING),
    ):
        email = f"{key}@example.com"
        user = await create_user(
            db_session, email=email, display_name=DISPLAY_NAMES[key], password=PASSWORD
        )
        membership = await create_membership(
            db_session, user=user, group=group, role=role, status=status
        )
        emails[key] = email
        membership_ids[key] = membership.id
    await create_user(
        db_session,
        email="outsider@example.com",
        display_name=DISPLAY_NAMES["outsider"],
        password=PASSWORD,
    )
    emails["outsider"] = "outsider@example.com"
    return {"group_id": group_id, "emails": emails, "membership_ids": membership_ids}


async def _create_list(
    db_session: AsyncSession,
    data: dict,
    *,
    owner_key: str = "producer",
    status: str = STATUS_PUBLISHED,
    order_deadline: datetime = OPEN_DEADLINE,
) -> int:
    harvest_list = HarvestList(
        group_id=data["group_id"],
        producer_membership_id=data["membership_ids"][owner_key],
        order_deadline=order_deadline,
        status=status,
    )
    db_session.add(harvest_list)
    await db_session.commit()
    await db_session.refresh(harvest_list)
    return harvest_list.id


async def _create_product(db_session: AsyncSession, *, name: str, unit: str = "kg") -> int:
    product = CatalogProduct(name=name, unit=unit, is_active=True)
    db_session.add(product)
    await db_session.commit()
    await db_session.refresh(product)
    return product.id


async def _create_item(
    db_session: AsyncSession,
    *,
    list_id: int,
    product_id: int,
    unit: str = "kg",
    price: Decimal = Decimal("25.00"),
    quantity: int = 10,
) -> int:
    item = HarvestListItem(
        harvest_list_id=list_id,
        product_id=product_id,
        unit=unit,
        price=price,
        quantity_available=quantity,
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)
    return item.id


async def _create_order(
    db_session: AsyncSession,
    *,
    list_id: int,
    consumer_membership_id: int,
    item_id: int,
    status: str = "pending_payment",
) -> int:
    """UC5 kodu yok: sipariş ve kalemi doğrudan veritabanına yazılır."""
    order = Order(
        harvest_list_id=list_id,
        consumer_membership_id=consumer_membership_id,
        status=status,
        payment_status="unpaid",
        total_amount=Decimal("25.00"),
    )
    db_session.add(order)
    await db_session.commit()
    await db_session.refresh(order)
    order_id = order.id
    db_session.add(
        OrderItem(
            order_id=order_id,
            harvest_list_item_id=item_id,
            product_name="Domates",
            unit="kg",
            quantity=1,
            unit_price=Decimal("25.00"),
            line_total=Decimal("25.00"),
        )
    )
    await db_session.commit()
    return order_id


async def _list_with_item(db_session: AsyncSession, data: dict, **kwargs) -> tuple[int, int]:
    list_id = await _create_list(db_session, data, **kwargs)
    product_id = await _create_product(db_session, name=f"Domates {list_id}")
    item_id = await _create_item(db_session, list_id=list_id, product_id=product_id)
    return list_id, item_id


# FR-4.5.23 ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("user_key", "expected_status"),
    [
        ("manager", 200),
        ("producer", 200),
        ("other_producer", 200),
        ("consumer", 200),
        ("pending_producer", 403),
        ("outsider", 403),
    ],
)
async def test_open_published_list_visibility(
    async_client, db_session, fixed_now, user_key, expected_status
):
    """FR-4.5.23: son sipariş zamanından önce yayındaki liste yalnız aktif üyelere görünür."""
    data = await _setup_group(db_session)
    list_id, _ = await _list_with_item(db_session, data)
    await _login(async_client, email=data["emails"][user_key])

    response = await async_client.get(f"/harvest-lists/{list_id}")

    assert response.status_code == expected_status


# FR-4.5.24 ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("user_key", "expected_status"),
    [
        ("producer", 200),
        ("consumer", 200),
        ("other_consumer", 403),
        ("other_producer", 403),
        ("manager", 403),
        ("pending_producer", 403),
        ("outsider", 403),
    ],
)
async def test_closed_published_list_visibility(
    async_client, db_session, fixed_now, user_key, expected_status
):
    """FR-4.5.24: kapanmış liste yalnız sahibine ve bu listeden sipariş verene görünür."""
    data = await _setup_group(db_session)
    list_id, item_id = await _list_with_item(db_session, data, order_deadline=CLOSED_DEADLINE)
    await _create_order(
        db_session,
        list_id=list_id,
        consumer_membership_id=data["membership_ids"]["consumer"],
        item_id=item_id,
    )
    await _login(async_client, email=data["emails"][user_key])

    response = await async_client.get(f"/harvest-lists/{list_id}")

    assert response.status_code == expected_status


async def test_cancelled_order_still_grants_closed_visibility(async_client, db_session, fixed_now):
    """FR-4.5.24: iptal edilmiş de olsa siparişi olan tüketici kapanmış listeyi görür."""
    data = await _setup_group(db_session)
    list_id, item_id = await _list_with_item(db_session, data, order_deadline=CLOSED_DEADLINE)
    await _create_order(
        db_session,
        list_id=list_id,
        consumer_membership_id=data["membership_ids"]["consumer"],
        item_id=item_id,
        status="cancelled",
    )
    await _login(async_client, email=data["emails"]["consumer"])

    response = await async_client.get(f"/harvest-lists/{list_id}")

    assert response.status_code == 200
    assert _dd(response.text, "harvest-list-status") == "Kapandı"


async def test_order_on_another_list_does_not_grant_visibility(async_client, db_session, fixed_now):
    """FR-4.5.24: başka listedeki sipariş kapanmış listeyi göstermez."""
    data = await _setup_group(db_session)
    closed_id, _ = await _list_with_item(db_session, data, order_deadline=CLOSED_DEADLINE)
    other_id, other_item_id = await _list_with_item(
        db_session, data, order_deadline=CLOSED_DEADLINE
    )
    await _create_order(
        db_session,
        list_id=other_id,
        consumer_membership_id=data["membership_ids"]["consumer"],
        item_id=other_item_id,
    )
    await _login(async_client, email=data["emails"]["consumer"])

    response = await async_client.get(f"/harvest-lists/{closed_id}")

    assert response.status_code == 403


# FR-4.5.25 ------------------------------------------------------------------


async def test_closed_status_computed_on_read(async_client, db_session, monkeypatch):
    """FR-4.5.25: "Kapandı" okunurken hesaplanır; veritabanındaki durum değişmez."""
    data = await _setup_group(db_session)
    list_id, _ = await _list_with_item(db_session, data, order_deadline=OPEN_DEADLINE)
    await _login(async_client, email=data["emails"]["producer"])

    monkeypatch.setattr(harvest_service, "utc_now", lambda: OPEN_DEADLINE - timedelta(seconds=1))
    before = await async_client.get(f"/harvest-lists/{list_id}")
    monkeypatch.setattr(harvest_service, "utc_now", lambda: OPEN_DEADLINE)
    after = await async_client.get(f"/harvest-lists/{list_id}")

    assert (before.status_code, after.status_code) == (200, 200)
    assert _dd(before.text, "harvest-list-status") == "Yayında"
    assert _dd(after.text, "harvest-list-status") == "Kapandı"
    db_session.expire_all()
    stored_status = await db_session.scalar(
        select(HarvestList.status).where(HarvestList.id == list_id)
    )
    assert stored_status == STATUS_PUBLISHED


async def test_visibility_switches_at_deadline(async_client, db_session, monkeypatch):
    """FR-4.5.23/24/25: sipariş vermemiş tüketici listeyi son sipariş zamanından hemen önce
    görür, o andan sonra göremez."""
    data = await _setup_group(db_session)
    list_id, _ = await _list_with_item(db_session, data, order_deadline=OPEN_DEADLINE)
    await _login(async_client, email=data["emails"]["consumer"])

    monkeypatch.setattr(harvest_service, "utc_now", lambda: OPEN_DEADLINE - timedelta(seconds=1))
    before = await async_client.get(f"/harvest-lists/{list_id}")
    monkeypatch.setattr(harvest_service, "utc_now", lambda: OPEN_DEADLINE)
    after = await async_client.get(f"/harvest-lists/{list_id}")

    assert (before.status_code, after.status_code) == (200, 403)


# FR-4.5.26 ------------------------------------------------------------------


async def test_detail_page_shows_list_fields(async_client, db_session, fixed_now):
    """FR-4.5.26: üretici, durum, son sipariş zamanı ve kalemlerin adı, birimi, fiyatı, kalanı."""
    data = await _setup_group(db_session)
    list_id = await _create_list(db_session, data)
    tomato_id = await _create_product(db_session, name="Domates")
    egg_id = await _create_product(db_session, name="Yumurta", unit="adet")
    await _create_item(
        db_session, list_id=list_id, product_id=tomato_id, price=Decimal("1250.00"), quantity=40
    )
    await _create_item(
        db_session,
        list_id=list_id,
        product_id=egg_id,
        unit="adet",
        price=Decimal("7.50"),
        quantity=0,
    )
    await _login(async_client, email=data["emails"]["consumer"])

    response = await async_client.get(f"/harvest-lists/{list_id}")

    assert response.status_code == 200
    assert _dd(response.text, "harvest-list-producer") == DISPLAY_NAMES["producer"]
    assert _dd(response.text, "harvest-list-status") == "Yayında"
    assert _dd(response.text, "harvest-list-deadline") == OPEN_DEADLINE_LABEL
    assert _item_rows(response.text) == [
        ("Domates", "kg", "1.250,00 TL", "40"),
        ("Yumurta", "adet", "7,50 TL", "0"),
    ]


@pytest.mark.parametrize("user_key", ["other_producer", "consumer"])
async def test_non_owner_sees_read_only_page(async_client, db_session, fixed_now, user_key):
    """Sahip olmayan üye yayındaki listeyi salt okunur görür (form yok)."""
    data = await _setup_group(db_session)
    list_id, _ = await _list_with_item(db_session, data)
    await _login(async_client, email=data["emails"][user_key])

    response = await async_client.get(f"/harvest-lists/{list_id}")

    assert response.status_code == 200
    assert _list_form_actions(response.text) == set()


@pytest.mark.parametrize(
    ("order_deadline", "expected_label"),
    [(OPEN_DEADLINE, "Yayında"), (CLOSED_DEADLINE, "Kapandı")],
    ids=["open", "closed"],
)
async def test_owner_published_page_has_no_edit_forms(
    async_client, db_session, fixed_now, order_deadline, expected_label
):
    """FR-4.5.22: yayındaki listede sahibe de düzenleme formu gösterilmez."""
    data = await _setup_group(db_session)
    list_id, _ = await _list_with_item(db_session, data, order_deadline=order_deadline)
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(f"/harvest-lists/{list_id}")

    assert response.status_code == 200
    assert _dd(response.text, "harvest-list-status") == expected_label
    assert _list_form_actions(response.text) == set()


# FR-4.5.27 ------------------------------------------------------------------


async def _lists_for_page(db_session: AsyncSession, data: dict) -> dict[str, int]:
    """Taslak, açık ve kapanmış listeler; anahtar → liste kimliği."""
    draft_own, _ = await _list_with_item(db_session, data, status=STATUS_DRAFT)
    draft_other, _ = await _list_with_item(
        db_session, data, owner_key="other_producer", status=STATUS_DRAFT
    )
    open_list, _ = await _list_with_item(db_session, data)
    closed_ordered, ordered_item_id = await _list_with_item(
        db_session, data, order_deadline=CLOSED_DEADLINE
    )
    closed_unordered, _ = await _list_with_item(
        db_session, data, owner_key="other_producer", order_deadline=CLOSED_DEADLINE
    )
    await _create_order(
        db_session,
        list_id=closed_ordered,
        consumer_membership_id=data["membership_ids"]["consumer"],
        item_id=ordered_item_id,
    )
    return {
        "draft_own": draft_own,
        "draft_other": draft_other,
        "open": open_list,
        "closed_ordered": closed_ordered,
        "closed_unordered": closed_unordered,
    }


@pytest.mark.parametrize(
    ("user_key", "expected_keys"),
    [
        ("producer", {"draft_own", "open", "closed_ordered"}),
        ("other_producer", {"draft_other", "open", "closed_unordered"}),
        ("manager", {"open"}),
        ("consumer", {"open", "closed_ordered"}),
        ("other_consumer", {"open"}),
    ],
)
async def test_group_lists_page_shows_only_visible_lists(
    async_client, db_session, fixed_now, user_key, expected_keys
):
    """FR-4.5.27: sayfa yalnız kullanıcının görmeye yetkili olduğu listeleri gösterir."""
    data = await _setup_group(db_session)
    lists = await _lists_for_page(db_session, data)
    await _login(async_client, email=data["emails"][user_key])

    response = await async_client.get(f"/groups/{data['group_id']}/harvest-lists")

    assert response.status_code == 200
    assert _linked_list_ids(response.text) == {lists[key] for key in expected_keys}


async def test_group_lists_page_shows_producer_status_deadline(async_client, db_session, fixed_now):
    """FR-4.5.27: her satırda üretici, durum ve son sipariş zamanı."""
    data = await _setup_group(db_session)
    lists = await _lists_for_page(db_session, data)
    await _login(async_client, email=data["emails"]["producer"])

    response = await async_client.get(f"/groups/{data['group_id']}/harvest-lists")

    producer = DISPLAY_NAMES["producer"]
    assert response.status_code == 200
    assert _table_rows(response.text) == {
        lists["draft_own"]: [producer, "Taslak", OPEN_DEADLINE_LABEL, "Listeyi aç"],
        lists["open"]: [producer, "Yayında", OPEN_DEADLINE_LABEL, "Listeyi aç"],
        lists["closed_ordered"]: [producer, "Kapandı", CLOSED_DEADLINE_LABEL, "Listeyi aç"],
    }


@pytest.mark.parametrize(
    ("user_key", "unknown_group", "expected_status"),
    [
        ("consumer", True, 404),
        ("pending_producer", False, 403),
        ("outsider", False, 403),
    ],
)
async def test_group_lists_page_access(
    async_client, db_session, fixed_now, user_key, unknown_group, expected_status
):
    """FR-4.5.2 ve üyelik denetimi: bilinmeyen grup 404; onay bekleyen ve grup dışı 403."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["emails"][user_key])
    group_id = 999_999 if unknown_group else data["group_id"]

    response = await async_client.get(f"/groups/{group_id}/harvest-lists")

    assert response.status_code == expected_status


# FR-4.5.28 ------------------------------------------------------------------


@pytest.mark.parametrize("user_key", ["manager", "producer", "consumer"])
async def test_group_detail_links_to_harvest_lists(async_client, db_session, user_key):
    """FR-4.5.28: grup ayrıntı sayfası hasat listeleri sayfasına bağlantı verir."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["emails"][user_key])
    group_id = data["group_id"]

    response = await async_client.get(f"/groups/{group_id}")

    assert response.status_code == 200
    assert re.findall(rf'href="(/groups/{group_id}/harvest-lists)"', response.text) == [
        f"/groups/{group_id}/harvest-lists"
    ]


# FR-4.5.29 / UC4 A11 --------------------------------------------------------


@pytest.mark.parametrize("with_hidden_draft", [False, True], ids=["no-lists", "only-draft"])
async def test_group_lists_page_empty_message(
    async_client, db_session, fixed_now, with_hidden_draft
):
    """FR-4.5.29: gösterilecek liste yoksa "Bu grupta açık hasat listesi yok." iletisi."""
    data = await _setup_group(db_session)
    if with_hidden_draft:
        # Tüketicinin göremediği taslak liste: sayfada yine boş ileti çıkar.
        await _list_with_item(db_session, data, status=STATUS_DRAFT)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await async_client.get(f"/groups/{data['group_id']}/harvest-lists")

    assert response.status_code == 200
    assert _table_rows(response.text) == {}
    assert re.findall(r"<p>(Bu grupta[^<]*)</p>", response.text) == [NO_HARVEST_LISTS_MESSAGE]
