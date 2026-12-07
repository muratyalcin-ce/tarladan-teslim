"""UC4 Hasat Listesi Aç, 2. dilim: taslak listeye kalem ekleme ve silme.

FR-4.5.10 – FR-4.5.18, UC4 A5 ve A6.
"""

import html
import re
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog_products import CatalogProduct
from app.models.harvest_list_items import HarvestListItem
from app.models.harvest_lists import HarvestList
from app.models.memberships import Membership
from app.permissions import ROLE_CONSUMER, ROLE_MANAGER, ROLE_PRODUCER, STATUS_ACTIVE
from app.services.harvest_lists import (
    DUPLICATE_ITEM_MESSAGE,
    PRICE_INVALID_MESSAGE,
    PRICE_RANGE_MESSAGE,
    PRICE_REQUIRED_MESSAGE,
    PRODUCT_INVALID_MESSAGE,
    PRODUCT_REQUIRED_MESSAGE,
    QUANTITY_RANGE_MESSAGE,
    QUANTITY_REQUIRED_MESSAGE,
    STATUS_DRAFT,
)
from tests.factories import create_group, create_membership, create_user

PASSWORD = "GucluParola123!"
HTMX_HEADERS = {"HX-Request": "true"}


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


async def _setup_group(db_session: AsyncSession) -> dict:
    """Bir grup, yönetici, iki aktif üretici ve bir tüketici oluşturur."""
    manager = await create_user(db_session, email="yonetici@example.com", password=PASSWORD)
    group = await create_group(db_session, creator=manager)
    await create_membership(
        db_session, user=manager, group=group, role=ROLE_MANAGER, status=STATUS_ACTIVE
    )

    users = {"manager": manager}
    memberships: dict[str, Membership] = {}
    for key, role in (
        ("producer", ROLE_PRODUCER),
        ("other_producer", ROLE_PRODUCER),
        ("consumer", ROLE_CONSUMER),
    ):
        user = await create_user(db_session, email=f"{key}@example.com", password=PASSWORD)
        users[key] = user
        memberships[key] = await create_membership(
            db_session, user=user, group=group, role=role, status=STATUS_ACTIVE
        )
    return {"group": group, "users": users, "memberships": memberships}


# Yardımcılar ORM nesnesi değil kimlik döndürür: uygulama commit atınca ve _items
# expire_all çağırınca test oturumundaki nesneler expire olur; sonradan özniteliğe
# dokunmak async oturumda örtük sorgu (MissingGreenlet) demektir.


async def _create_list(db_session: AsyncSession, *, membership: Membership) -> int:
    harvest_list = HarvestList(
        group_id=membership.group_id,
        producer_membership_id=membership.id,
        order_deadline=datetime(2026, 12, 20, 15, 0, tzinfo=UTC),
        status=STATUS_DRAFT,
    )
    db_session.add(harvest_list)
    await db_session.commit()
    await db_session.refresh(harvest_list)
    return harvest_list.id


async def _create_product(
    db_session: AsyncSession,
    *,
    name: str = "Domates",
    unit: str = "kg",
    is_active: bool = True,
) -> int:
    product = CatalogProduct(name=name, unit=unit, is_active=is_active)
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


async def _items(db_session: AsyncSession, list_id: int) -> list[HarvestListItem]:
    db_session.expire_all()
    result = await db_session.scalars(
        select(HarvestListItem)
        .where(HarvestListItem.harvest_list_id == list_id)
        .order_by(HarvestListItem.id)
    )
    return list(result)


async def _count_items(db_session: AsyncSession) -> int:
    return await db_session.scalar(select(func.count()).select_from(HarvestListItem))


async def _owner_csrf(client: AsyncClient, list_id: int) -> str:
    page = await client.get(f"/harvest-lists/{list_id}")
    assert page.status_code == 200
    return _extract_form_csrf(page.text, f"/harvest-lists/{list_id}/items")


