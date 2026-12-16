"""UC8 Teslimi İşaretle: Grup Yöneticisinin "Alınmadı" siparişler sayfası.

FR-4.9.25 – FR-4.9.28, FR-4.8.17, 4.10 yetki ve NFR-5.2.2. Yardımcılar id ya da düz
değer döndürür.
"""

import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.errors import FORBIDDEN_MESSAGE, NOT_FOUND_MESSAGE
from app.models.memberships import Membership
from app.models.users import User
from app.security import build_login_redirect_url
from app.services import harvest_lists as harvest_service
from tests.order_helpers import element_text, has_id
from tests.test_delivery import add_order
from tests.test_orders_create import FIXED_NOW, _login, _setup_group
from tests.test_orders_list import _second_group_list
from tests.test_pickup import CODE, add_ready_order, setup_pickup

EMPTY_MESSAGE = "Alınmadı durumunda sipariş yok."
EXPIRED = FIXED_NOW - timedelta(hours=1)


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


def uncollected_url(group_id: int) -> str:
    return f"/groups/{group_id}/uncollected"


def uncollected_ids(page_html: str) -> list[int]:
    """Sayfadaki sipariş id'leri, sayfadaki sırayla."""
    return [int(value) for value in re.findall(r'<li id="uncollected-order-(\d+)">', page_html)]


async def _rename(db_session, data: dict, user_key: str, name: str) -> None:
    user_id = await db_session.scalar(
        select(Membership.user_id).where(Membership.id == data["membership_ids"][user_key])
    )
    await db_session.execute(update(User).where(User.id == user_id).values(display_name=name))
    await db_session.commit()


async def _add(
    db_session,
    data: dict,
    *,
    pickup_deadline: datetime | None,
    status: str = "ready_for_pickup",
) -> int:
    return await add_order(
        db_session,
        data,
        list_id=data["list_id"],
        item_id=data["item_id"],
        status=status,
        pickup_deadline=pickup_deadline,
    )


