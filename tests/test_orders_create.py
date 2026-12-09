"""UC5 Ön Sipariş Ver: sipariş sayfası ve sipariş oluşturma.

FR-4.6.1 – FR-4.6.18 (ödeme, Siparişlerim ve iptal hariç), 4.10 CSRF ve yetki.
Eşzamanlılık (FR-4.6.13) test_orders_concurrency.py dosyasındadır.
"""

import html
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import CSRF_ERROR_MESSAGE, FORBIDDEN_MESSAGE, UNEXPECTED_ERROR_MESSAGE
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
from app.services.harvest_lists import STATUS_DRAFT, STATUS_PUBLISHED
from tests.factories import create_group, create_membership, create_user

PASSWORD = "GucluParola123!"
FIXED_NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
OPEN_DEADLINE = FIXED_NOW + timedelta(days=1)
CLOSED_DEADLINE = FIXED_NOW - timedelta(hours=1)

CLOSED_MESSAGE = "Son sipariş zamanı geçtiği için bu listeye sipariş verilemez."
QUANTITY_INVALID_MESSAGE = "Miktar 0 ya da pozitif bir tam sayı olmalıdır."
NO_QUANTITY_MESSAGE = "Sipariş vermek için en az bir ürünün miktarını girin."
ACK_REQUIRED_MESSAGE = "Sipariş vermek için cayma hakkı olmadığını onaylayın."
WITHDRAWAL_INFO = "Ürünler çabuk bozulabilen gıda olduğu için cayma hakkı yoktur."
ACK_LABEL = "Cayma hakkı olmadığını okudum, onaylıyorum."

TOMATO = ("Domates", "kg", Decimal("25.00"), 10)
EGG = ("Yumurta", "adet", Decimal("7.50"), 3)


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


# Yardımcılar ORM nesnesi değil kimlik döndürür: uygulama commit atınca test
# oturumundaki nesneler expire olabilir; sonradan özniteliğe dokunmak async
# oturumda örtük sorgu (MissingGreenlet) demektir.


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


async def _csrf(client: AsyncClient) -> str:
    """Oturumun CSRF belirteci; her oturumlu kullanıcının açabildiği bir formdan okunur."""
    page = await client.get("/groups/new")
    assert page.status_code == 200
    return _extract_form_csrf(page.text, "/groups/new")


async def _setup_group(db_session: AsyncSession) -> dict:
    """Grup; yönetici, üretici, iki tüketici, onay bekleyen tüketici ve grup dışı kullanıcı."""
    manager = await create_user(db_session, email="manager@example.com", password=PASSWORD)
    group = await create_group(db_session, creator=manager)
    group_id = group.id
    manager_membership = await create_membership(
        db_session, user=manager, group=group, role=ROLE_MANAGER, status=STATUS_ACTIVE
    )
    emails = {"manager": "manager@example.com"}
    membership_ids = {"manager": manager_membership.id}
    for key, role, status in (
        ("producer", ROLE_PRODUCER, STATUS_ACTIVE),
        ("consumer", ROLE_CONSUMER, STATUS_ACTIVE),
        ("other_consumer", ROLE_CONSUMER, STATUS_ACTIVE),
        ("pending_consumer", ROLE_CONSUMER, STATUS_PENDING),
    ):
        email = f"{key}@example.com"
        user = await create_user(db_session, email=email, password=PASSWORD)
        membership = await create_membership(
            db_session, user=user, group=group, role=role, status=status
        )
        emails[key] = email
        membership_ids[key] = membership.id
    await create_user(db_session, email="outsider@example.com", password=PASSWORD)
    emails["outsider"] = "outsider@example.com"
    return {"group_id": group_id, "emails": emails, "membership_ids": membership_ids}


async def _create_list(
    db_session: AsyncSession,
    data: dict,
    *,
    status: str = STATUS_PUBLISHED,
    order_deadline: datetime = OPEN_DEADLINE,
) -> int:
    harvest_list = HarvestList(
        group_id=data["group_id"],
        producer_membership_id=data["membership_ids"]["producer"],
        order_deadline=order_deadline,
        status=status,
    )
    db_session.add(harvest_list)
    await db_session.commit()
    await db_session.refresh(harvest_list)
    return harvest_list.id