async def _post_item(
    client: AsyncClient,
    *,
    list_id: int,
    data: dict[str, str],
    htmx: bool = False,
):
    csrf_token = await _owner_csrf(client, list_id)
    return await client.post(
        f"/harvest-lists/{list_id}/items",
        data={**data, "csrf_token": csrf_token},
        headers=HTMX_HEADERS if htmx else None,
        follow_redirects=False,
    )


async def _post_delete(client: AsyncClient, *, list_id: int, item_id: int, htmx: bool = False):
    csrf_token = await _owner_csrf(client, list_id)
    return await client.post(
        f"/harvest-lists/{list_id}/items/{item_id}/delete",
        data={"csrf_token": csrf_token},
        headers=HTMX_HEADERS if htmx else None,
        follow_redirects=False,
    )


def _field_error(page_html: str, field_name: str) -> str | None:
    match = re.search(
        rf'<p id="{re.escape(field_name)}-error"[^>]*>(.*?)</p>',
        page_html,
        re.DOTALL,
    )
    return html.unescape(match.group(1).strip()) if match else None


def _section_error(page_html: str) -> str | None:
    match = re.search(r'<p id="harvest-items-error"[^>]*>(.*?)</p>', page_html, re.DOTALL)
    return html.unescape(match.group(1).strip()) if match else None


def _input_value(page_html: str, field_name: str) -> str | None:
    tag = re.search(rf'<input[^>]*\sname="{re.escape(field_name)}"[^>]*>', page_html, re.DOTALL)
    assert tag is not None, f"input {field_name!r} not found"
    value = re.search(r'\svalue="([^"]*)"', tag.group(0))
    return html.unescape(value.group(1)) if value else None


def _select_block(page_html: str) -> str:
    match = re.search(r'<select[^>]*\sname="product_id"[^>]*>(.*?)</select>', page_html, re.DOTALL)
    assert match is not None, "product_id select not found"
    return match.group(1)


def _option_values(page_html: str) -> set[str]:
    return set(re.findall(r'<option value="([^"]*)"', _select_block(page_html)))


def _selected_values(page_html: str) -> set[str]:
    return set(re.findall(r'<option value="([^"]*)"\s+selected', _select_block(page_html)))


def _item_row_ids(page_html: str) -> set[int]:
    return {int(value) for value in re.findall(r'<li id="harvest-item-(\d+)"', page_html)}


def _item_row(page_html: str, item_id: int) -> str:
    match = re.search(rf'<li id="harvest-item-{item_id}">(.*?)</li>', page_html, re.DOTALL)
    assert match is not None, f"item row {item_id} not found"
    return match.group(1)


def _span(row_html: str, css_class: str) -> str:
    match = re.search(rf'<span class="{re.escape(css_class)}">(.*?)</span>', row_html, re.DOTALL)
    assert match is not None, f"span {css_class!r} not found"
    return html.unescape(match.group(1).strip())


async def _owner_setup(async_client, db_session) -> tuple[dict, int, int]:
    """Sahip üreticiyle giriş yapar; (data, list_id, product_id) döndürür."""
    data = await _setup_group(db_session)
    list_id = await _create_list(db_session, membership=data["memberships"]["producer"])
    product_id = await _create_product(db_session)
    await _login(async_client, email=data["users"]["producer"].email)
    return data, list_id, product_id


# FR-4.5.10 ------------------------------------------------------------------


