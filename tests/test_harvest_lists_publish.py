"""UC4 Hasat Listesi Aç, 3. dilim: listeyi yayınlama ve yayından sonra değişiklik engeli.

FR-4.5.19 – FR-4.5.22, UC4 A7 ve A9.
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
from app.permissions import ROLE_CONSUMER, ROLE_MANAGER, ROLE_PRODUCER, STATUS_ACTIVE
from app.services import harvest_lists as harvest_service
from app.services.harvest_lists import (
    ALREADY_PUBLISHED_MESSAGE,
    PUBLISH_DEADLINE_PASSED_MESSAGE,
    PUBLISH_NO_ITEMS_MESSAGE,
    PUBLISHED_DEADLINE_CONFLICT_MESSAGE,
    PUBLISHED_ITEM_ADD_CONFLICT_MESSAGE,
    PUBLISHED_ITEM_DELETE_CONFLICT_MESSAGE,
    STATUS_DRAFT,
    STATUS_PUBLISHED,
)
from tests.factories import create_group, create_membership, create_user

PASSWORD = "GucluParola123!"
HTMX_HEADERS = {"HX-Request": "true"}
FIXED_NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
OPEN_DEADLINE = FIXED_NOW + timedelta(days=1)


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


async def _session_csrf(client: AsyncClient) -> str:
    """Oturumun geçerli CSRF belirteci: 403'ün CSRF'den değil yetkiden geldiği görülsün."""
    page = await client.get("/groups/new")
    return _extract_form_csrf(page.text, "/groups/new")


def _error_messages(page_html: str) -> list[str]:
    return [
        html.unescape(text.strip())
        for text in re.findall(
            r'<p[^>]*class="flash flash--error"[^>]*>(.*?)</p>', page_html, re.DOTALL
        )
    ]


def _list_form_actions(page_html: str) -> set[str]:
    """Sayfadaki hasat listesi formlarının action değerleri (üst menüdeki çıkış formu hariç)."""
    return set(re.findall(r'<form[^>]*\saction="(/harvest-lists/[^"]*)"', page_html))


def _status_label(page_html: str) -> str:
    match = re.search(r'<dd id="harvest-list-status">(.*?)</dd>', page_html, re.DOTALL)
    assert match is not None, "status label not found"
    return html.unescape(match.group(1).strip())


# Yardımcılar ORM nesnesi değil kimlik döndürür: uygulama commit atınca test
# oturumundaki nesneler expire olabilir; sonradan özniteliğe dokunmak async
# oturumda örtük sorgu (MissingGreenlet) demektir.


async def _setup_group(db_session: AsyncSession) -> dict:
    """Grup, yönetici, iki aktif üretici ve bir tüketici; e-posta ve üyelik kimlikleri."""
    manager = await create_user(db_session, email="yonetici@example.com", password=PASSWORD)
    group = await create_group(db_session, creator=manager)
    await create_membership(
        db_session, user=manager, group=group, role=ROLE_MANAGER, status=STATUS_ACTIVE
    )
    emails = {"manager": "yonetici@example.com"}
    membership_ids: dict[str, int] = {}
    for key, role in (
        ("producer", ROLE_PRODUCER),
        ("other_producer", ROLE_PRODUCER),
        ("consumer", ROLE_CONSUMER),
    ):
        email = f"{key}@example.com"
        user = await create_user(db_session, email=email, password=PASSWORD)
        membership = await create_membership(
            db_session, user=user, group=group, role=role, status=STATUS_ACTIVE
        )
        emails[key] = email
        membership_ids[key] = membership.id
    return {"group_id": group.id, "emails": emails, "membership_ids": membership_ids}


async def _create_list(
    db_session: AsyncSession,
    *,
    group_id: int,
    producer_membership_id: int,
    status: str = STATUS_DRAFT,
    order_deadline: datetime = OPEN_DEADLINE,
) -> int:
    harvest_list = HarvestList(
        group_id=group_id,
        producer_membership_id=producer_membership_id,
        order_deadline=order_deadline,
        status=status,
    )
    db_session.add(harvest_list)
    await db_session.commit()
    await db_session.refresh(harvest_list)
    return harvest_list.id


async def _create_product(db_session: AsyncSession, *, name: str = "Domates") -> int:
    product = CatalogProduct(name=name, unit="kg", is_active=True)
    db_session.add(product)
    await db_session.commit()
    await db_session.refresh(product)
    return product.id


async def _create_item(db_session: AsyncSession, *, list_id: int, product_id: int) -> int:
    item = HarvestListItem(
        harvest_list_id=list_id,
        product_id=product_id,
        unit="kg",
        price=Decimal("25.00"),
        quantity_available=10,
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)
    return item.id


async def _list_state(db_session: AsyncSession, list_id: int) -> tuple[str, datetime]:
    db_session.expire_all()
    row = (
        await db_session.execute(
            select(HarvestList.status, HarvestList.order_deadline).where(HarvestList.id == list_id)
        )
    ).one()
    return row.status, row.order_deadline


async def _item_ids(db_session: AsyncSession, list_id: int) -> set[int]:
    result = await db_session.scalars(
        select(HarvestListItem.id).where(HarvestListItem.harvest_list_id == list_id)
    )
    return set(result)


async def _owner_list(
    async_client: AsyncClient,
    db_session: AsyncSession,
    *,
    status: str = STATUS_DRAFT,
    order_deadline: datetime = OPEN_DEADLINE,
    with_item: bool = True,
) -> tuple[int, int | None]:
    """Sahip üreticiyle giriş yapar; (list_id, item_id) döndürür."""
    data = await _setup_group(db_session)
    list_id = await _create_list(
        db_session,
        group_id=data["group_id"],
        producer_membership_id=data["membership_ids"]["producer"],
        status=status,
        order_deadline=order_deadline,
    )
    item_id = None
    if with_item:
        product_id = await _create_product(db_session)
        item_id = await _create_item(db_session, list_id=list_id, product_id=product_id)
    await _login(async_client, email=data["emails"]["producer"])
    return list_id, item_id


async def _post_publish(client: AsyncClient, *, list_id: int, csrf_token: str | None = None):
    if csrf_token is None:
        csrf_token = await _session_csrf(client)
    return await client.post(
        f"/harvest-lists/{list_id}/publish",
        data={"csrf_token": csrf_token},
        follow_redirects=False,
    )


# FR-4.5.19 / UC4 A7 ---------------------------------------------------------


async def test_draft_page_shows_publish_form_for_owner(async_client, db_session, fixed_now):
    """UC4 5. adım: taslak sayfasında sahibe düzenleme formları ve "Listeyi yayınla" düğmesi."""
    list_id, item_id = await _owner_list(async_client, db_session)

    page = await async_client.get(f"/harvest-lists/{list_id}")

    assert page.status_code == 200
    assert _list_form_actions(page.text) == {
        f"/harvest-lists/{list_id}/deadline",
        f"/harvest-lists/{list_id}/publish",
        f"/harvest-lists/{list_id}/items",
        f"/harvest-lists/{list_id}/items/{item_id}/delete",
    }
    assert _status_label(page.text) == "Taslak"


async def test_publish_without_items_returns_422(async_client, db_session, fixed_now):
    """FR-4.5.19: kalemsiz liste 422 ve Türkçe ileti alır, taslak kalır."""
    list_id, _ = await _owner_list(async_client, db_session, with_item=False)
    page = await async_client.get(f"/harvest-lists/{list_id}")
    csrf_token = _extract_form_csrf(page.text, f"/harvest-lists/{list_id}/publish")

    response = await _post_publish(async_client, list_id=list_id, csrf_token=csrf_token)

    assert response.status_code == 422
    assert _error_messages(response.text) == [PUBLISH_NO_ITEMS_MESSAGE]
    assert (await _list_state(db_session, list_id))[0] == STATUS_DRAFT


@pytest.mark.parametrize(
    "deadline_offset",
    [timedelta(hours=-1), timedelta(0)],
    ids=["past", "now"],
)
async def test_publish_with_past_deadline_returns_422(
    async_client, db_session, fixed_now, deadline_offset
):
    """FR-4.5.19: son sipariş zamanı geçmiş (ya da şimdi olan) liste 422 alır, taslak kalır."""
    list_id, _ = await _owner_list(
        async_client, db_session, order_deadline=FIXED_NOW + deadline_offset
    )

    response = await _post_publish(async_client, list_id=list_id)

    assert response.status_code == 422
    assert _error_messages(response.text) == [PUBLISH_DEADLINE_PASSED_MESSAGE]
    assert (await _list_state(db_session, list_id))[0] == STATUS_DRAFT


# FR-4.5.20 ------------------------------------------------------------------


async def test_publish_valid_list_sets_published_and_redirects(async_client, db_session, fixed_now):
    """FR-4.5.20: koşullar sağlanınca liste yayında olur; sayfada formlar kalkar."""
    list_id, _ = await _owner_list(async_client, db_session)

    response = await _post_publish(async_client, list_id=list_id)

    assert response.status_code == 303
    assert response.headers["location"] == f"/harvest-lists/{list_id}"
    assert await _list_state(db_session, list_id) == (STATUS_PUBLISHED, OPEN_DEADLINE)

    page = await async_client.get(f"/harvest-lists/{list_id}")
    assert page.status_code == 200
    assert _status_label(page.text) == "Yayında"
    assert _list_form_actions(page.text) == set()


# FR-4.5.21 ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("user_key", "expected_status", "expected_list_status"),
    [
        ("producer", 303, STATUS_PUBLISHED),
        ("other_producer", 403, STATUS_DRAFT),
        ("manager", 403, STATUS_DRAFT),
        ("consumer", 403, STATUS_DRAFT),
    ],
)
async def test_publish_only_by_owner(
    async_client, db_session, fixed_now, user_key, expected_status, expected_list_status
):
    """FR-4.5.21: yayınlama yalnız liste sahibi üreticiden kabul edilir."""
    data = await _setup_group(db_session)
    list_id = await _create_list(
        db_session,
        group_id=data["group_id"],
        producer_membership_id=data["membership_ids"]["producer"],
    )
    product_id = await _create_product(db_session)
    await _create_item(db_session, list_id=list_id, product_id=product_id)
    await _login(async_client, email=data["emails"][user_key])

    response = await _post_publish(async_client, list_id=list_id)

    assert response.status_code == expected_status
    assert (await _list_state(db_session, list_id))[0] == expected_list_status


async def test_publish_without_csrf_returns_403(async_client, db_session, fixed_now):
    """Yayınlama CSRF doğrulamalıdır; liste taslak kalır."""
    list_id, _ = await _owner_list(async_client, db_session)

    response = await async_client.post(
        f"/harvest-lists/{list_id}/publish",
        data={"csrf_token": "gecersiz"},
        follow_redirects=False,
    )

    assert response.status_code == 403
    assert (await _list_state(db_session, list_id))[0] == STATUS_DRAFT


async def test_publish_unknown_list_returns_404(async_client, db_session, fixed_now):
    """FR-4.5.2: bilinmeyen listeyi yayınlama 404."""
    await _owner_list(async_client, db_session)

    response = await _post_publish(async_client, list_id=999_999)

    assert response.status_code == 404


# FR-4.5.22 / UC4 A9 ---------------------------------------------------------


@pytest.mark.parametrize(
    ("request_kind", "expected_message"),
    [
        ("add", PUBLISHED_ITEM_ADD_CONFLICT_MESSAGE),
        ("delete", PUBLISHED_ITEM_DELETE_CONFLICT_MESSAGE),
        ("deadline", PUBLISHED_DEADLINE_CONFLICT_MESSAGE),
        ("republish", ALREADY_PUBLISHED_MESSAGE),
    ],
)
async def test_published_list_rejects_changes_with_409(
    async_client, db_session, fixed_now, request_kind, expected_message
):
    """FR-4.5.22: yayındaki listede dört istek türü 409 ve Türkçe ileti alır; liste değişmez."""
    list_id, item_id = await _owner_list(async_client, db_session, status=STATUS_PUBLISHED)
    other_product_id = await _create_product(db_session, name="Biber")
    csrf_token = await _session_csrf(async_client)

    if request_kind == "add":
        url = f"/harvest-lists/{list_id}/items"
        data = {"product_id": str(other_product_id), "price": "30", "quantity": "5"}
    elif request_kind == "delete":
        url = f"/harvest-lists/{list_id}/items/{item_id}/delete"
        data = {}
    elif request_kind == "deadline":
        url = f"/harvest-lists/{list_id}/deadline"
        data = {"order_deadline": "2026-12-15T18:00"}
    else:
        url = f"/harvest-lists/{list_id}/publish"
        data = {}

    response = await async_client.post(
        url, data={**data, "csrf_token": csrf_token}, follow_redirects=False
    )

    assert response.status_code == 409
    assert _error_messages(response.text) == [expected_message]
    assert _list_form_actions(response.text) == set()
    assert await _list_state(db_session, list_id) == (STATUS_PUBLISHED, OPEN_DEADLINE)
    assert await _item_ids(db_session, list_id) == {item_id}


async def test_published_list_htmx_add_returns_409_fragment(async_client, db_session, fixed_now):
    """FR-4.5.22 + FR-4.5.18: HTMX ekleme isteği 409 ile yalnız kalem bölümünü döndürür."""
    list_id, item_id = await _owner_list(async_client, db_session, status=STATUS_PUBLISHED)
    other_product_id = await _create_product(db_session, name="Biber")
    csrf_token = await _session_csrf(async_client)

    response = await async_client.post(
        f"/harvest-lists/{list_id}/items",
        data={
            "product_id": str(other_product_id),
            "price": "30",
            "quantity": "5",
            "csrf_token": csrf_token,
        },
        headers=HTMX_HEADERS,
        follow_redirects=False,
    )

    assert response.status_code == 409
    # Yanıt tam sayfa değil, yalnız kalem bölümüdür.
    assert response.text.strip().startswith('<section id="harvest-items">')
    assert response.text.strip().endswith("</section>")
    assert _error_messages(response.text) == [PUBLISHED_ITEM_ADD_CONFLICT_MESSAGE]
    assert await _item_ids(db_session, list_id) == {item_id}