async def _create_item(
    db_session: AsyncSession,
    *,
    list_id: int,
    name: str,
    unit: str,
    price: Decimal,
    quantity: int,
) -> int:
    product = CatalogProduct(name=f"{name} {list_id}", unit=unit, is_active=True)
    db_session.add(product)
    await db_session.commit()
    await db_session.refresh(product)
    item = HarvestListItem(
        harvest_list_id=list_id,
        product_id=product.id,
        unit=unit,
        price=price,
        quantity_available=quantity,
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)
    return item.id


async def _setup_list(
    db_session: AsyncSession,
    data: dict,
    *,
    items: tuple[tuple[str, str, Decimal, int], ...] = (TOMATO,),
    status: str = STATUS_PUBLISHED,
    order_deadline: datetime = OPEN_DEADLINE,
) -> tuple[int, list[int]]:
    list_id = await _create_list(db_session, data, status=status, order_deadline=order_deadline)
    item_ids = [
        await _create_item(
            db_session, list_id=list_id, name=name, unit=unit, price=price, quantity=quantity
        )
        for name, unit, price, quantity in items
    ]
    return list_id, item_ids


async def _insert_order(
    db_session: AsyncSession, *, list_id: int, consumer_membership_id: int, item_id: int
) -> int:
    """Doğrudan veritabanına sipariş (kapanmış listede sipariş vermiş tüketici için)."""
    order = Order(
        harvest_list_id=list_id,
        consumer_membership_id=consumer_membership_id,
        status="pending_payment",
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


async def _post_order(
    client: AsyncClient,
    list_id: int,
    *,
    csrf: str | None,
    quantities: dict[int, str],
    ack: bool = True,
    extra: dict[str, str] | None = None,
):
    data: dict[str, str] = {f"quantity_{item_id}": value for item_id, value in quantities.items()}
    if csrf is not None:
        data["csrf_token"] = csrf
    if ack:
        data["withdrawal_ack"] = "1"
    data.update(extra or {})
    return await client.post(f"/harvest-lists/{list_id}/order", data=data, follow_redirects=False)


async def _order_count(db_session: AsyncSession) -> int:
    return await db_session.scalar(select(func.count()).select_from(Order))


async def _order_item_count(db_session: AsyncSession) -> int:
    return await db_session.scalar(select(func.count()).select_from(OrderItem))


async def _remaining(db_session: AsyncSession, item_id: int) -> int:
    return await db_session.scalar(
        select(HarvestListItem.quantity_available).where(HarvestListItem.id == item_id)
    )


def _order_id_from_location(response) -> int:
    match = re.fullmatch(r"/orders/(\d+)/payment", response.headers["location"])
    assert match is not None, response.headers["location"]
    return int(match.group(1))


def _element_text(page_html: str, element_id: str) -> str | None:
    """id'si verilen öğenin düz metni; öğe yoksa None."""
    match = re.search(
        rf'<(\w+)[^>]*\sid="{re.escape(element_id)}"[^>]*>(.*?)</\1>', page_html, re.DOTALL
    )
    if match is None:
        return None
    return html.unescape(re.sub(r"<[^>]+>", "", match.group(2))).strip()


def _input_value(page_html: str, name: str) -> str | None:
    tag = re.search(rf'<input[^>]*\sname="{re.escape(name)}"[^>]*>', page_html)
    if tag is None:
        return None
    value = re.search(r'\svalue="([^"]*)"', tag.group(0))
    return html.unescape(value.group(1)) if value else None


def _has_order_form(page_html: str, list_id: int) -> bool:
    return f'action="/harvest-lists/{list_id}/order"' in page_html


def _span(fragment: str, css_class: str) -> str:
    match = re.search(rf'<span class="{re.escape(css_class)}">(.*?)</span>', fragment, re.DOTALL)
    assert match is not None, f"span {css_class!r} not found"
    return html.unescape(match.group(1).strip())


def _fieldset(page_html: str, item_id: int) -> str:
    match = re.search(
        rf'<fieldset id="order-item-{item_id}"[^>]*>(.*?)</fieldset>', page_html, re.DOTALL
    )
    assert match is not None, f"fieldset for item {item_id} not found"
    return match.group(1)


# FR-4.6.1 -------------------------------------------------------------------


async def test_consumer_gets_order_page(async_client, db_session, fixed_now):
    """FR-4.6.1: grubun aktif Tüketicisi sipariş sayfasını açar."""
    data = await _setup_group(db_session)
    list_id, _ = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await async_client.get(f"/harvest-lists/{list_id}/order")

    assert response.status_code == 200
    assert _has_order_form(response.text, list_id)


@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("user_key", ["producer", "manager", "pending_consumer", "outsider"])
async def test_order_forbidden_for_non_consumers(
    async_client, db_session, fixed_now, user_key, method
):
    """FR-4.6.1: üretici, yönetici, onay bekleyen ve grup dışı kullanıcı 403 alır; kayıt yok."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"][user_key])

    if method == "get":
        response = await async_client.get(f"/harvest-lists/{list_id}/order")
    else:
        csrf = await _csrf(async_client)
        response = await _post_order(
            async_client, list_id, csrf=csrf, quantities={item_ids[0]: "1"}
        )

    assert response.status_code == 403
    assert _element_text(response.text, "order-total") is None
    assert FORBIDDEN_MESSAGE in response.text
    assert await _order_count(db_session) == 0


@pytest.mark.parametrize("method", ["get", "post"])
async def test_draft_list_order_forbidden(async_client, db_session, fixed_now, method):
    """FR-4.6.1: taslak listede tüketici de 403 alır."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data, status=STATUS_DRAFT)
    await _login(async_client, email=data["emails"]["consumer"])

    if method == "get":
        response = await async_client.get(f"/harvest-lists/{list_id}/order")
    else:
        csrf = await _csrf(async_client)
        response = await _post_order(
            async_client, list_id, csrf=csrf, quantities={item_ids[0]: "1"}
        )

    assert response.status_code == 403
    assert _element_text(response.text, "order-total") is None
    assert await _order_count(db_session) == 0


async def test_order_requires_login(async_client, db_session, fixed_now):
    """4.10: oturumsuz istek /login'e yönlendirilir; POST'ta next eklenmez (K-040)."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)

    get_response = await async_client.get(f"/harvest-lists/{list_id}/order", follow_redirects=False)
    post_response = await _post_order(
        async_client, list_id, csrf="x", quantities={item_ids[0]: "1"}
    )

    assert get_response.status_code == 303
    assert get_response.headers["location"] == f"/login?next=/harvest-lists/{list_id}/order"
    assert post_response.status_code == 303
    assert post_response.headers["location"] == "/login"
    assert await _order_count(db_session) == 0


# FR-4.6.2 -------------------------------------------------------------------


@pytest.mark.parametrize("method", ["get", "post"])
async def test_unknown_list_404(async_client, db_session, fixed_now, method):
    """FR-4.6.2: bilinmeyen liste 404."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["emails"]["consumer"])

    if method == "get":
        response = await async_client.get("/harvest-lists/999999/order")
    else:
        csrf = await _csrf(async_client)
        response = await _post_order(async_client, 999_999, csrf=csrf, quantities={1: "1"})

    assert response.status_code == 404


# FR-4.6.3 / FR-4.10.17 ------------------------------------------------------


@pytest.mark.parametrize(
    ("offset", "expected_get", "expected_post"),
    [
        (timedelta(minutes=-1), 200, 303),
        (timedelta(0), 409, 409),
        (timedelta(minutes=1), 409, 409),
    ],
    ids=["one-minute-before", "at-deadline", "one-minute-after"],
)
async def test_deadline_boundary(
    async_client, db_session, monkeypatch, offset, expected_get, expected_post
):
    """FR-4.6.3, FR-4.10.17: sınır anı da geçmiş sayılır; GET ve POST 409, sipariş yok."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)
    monkeypatch.setattr(harvest_service, "utc_now", lambda: OPEN_DEADLINE + offset)

    get_response = await async_client.get(f"/harvest-lists/{list_id}/order")
    post_response = await _post_order(
        async_client, list_id, csrf=csrf, quantities={item_ids[0]: "1"}
    )

    assert get_response.status_code == expected_get
    assert post_response.status_code == expected_post
    if expected_post == 409:
        for response in (get_response, post_response):
            assert _element_text(response.text, "order-error") == CLOSED_MESSAGE
            assert not _has_order_form(response.text, list_id)
            assert _element_text(response.text, f"order-item-{item_ids[0]}") is None
        assert await _order_count(db_session) == 0
        assert await _remaining(db_session, item_ids[0]) == 10
    else:
        assert await _order_count(db_session) == 1


# FR-4.6.4 -------------------------------------------------------------------


def _order_links(page_html: str) -> list[str]:
    return re.findall(r'<a id="order-link" href="([^"]+)"', page_html)


@pytest.mark.parametrize(
    ("user_key", "closed", "expected_link"),
    [
        ("consumer", False, True),
        ("consumer", True, False),
        ("producer", False, False),
        ("manager", False, False),
    ],
    ids=["consumer-open", "consumer-closed-with-order", "producer", "manager"],
)
async def test_detail_order_link(
    async_client, db_session, fixed_now, user_key, closed, expected_link
):
    """FR-4.6.4: "Sipariş ver" bağlantısı yalnız Tüketiciye ve açık listede."""
    data = await _setup_group(db_session)
    list_id, item_ids = await _setup_list(
        db_session, data, order_deadline=CLOSED_DEADLINE if closed else OPEN_DEADLINE
    )
    if closed:
        await _insert_order(
            db_session,
            list_id=list_id,
            consumer_membership_id=data["membership_ids"]["consumer"],
            item_id=item_ids[0],
        )
    await _login(async_client, email=data["emails"][user_key])

    response = await async_client.get(f"/harvest-lists/{list_id}")

    assert response.status_code == 200
    expected = [f"/harvest-lists/{list_id}/order"] if expected_link else []
    assert _order_links(response.text) == expected


# FR-4.6.5 / FR-4.6.6 / FR-4.6.7 ---------------------------------------------


async def test_order_form_fields(async_client, db_session, fixed_now):
    """FR-4.6.5, 4.6.6, 4.6.7: kalem alanları, cayma bilgisi, onay kutusu, ilk toplam."""
    data = await _setup_group(db_session)
    list_id, (tomato_id, egg_id) = await _setup_list(
        db_session, data, items=(TOMATO, (EGG[0], EGG[1], Decimal("1250.00"), EGG[3]))
    )
    await _login(async_client, email=data["emails"]["consumer"])

    response = await async_client.get(f"/harvest-lists/{list_id}/order")

    assert response.status_code == 200
    expected = {
        tomato_id: (f"Domates {list_id}", "25,00 TL", "kg", "10"),
        egg_id: (f"Yumurta {list_id}", "1.250,00 TL", "adet", "3"),
    }
    for item_id, (name, price, unit, remaining) in expected.items():
        fieldset = _fieldset(response.text, item_id)
        legend = re.search(r"<legend[^>]*>(.*?)</legend>", fieldset, re.DOTALL)
        assert legend is not None
        assert html.unescape(legend.group(1).strip()) == name
        assert _span(fieldset, "order-item__price") == price
        assert _span(fieldset, "order-item__unit") == unit
        assert _span(fieldset, "order-item__remaining") == remaining
        assert re.search(rf'<label for="quantity_{item_id}">', fieldset)
        assert _input_value(fieldset, f"quantity_{item_id}") == ""
    assert _element_text(response.text, "withdrawal-info") == WITHDRAWAL_INFO
    assert re.search(r'<input[^>]*\sname="withdrawal_ack"[^>]*type="checkbox"', response.text)
    label = re.search(r'<label for="withdrawal_ack">(.*?)</label>', response.text, re.DOTALL)
    assert label is not None and label.group(1).strip() == ACK_LABEL
    assert _element_text(response.text, "order-total") == "0,00 TL"
    assert re.search(r'<button type="submit">Siparişi ver</button>', response.text)


# FR-4.6.8 -------------------------------------------------------------------


async def test_missing_ack_422_preserves_values(async_client, db_session, fixed_now):
    """FR-4.6.8: onay yoksa 422, Türkçe ileti, girilen miktar ve toplam korunur, kayıt yok."""
    data = await _setup_group(db_session)
    list_id, (tomato_id,) = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    response = await _post_order(
        async_client, list_id, csrf=csrf, quantities={tomato_id: "3"}, ack=False
    )

    assert response.status_code == 422
    assert _element_text(response.text, "withdrawal_ack-error") == ACK_REQUIRED_MESSAGE
    assert _input_value(response.text, f"quantity_{tomato_id}") == "3"
    assert _element_text(response.text, "order-total") == "75,00 TL"
    assert await _order_count(db_session) == 0
    assert await _remaining(db_session, tomato_id) == 10


async def test_ack_kept_on_quantity_error(async_client, db_session, fixed_now):
    """FR-4.6.8: 422'de işaretli onay kutusu işaretli kalır."""
    data = await _setup_group(db_session)
    list_id, (tomato_id,) = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    response = await _post_order(async_client, list_id, csrf=csrf, quantities={tomato_id: "abc"})

    assert response.status_code == 422
    checkbox = re.search(r'<input[^>]*\sname="withdrawal_ack"[^>]*>', response.text)
    assert checkbox is not None and re.search(r"\schecked\b", checkbox.group(0))
    assert _element_text(response.text, "withdrawal_ack-error") is None


# FR-4.6.9 / FR-4.6.10 -------------------------------------------------------


@pytest.mark.parametrize("raw", ["-1", "2,5", "2.5", "abc"])
async def test_invalid_quantity_422(async_client, db_session, fixed_now, raw):
    """FR-4.6.9: negatif, ondalıklı ya da sayı olmayan miktar 422; alan altında ileti."""
    data = await _setup_group(db_session)
    list_id, (tomato_id, egg_id) = await _setup_list(db_session, data, items=(TOMATO, EGG))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    response = await _post_order(
        async_client, list_id, csrf=csrf, quantities={tomato_id: raw, egg_id: "1"}
    )

    assert response.status_code == 422
    assert _element_text(response.text, f"quantity_{tomato_id}-error") == QUANTITY_INVALID_MESSAGE
    assert _element_text(response.text, f"quantity_{egg_id}-error") is None
    assert _input_value(response.text, f"quantity_{tomato_id}") == raw
    assert _input_value(response.text, f"quantity_{egg_id}") == "1"
    assert _element_text(response.text, "order-total") == "7,50 TL"
    assert await _order_count(db_session) == 0


async def test_blank_quantity_counts_as_zero(async_client, db_session, fixed_now):
    """FR-4.6.9: boş miktar 0 sayılır; yalnız miktarı ≥ 1 olan kalem siparişe girer."""
    data = await _setup_group(db_session)
    list_id, (tomato_id, egg_id) = await _setup_list(db_session, data, items=(TOMATO, EGG))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    response = await _post_order(
        async_client, list_id, csrf=csrf, quantities={tomato_id: "", egg_id: "2"}
    )

    assert response.status_code == 303
    item_ids = (await db_session.scalars(select(OrderItem.harvest_list_item_id))).all()
    assert item_ids == [egg_id]
    assert await _remaining(db_session, tomato_id) == 10


@pytest.mark.parametrize("values", [("0", "0"), ("", ""), ("0", "")], ids=["zeros", "blank", "mix"])
async def test_all_zero_422(async_client, db_session, fixed_now, values):
    """FR-4.6.10: tüm miktarlar 0 ise 422 ve Türkçe ileti, kayıt yok."""
    data = await _setup_group(db_session)
    list_id, (tomato_id, egg_id) = await _setup_list(db_session, data, items=(TOMATO, EGG))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    response = await _post_order(
        async_client, list_id, csrf=csrf, quantities={tomato_id: values[0], egg_id: values[1]}
    )

    assert response.status_code == 422
    assert _element_text(response.text, "order-error") == NO_QUANTITY_MESSAGE
    assert await _order_count(db_session) == 0


async def test_single_item_success(async_client, db_session, fixed_now):
    """FR-4.6.9/4.6.10: bir kalemde 2 → sipariş oluşur, kalan 2 düşer."""
    data = await _setup_group(db_session)
    list_id, (tomato_id,) = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    response = await _post_order(async_client, list_id, csrf=csrf, quantities={tomato_id: "2"})

    assert response.status_code == 303
    assert await _order_count(db_session) == 1
    assert await _remaining(db_session, tomato_id) == 8


# FR-4.6.11 ------------------------------------------------------------------


async def test_quantity_equal_to_remaining(async_client, db_session, fixed_now):
    """FR-4.6.11: kalana eşit miktar kabul edilir; kalan 0 olur."""
    data = await _setup_group(db_session)
    list_id, (tomato_id,) = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    response = await _post_order(async_client, list_id, csrf=csrf, quantities={tomato_id: "10"})

    assert response.status_code == 303
    assert await _remaining(db_session, tomato_id) == 0


async def test_quantity_over_remaining_409(async_client, db_session, fixed_now):
    """FR-4.6.11: kalan + 1 → 409; kalemin altında güncel N ve birim; kayıt yok."""
    data = await _setup_group(db_session)
    list_id, (tomato_id,) = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    response = await _post_order(async_client, list_id, csrf=csrf, quantities={tomato_id: "11"})

    assert response.status_code == 409
    assert (
        _element_text(response.text, f"quantity_{tomato_id}-error")
        == "En çok 10 kg sipariş verebilirsiniz."
    )
    assert _input_value(response.text, f"quantity_{tomato_id}") == "11"
    assert await _order_count(db_session) == 0
    assert await _remaining(db_session, tomato_id) == 10


async def test_stock_message_uses_current_remaining(async_client, db_session, fixed_now):
    """FR-4.6.11: form açıldıktan sonra kalan azalmışsa iletide güncel kalan yazar."""
    data = await _setup_group(db_session)
    list_id, (tomato_id,) = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    page = await async_client.get(f"/harvest-lists/{list_id}/order")
    csrf = _extract_form_csrf(page.text, f"/harvest-lists/{list_id}/order")
    await db_session.execute(
        update(HarvestListItem).where(HarvestListItem.id == tomato_id).values(quantity_available=4)
    )
    await db_session.commit()

    response = await _post_order(async_client, list_id, csrf=csrf, quantities={tomato_id: "5"})

    assert response.status_code == 409
    assert (
        _element_text(response.text, f"quantity_{tomato_id}-error")
        == "En çok 4 kg sipariş verebilirsiniz."
    )
    assert _span(_fieldset(response.text, tomato_id), "order-item__remaining") == "4"
    assert await _order_count(db_session) == 0
    assert await _remaining(db_session, tomato_id) == 4


async def test_two_items_one_short_saves_nothing(async_client, db_session, fixed_now):
    """FR-4.6.11: iki kalemden biri yetmezse diğeri de kaydedilmez."""
    data = await _setup_group(db_session)
    list_id, (tomato_id, egg_id) = await _setup_list(db_session, data, items=(TOMATO, EGG))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    response = await _post_order(
        async_client, list_id, csrf=csrf, quantities={tomato_id: "2", egg_id: "4"}
    )

    assert response.status_code == 409
    assert (
        _element_text(response.text, f"quantity_{egg_id}-error")
        == "En çok 3 adet sipariş verebilirsiniz."
    )
    assert _element_text(response.text, f"quantity_{tomato_id}-error") is None
    assert await _order_count(db_session) == 0
    assert await _order_item_count(db_session) == 0
    assert await _remaining(db_session, tomato_id) == 10
    assert await _remaining(db_session, egg_id) == 3


# FR-4.6.12 ------------------------------------------------------------------


async def test_failure_rolls_back_everything(async_client, db_session, fixed_now, monkeypatch):
    """FR-4.6.12, FR-4.10.15: ikinci sipariş kalemi eklenirken hata → hiçbir şey kaydedilmez."""
    data = await _setup_group(db_session)
    list_id, (tomato_id, egg_id) = await _setup_list(db_session, data, items=(TOMATO, EGG))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    original_add = AsyncSession.add
    order_item_adds = 0

    def _fail_on_second_order_item(self, instance, _warn=True):
        nonlocal order_item_adds
        if isinstance(instance, OrderItem):
            order_item_adds += 1
            if order_item_adds == 2:
                # Bağlantı hatası değil: 503 değil, genel 500 dalına düşer.
                raise DataError("INSERT INTO order_items ...", {}, Exception("simulated failure"))
        return original_add(self, instance, _warn=_warn)

    monkeypatch.setattr(AsyncSession, "add", _fail_on_second_order_item)

    response = await _post_order(
        async_client, list_id, csrf=csrf, quantities={tomato_id: "2", egg_id: "1"}
    )
    monkeypatch.undo()

    assert order_item_adds == 2
    assert response.status_code == 500
    assert _element_text(response.text, "order-error") == UNEXPECTED_ERROR_MESSAGE
    assert "simulated failure" not in response.text
    assert await _order_count(db_session) == 0
    assert await _order_item_count(db_session) == 0
    assert await _remaining(db_session, tomato_id) == 10
    assert await _remaining(db_session, egg_id) == 3


async def test_integrity_error_409(async_client, db_session, fixed_now, monkeypatch):
    """Kalan miktar CHECK ihlali (IntegrityError) 409 olur; kayıt yok, kalan değişmez."""
    data = await _setup_group(db_session)
    list_id, (tomato_id,) = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    async def _raise_integrity_error(self):
        raise IntegrityError("UPDATE harvest_list_items ...", {}, Exception("check violation"))

    monkeypatch.setattr(AsyncSession, "commit", _raise_integrity_error)

    response = await _post_order(async_client, list_id, csrf=csrf, quantities={tomato_id: "2"})
    monkeypatch.undo()

    assert response.status_code == 409
    assert (
        _element_text(response.text, f"quantity_{tomato_id}-error")
        == "En çok 10 kg sipariş verebilirsiniz."
    )
    assert await _order_count(db_session) == 0
    assert await _remaining(db_session, tomato_id) == 10


# FR-4.6.14 ------------------------------------------------------------------


async def test_client_total_ignored(async_client, db_session, fixed_now):
    """FR-4.6.14: istekle gelen toplam ve fiyat yok sayılır; toplam Σ(miktar × birim fiyat)."""
    data = await _setup_group(db_session)
    list_id, (tomato_id, egg_id) = await _setup_list(db_session, data, items=(TOMATO, EGG))
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    response = await _post_order(
        async_client,
        list_id,
        csrf=csrf,
        quantities={tomato_id: "2", egg_id: "3"},
        extra={"total": "1", "total_amount": "1", "price": "0.01"},
    )

    assert response.status_code == 303
    order_id = _order_id_from_location(response)
    total = await db_session.scalar(select(Order.total_amount).where(Order.id == order_id))
    assert total == Decimal("72.50")
    line_totals = (
        await db_session.scalars(
            select(OrderItem.line_total)
            .where(OrderItem.order_id == order_id)
            .order_by(OrderItem.harvest_list_item_id)
        )
    ).all()
    assert line_totals == [Decimal("50.00"), Decimal("22.50")]


# FR-4.6.15 ------------------------------------------------------------------


async def test_order_item_copies_snapshot(async_client, db_session, fixed_now):
    """FR-4.6.15: ürün adı, birim ve birim fiyat sipariş anındaki değerleriyle kopyalanır."""
    data = await _setup_group(db_session)
    list_id, (tomato_id,) = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    response = await _post_order(async_client, list_id, csrf=csrf, quantities={tomato_id: "2"})
    assert response.status_code == 303
    order_id = _order_id_from_location(response)

    product_id = await db_session.scalar(
        select(HarvestListItem.product_id).where(HarvestListItem.id == tomato_id)
    )
    await db_session.execute(
        update(CatalogProduct).where(CatalogProduct.id == product_id).values(name="Yeni Ad")
    )
    await db_session.commit()

    row = (
        await db_session.execute(
            select(
                OrderItem.harvest_list_item_id,
                OrderItem.product_name,
                OrderItem.unit,
                OrderItem.quantity,
                OrderItem.unit_price,
                OrderItem.line_total,
            ).where(OrderItem.order_id == order_id)
        )
    ).one()
    assert tuple(row) == (
        tomato_id,
        f"Domates {list_id}",
        "kg",
        2,
        Decimal("25.00"),
        Decimal("50.00"),
    )


# FR-4.6.16 / FR-4.6.17 ------------------------------------------------------


async def test_order_pending_payment_and_redirect(async_client, db_session, fixed_now):
    """FR-4.6.16, 4.6.17: sipariş "ödeme bekliyor" durumunda oluşur; ödeme sayfasına 303."""
    data = await _setup_group(db_session)
    list_id, (tomato_id,) = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    response = await _post_order(async_client, list_id, csrf=csrf, quantities={tomato_id: "1"})

    assert response.status_code == 303
    order_id = _order_id_from_location(response)
    row = (
        await db_session.execute(
            select(
                Order.status,
                Order.payment_status,
                Order.harvest_list_id,
                Order.consumer_membership_id,
            ).where(Order.id == order_id)
        )
    ).one()
    assert tuple(row) == (
        "pending_payment",
        "unpaid",
        list_id,
        data["membership_ids"]["consumer"],
    )


# FR-4.6.18 ------------------------------------------------------------------


async def test_multiple_orders_same_list(async_client, db_session, fixed_now):
    """FR-4.6.18: aynı listeye art arda iki sipariş verilebilir."""
    data = await _setup_group(db_session)
    list_id, (tomato_id,) = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    first = await _post_order(async_client, list_id, csrf=csrf, quantities={tomato_id: "1"})
    second = await _post_order(async_client, list_id, csrf=csrf, quantities={tomato_id: "2"})

    assert (first.status_code, second.status_code) == (303, 303)
    assert _order_id_from_location(first) != _order_id_from_location(second)
    assert await _order_count(db_session) == 2
    assert await _remaining(db_session, tomato_id) == 7


# 4.10 CSRF ve yabancı kalem -------------------------------------------------


@pytest.mark.parametrize("csrf", [None, "bozuk-belirtec"], ids=["missing", "wrong"])
async def test_post_without_valid_csrf_403(async_client, db_session, fixed_now, csrf):
    """4.10: CSRF belirteci yok ya da bozuk → 403 ve kayıt yok."""
    data = await _setup_group(db_session)
    list_id, (tomato_id,) = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])

    response = await _post_order(async_client, list_id, csrf=csrf, quantities={tomato_id: "1"})

    assert response.status_code == 403
    assert _element_text(response.text, "order-error") == CSRF_ERROR_MESSAGE
    assert await _order_count(db_session) == 0
    assert await _remaining(db_session, tomato_id) == 10