async def test_detail_page_has_item_form_fields(async_client, db_session):
    """FR-4.5.10: ürün, fiyat ve miktar alanları; seçenekler yalnız aktif ürünler."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)
    await _create_product(db_session, name="Eski Ürün", unit="adet", is_active=False)

    response = await async_client.get(f"/harvest-lists/{list_id}")

    assert response.status_code == 200
    assert re.search(r'<select[^>]*\sname="product_id"', response.text)
    assert re.search(r'<input[^>]*\sname="price"', response.text)
    assert re.search(r'<input[^>]*\sname="quantity"', response.text)
    assert _option_values(response.text) == {"", str(product_id)}


# FR-4.5.11 ------------------------------------------------------------------


async def test_active_product_is_added(async_client, db_session):
    """FR-4.5.11: aktif katalog ürünü eklenir."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)

    response = await _post_item(
        async_client,
        list_id=list_id,
        data={"product_id": str(product_id), "price": "25", "quantity": "10"},
    )

    assert response.status_code == 303
    assert [item.product_id for item in await _items(db_session, list_id)] == [product_id]


@pytest.mark.parametrize(
    ("product_case", "expected_message"),
    [
        ("inactive", PRODUCT_INVALID_MESSAGE),
        ("unknown", PRODUCT_INVALID_MESSAGE),
        ("not_a_number", PRODUCT_INVALID_MESSAGE),
        ("empty", PRODUCT_REQUIRED_MESSAGE),
    ],
)
async def test_invalid_product_returns_422(
    async_client, db_session, product_case, expected_message
):
    """FR-4.5.11: aktif olmayan, bilinmeyen ya da seçilmemiş ürün 422."""
    _, list_id, _ = await _owner_setup(async_client, db_session)
    inactive_id = await _create_product(db_session, name="Eski Ürün", is_active=False)
    product_id = {
        "inactive": str(inactive_id),
        "unknown": "999999",
        "not_a_number": "abc",
        "empty": "",
    }[product_case]

    response = await _post_item(
        async_client,
        list_id=list_id,
        data={"product_id": product_id, "price": "25", "quantity": "10"},
    )

    assert response.status_code == 422
    assert _field_error(response.text, "product_id") == expected_message
    assert await _count_items(db_session) == 0


# FR-4.5.12 ------------------------------------------------------------------


async def test_name_and_unit_come_from_catalog(async_client, db_session):
    """FR-4.5.12: istekteki ürün adı ve birim yok sayılır, katalog değerleri kullanılır."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)

    response = await _post_item(
        async_client,
        list_id=list_id,
        data={
            "product_id": str(product_id),
            "price": "25",
            "quantity": "10",
            "product_name": "Sahte Ürün",
            "unit": "ton",
        },
    )

    assert response.status_code == 303
    [item] = await _items(db_session, list_id)
    item_id, stored_product_id, stored_unit = item.id, item.product_id, item.unit
    assert stored_product_id == product_id
    assert stored_unit == "kg"

    page = await async_client.get(f"/harvest-lists/{list_id}")
    row = _item_row(page.text, item_id)
    assert _span(row, "harvest-item__name") == "Domates"
    assert _span(row, "harvest-item__unit") == "kg"


# FR-4.5.13 ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("price", "expected_message"),
    [
        ("0", PRICE_RANGE_MESSAGE),
        ("-1", PRICE_RANGE_MESSAGE),
        ("100000000.00", PRICE_RANGE_MESSAGE),
        ("12.345", PRICE_RANGE_MESSAGE),
        ("12.340", PRICE_RANGE_MESSAGE),
        ("", PRICE_REQUIRED_MESSAGE),
        ("12,5", PRICE_INVALID_MESSAGE),
        ("abc", PRICE_INVALID_MESSAGE),
    ],
)
async def test_invalid_price_returns_422(async_client, db_session, price, expected_message):
    """FR-4.5.13: kurala uymayan fiyat 422 ve alanın altında ileti."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)

    response = await _post_item(
        async_client,
        list_id=list_id,
        data={"product_id": str(product_id), "price": price, "quantity": "10"},
    )

    assert response.status_code == 422
    assert _field_error(response.text, "price") == expected_message
    assert await _count_items(db_session) == 0