# FR-4.9.25 --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("user_key", "expected_link"), [("manager", True), ("producer", False), ("consumer", False)]
)
async def test_group_page_link(async_client, db_session, user_key, expected_link):
    """FR-4.9.25: grup sayfasındaki bağlantı yalnız Grup Yöneticisine gösterilir."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["emails"][user_key])

    page = await async_client.get(f"/groups/{data['group_id']}")

    assert page.status_code == 200
    links = re.findall(r'<a id="uncollected-link" href="([^"]+)"', page.text)
    assert links == ([uncollected_url(data["group_id"])] if expected_link else [])


async def test_ordered_by_deadline_then_id(async_client, db_session, fixed_now):
    """FR-4.9.25: bitiş zamanı artan, eşitlikte sipariş id; bitiş anı dolmuş sayılır."""
    data = await setup_pickup(db_session)
    exact_end = await _add(db_session, data, pickup_deadline=FIXED_NOW)
    tie_first = await _add(db_session, data, pickup_deadline=EXPIRED)
    tie_second = await _add(db_session, data, pickup_deadline=EXPIRED)
    oldest = await _add(db_session, data, pickup_deadline=FIXED_NOW - timedelta(days=2))
    await _login(async_client, email=data["emails"]["manager"])

    page = await async_client.get(uncollected_url(data["group_id"]))

    assert uncollected_ids(page.text) == [oldest, tie_first, tie_second, exact_end]


# FR-4.9.26 --------------------------------------------------------------------


async def test_row_content(async_client, db_session, fixed_now):
    """FR-4.9.26: Tüketicinin adı, hasat listesi ve bitiş zamanı (gg.aa.yyyy ss:dd)."""
    data = await setup_pickup(db_session)
    await _rename(db_session, data, "consumer", "Ayşe Yılmaz")
    await _rename(db_session, data, "producer", "Mehmet Çiftçi")
    # 22.30 UTC, Türkiye'de ertesi gün 01.30'dur.
    order_id = await _add(
        db_session, data, pickup_deadline=datetime(2026, 12, 8, 22, 30, tzinfo=UTC)
    )
    await _login(async_client, email=data["emails"]["manager"])

    page = await async_client.get(uncollected_url(data["group_id"]))

    assert page.status_code == 200
    assert "<h1>Alınmayan Siparişler</h1>" in page.text
    assert has_id(page.text, "uncollected-list")
    assert not has_id(page.text, "uncollected-empty")
    prefix = f"uncollected-order-{order_id}"
    assert element_text(page.text, f"{prefix}-consumer") == "Ayşe Yılmaz"
    # Listenin son sipariş zamanı OPEN_DEADLINE: 11.12.2026 12.00 UTC.
    list_label = "Mehmet Çiftçi · Son sipariş zamanı: 11.12.2026 15:00"
    assert element_text(page.text, f"{prefix}-list") == list_label
    assert element_text(page.text, f"{prefix}-deadline") == "09.12.2026 01:30"


async def test_only_own_groups_uncollected_orders(async_client, db_session, fixed_now):
    """FR-4.9.26: başka grubun ve Alınmadı olmayan siparişler listelenmez."""
    data = await setup_pickup(db_session)
    expected = await _add(db_session, data, pickup_deadline=EXPIRED)
    for status, pickup_deadline in (
        ("pending_payment", None),
        ("paid", None),
        ("ready_for_pickup", FIXED_NOW + timedelta(minutes=1)),
        ("picked_up", EXPIRED),
        ("cancelled", None),
    ):
        await _add(db_session, data, status=status, pickup_deadline=pickup_deadline)
    membership_id, other_list_id, other_item_id = await _second_group_list(db_session, data)
    await add_order(
        db_session,
        {"membership_ids": {"consumer": membership_id}},
        list_id=other_list_id,
        item_id=other_item_id,
        status="ready_for_pickup",
        pickup_deadline=EXPIRED,
    )
    await _login(async_client, email=data["emails"]["manager"])

    page = await async_client.get(uncollected_url(data["group_id"]))

    assert uncollected_ids(page.text) == [expected]


# FR-4.9.27 --------------------------------------------------------------------


@pytest.mark.parametrize("user_key", ["producer", "consumer", "outsider"])
async def test_non_manager_forbidden(async_client, db_session, fixed_now, user_key):
    """FR-4.9.27: Grup Yöneticisi olmayan 403 alır; sipariş verisi görünmez."""
    data = await setup_pickup(db_session)
    await _add(db_session, data, pickup_deadline=EXPIRED)
    await _login(async_client, email=data["emails"][user_key])

    page = await async_client.get(uncollected_url(data["group_id"]))

    assert page.status_code == 403
    assert FORBIDDEN_MESSAGE in page.text
    assert uncollected_ids(page.text) == []


async def test_requires_login(async_client, db_session):
    """4.10: oturumsuz istek dönüş adresiyle girişe yönlenir."""
    data = await _setup_group(db_session)
    url = uncollected_url(data["group_id"])

    response = await async_client.get(url, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == build_login_redirect_url(url)


async def test_unknown_group_404(async_client, db_session):
    """4.10: bilinmeyen grup 404."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["emails"]["manager"])

    page = await async_client.get(uncollected_url(999_999))

    assert page.status_code == 404
    assert NOT_FOUND_MESSAGE in page.text


# FR-4.9.28 --------------------------------------------------------------------


async def test_empty_message(async_client, db_session, fixed_now):
    """FR-4.9.28: Alınmadı sipariş yoksa liste yerine ileti gösterilir."""
    data = await setup_pickup(db_session)
    await _add(db_session, data, pickup_deadline=FIXED_NOW + timedelta(minutes=1))
    await _login(async_client, email=data["emails"]["manager"])

    page = await async_client.get(uncollected_url(data["group_id"]))

    assert page.status_code == 200
    assert element_text(page.text, "uncollected-empty") == EMPTY_MESSAGE
    assert not has_id(page.text, "uncollected-list")


# FR-4.8.17 / NFR-5.2.2 ----------------------------------------------------------


async def test_page_has_no_code_and_is_not_cached(async_client, db_session, fixed_now):
    """FR-4.8.17, NFR-5.2.2: kod kayıtta dursa da sayfada yok; sayfa önbelleğe alınmaz."""
    data = await setup_pickup(db_session)
    order_id = await add_ready_order(db_session, data, expires_at=EXPIRED)
    await _login(async_client, email=data["emails"]["manager"])

    page = await async_client.get(uncollected_url(data["group_id"]))

    assert uncollected_ids(page.text) == [order_id]
    assert CODE not in page.text
    assert page.headers["cache-control"] == "no-store"