async def test_foreign_item_id_ignored(async_client, db_session, fixed_now):
    """Başka listenin kalem kimliği yok sayılır; o kalemin kalanı değişmez."""
    data = await _setup_group(db_session)
    list_id, (tomato_id,) = await _setup_list(db_session, data)
    _, (foreign_id,) = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    response = await _post_order(
        async_client, list_id, csrf=csrf, quantities={tomato_id: "1", foreign_id: "5"}
    )

    assert response.status_code == 303
    item_ids = (await db_session.scalars(select(OrderItem.harvest_list_item_id))).all()
    assert item_ids == [tomato_id]
    assert await _remaining(db_session, foreign_id) == 10


async def test_only_foreign_item_id_is_all_zero(async_client, db_session, fixed_now):
    """Yalnız başka listenin kalemine miktar girilirse sipariş "hepsi 0" sayılır (422)."""
    data = await _setup_group(db_session)
    list_id, _ = await _setup_list(db_session, data)
    _, (foreign_id,) = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"]["consumer"])
    csrf = await _csrf(async_client)

    response = await _post_order(async_client, list_id, csrf=csrf, quantities={foreign_id: "5"})

    assert response.status_code == 422
    assert _element_text(response.text, "order-error") == NO_QUANTITY_MESSAGE
    assert await _order_count(db_session) == 0