@pytest.mark.parametrize(
    ("price", "expected"),
    [
        ("0.01", Decimal("0.01")),
        ("99999999.99", Decimal("99999999.99")),
    ],
)
async def test_valid_price_is_stored(async_client, db_session, price, expected):
    """FR-4.5.13: sınır değerlerdeki geçerli fiyat kaydedilir."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)

    response = await _post_item(
        async_client,
        list_id=list_id,
        data={"product_id": str(product_id), "price": price, "quantity": "10"},
    )

    assert response.status_code == 303
    [item] = await _items(db_session, list_id)
    assert item.price == expected


# FR-4.5.14 ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("quantity", "expected_message"),
    [
        ("0", QUANTITY_RANGE_MESSAGE),
        ("100001", QUANTITY_RANGE_MESSAGE),
        ("2.5", QUANTITY_RANGE_MESSAGE),
        ("", QUANTITY_REQUIRED_MESSAGE),
    ],
)
async def test_invalid_quantity_returns_422(async_client, db_session, quantity, expected_message):
    """FR-4.5.14: kurala uymayan miktar 422 ve alanın altında ileti."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)

    response = await _post_item(
        async_client,
        list_id=list_id,
        data={"product_id": str(product_id), "price": "25", "quantity": quantity},
    )

    assert response.status_code == 422
    assert _field_error(response.text, "quantity") == expected_message
    assert await _count_items(db_session) == 0


@pytest.mark.parametrize("quantity", [1, 100000])
async def test_valid_quantity_is_stored(async_client, db_session, quantity):
    """FR-4.5.14 / FR-4.5.15: sınır miktarlar kabul edilir; kalan miktar girilene eşittir."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)

    response = await _post_item(
        async_client,
        list_id=list_id,
        data={"product_id": str(product_id), "price": "25", "quantity": str(quantity)},
    )

    assert response.status_code == 303
    [item] = await _items(db_session, list_id)
    assert item.quantity_available == quantity


# FR-4.5.15 ------------------------------------------------------------------


async def test_remaining_quantity_starts_equal_to_entered(async_client, db_session):
    """FR-4.5.15: kalan miktar girilen miktarla başlar ve satırda gösterilir."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)

    response = await _post_item(
        async_client,
        list_id=list_id,
        data={"product_id": str(product_id), "price": "1250", "quantity": "37"},
    )

    assert response.status_code == 303
    [item] = await _items(db_session, list_id)
    item_id, remaining = item.id, item.quantity_available
    assert remaining == 37

    page = await async_client.get(f"/harvest-lists/{list_id}")
    row = _item_row(page.text, item_id)
    assert _span(row, "harvest-item__remaining") == "37"
    assert _span(row, "harvest-item__price") == "1.250,00 TL"


# FR-4.5.16 / A6 -------------------------------------------------------------


@pytest.mark.parametrize("htmx", [False, True])
async def test_duplicate_product_returns_409(async_client, db_session, htmx):
    """FR-4.5.16 / UC4 A6: aynı ürün ikinci kez eklenemez, 409 ve Türkçe ileti."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)
    await _create_item(db_session, list_id=list_id, product_id=product_id)

    response = await _post_item(
        async_client,
        list_id=list_id,
        data={"product_id": str(product_id), "price": "30", "quantity": "5"},
        htmx=htmx,
    )

    assert response.status_code == 409
    assert _section_error(response.text) == DUPLICATE_ITEM_MESSAGE
    assert response.text.count(DUPLICATE_ITEM_MESSAGE) == 1
    assert await _count_items(db_session) == 1


# FR-4.5.17 ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("user_key", "expected_status"),
    [
        ("producer", 303),
        ("other_producer", 403),
        ("manager", 403),
        ("consumer", 403),
    ],
)
async def test_add_item_only_by_owner(async_client, db_session, user_key, expected_status):
    """FR-4.5.17: kalem ekleme yalnız liste sahibi üreticiden kabul edilir."""
    data = await _setup_group(db_session)
    list_id = await _create_list(db_session, membership=data["memberships"]["producer"])
    product_id = await _create_product(db_session)
    await _login(async_client, email=data["users"][user_key].email)
    # Geçerli belirteç: 403'ün CSRF'den değil yetkiden geldiği görülsün.
    groups_page = await async_client.get("/groups/new")
    csrf_token = _extract_form_csrf(groups_page.text, "/groups/new")

    response = await async_client.post(
        f"/harvest-lists/{list_id}/items",
        data={
            "product_id": str(product_id),
            "price": "25",
            "quantity": "10",
            "csrf_token": csrf_token,
        },
        follow_redirects=False,
    )

    assert response.status_code == expected_status
    assert await _count_items(db_session) == (1 if expected_status == 303 else 0)


@pytest.mark.parametrize(
    ("user_key", "expected_status"),
    [
        ("producer", 303),
        ("other_producer", 403),
        ("manager", 403),
        ("consumer", 403),
    ],
)
async def test_delete_item_only_by_owner(async_client, db_session, user_key, expected_status):
    """FR-4.5.17: kalem silme yalnız liste sahibi üreticiden kabul edilir."""
    data = await _setup_group(db_session)
    list_id = await _create_list(db_session, membership=data["memberships"]["producer"])
    product_id = await _create_product(db_session)
    item_id = await _create_item(db_session, list_id=list_id, product_id=product_id)
    await _login(async_client, email=data["users"][user_key].email)
    groups_page = await async_client.get("/groups/new")
    csrf_token = _extract_form_csrf(groups_page.text, "/groups/new")

    response = await async_client.post(
        f"/harvest-lists/{list_id}/items/{item_id}/delete",
        data={"csrf_token": csrf_token},
        follow_redirects=False,
    )

    assert response.status_code == expected_status
    assert await _count_items(db_session) == (0 if expected_status == 303 else 1)


async def test_add_item_without_csrf_returns_403(async_client, db_session):
    """Kalem ekleme CSRF doğrulamalıdır."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)

    response = await async_client.post(
        f"/harvest-lists/{list_id}/items",
        data={"product_id": str(product_id), "price": "25", "quantity": "10"},
        follow_redirects=False,
    )

    assert response.status_code == 403
    assert await _count_items(db_session) == 0


async def test_unknown_list_returns_404(async_client, db_session):
    """FR-4.5.2: bilinmeyen listeye kalem ekleme 404."""
    _, _, product_id = await _owner_setup(async_client, db_session)
    groups_page = await async_client.get("/groups/new")
    csrf_token = _extract_form_csrf(groups_page.text, "/groups/new")

    response = await async_client.post(
        "/harvest-lists/999999/items",
        data={
            "product_id": str(product_id),
            "price": "25",
            "quantity": "10",
            "csrf_token": csrf_token,
        },
        follow_redirects=False,
    )

    assert response.status_code == 404


# FR-4.5.18 ------------------------------------------------------------------


async def test_htmx_add_returns_items_fragment(async_client, db_session):
    """FR-4.5.18: HTMX ekleme yanıtı yalnız kalem bölümüdür."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)

    response = await _post_item(
        async_client,
        list_id=list_id,
        data={"product_id": str(product_id), "price": "25", "quantity": "10"},
        htmx=True,
    )

    assert response.status_code == 200
    assert '<section id="harvest-items">' in response.text
    assert "<html" not in response.text
    [item] = await _items(db_session, list_id)
    item_id = item.id
    assert _item_row_ids(response.text) == {item_id}
    # Başarıdan sonra form boş döner.
    assert _input_value(response.text, "price") == ""
    assert _input_value(response.text, "quantity") == ""


async def test_non_htmx_add_redirects_to_list(async_client, db_session):
    """FR-4.5.18: HTMX dışı ekleme liste sayfasına yönlendirir."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)

    response = await _post_item(
        async_client,
        list_id=list_id,
        data={"product_id": str(product_id), "price": "25", "quantity": "10"},
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/harvest-lists/{list_id}"


async def test_htmx_delete_returns_items_fragment(async_client, db_session):
    """FR-4.5.18: HTMX silme yanıtı yalnız güncel kalem bölümüdür."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)
    second_product_id = await _create_product(db_session, name="Biber", unit="kg")
    removed_id = await _create_item(db_session, list_id=list_id, product_id=product_id)
    kept_id = await _create_item(db_session, list_id=list_id, product_id=second_product_id)

    response = await _post_delete(async_client, list_id=list_id, item_id=removed_id, htmx=True)

    assert response.status_code == 200
    assert '<section id="harvest-items">' in response.text
    assert "<html" not in response.text
    assert _item_row_ids(response.text) == {kept_id}
    assert [item.id for item in await _items(db_session, list_id)] == [kept_id]


async def test_non_htmx_delete_redirects_to_list(async_client, db_session):
    """FR-4.5.18: HTMX dışı silme liste sayfasına yönlendirir."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)
    item_id = await _create_item(db_session, list_id=list_id, product_id=product_id)

    response = await _post_delete(async_client, list_id=list_id, item_id=item_id)

    assert response.status_code == 303
    assert response.headers["location"] == f"/harvest-lists/{list_id}"
    assert await _count_items(db_session) == 0


# UC4 A5 ---------------------------------------------------------------------


@pytest.mark.parametrize("htmx", [False, True])
async def test_validation_error_under_field_and_values_preserved(async_client, db_session, htmx):
    """UC4 A5: 422'de ileti bir kez ve alanın altında; diğer değerler korunur."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)

    response = await _post_item(
        async_client,
        list_id=list_id,
        data={"product_id": str(product_id), "price": "0", "quantity": "42"},
        htmx=htmx,
    )

    assert response.status_code == 422
    assert response.text.count(PRICE_RANGE_MESSAGE) == 1
    assert _field_error(response.text, "price") == PRICE_RANGE_MESSAGE
    assert _field_error(response.text, "quantity") is None
    assert _field_error(response.text, "product_id") is None
    assert _input_value(response.text, "quantity") == "42"
    assert _input_value(response.text, "price") == "0"
    assert _selected_values(response.text) == {str(product_id)}
    if htmx:
        assert "<html" not in response.text


async def test_all_field_errors_shown_together(async_client, db_session):
    """UC4 A5: birden çok hatalı alan aynı yanıtta, her biri kendi alanının altında."""
    _, list_id, _ = await _owner_setup(async_client, db_session)

    response = await _post_item(
        async_client,
        list_id=list_id,
        data={"product_id": "", "price": "", "quantity": ""},
    )

    assert response.status_code == 422
    assert _field_error(response.text, "product_id") == PRODUCT_REQUIRED_MESSAGE
    assert _field_error(response.text, "price") == PRICE_REQUIRED_MESSAGE
    assert _field_error(response.text, "quantity") == QUANTITY_REQUIRED_MESSAGE


# Silme: 404 ----------------------------------------------------------------


async def test_delete_item_of_another_list_returns_404(async_client, db_session):
    """Başka listenin kalemi bu liste üzerinden silinemez: 404."""
    data, list_id, product_id = await _owner_setup(async_client, db_session)
    other_list_id = await _create_list(db_session, membership=data["memberships"]["producer"])
    foreign_item_id = await _create_item(db_session, list_id=other_list_id, product_id=product_id)

    response = await _post_delete(async_client, list_id=list_id, item_id=foreign_item_id)

    assert response.status_code == 404
    assert await _count_items(db_session) == 1


async def test_delete_unknown_item_returns_404(async_client, db_session):
    """Uydurma kalem kimliği 404."""
    _, list_id, product_id = await _owner_setup(async_client, db_session)
    await _create_item(db_session, list_id=list_id, product_id=product_id)

    response = await _post_delete(async_client, list_id=list_id, item_id=999999)

    assert response.status_code == 404
    assert await _count_items(db_session) == 1
