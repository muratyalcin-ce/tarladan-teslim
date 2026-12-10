"""FE için şablon bağlamı: hasat listesi sayfasında group_id, liste sayfasında can_create.

httpx AsyncClient şablon bağlamını vermez (response.context yalnız Starlette
TestClient'ta var); bağlam, router modülündeki render çağrısı sarılarak yakalanır.
"""

import pytest

from app.models.groups import Group
from app.permissions import ROLE_PRODUCER, STATUS_PENDING
from app.routers import harvest_lists as harvest_router
from app.services import harvest_lists as harvest_service
from tests.factories import create_membership, create_user
from tests.test_orders_create import FIXED_NOW, PASSWORD, _login, _setup_group, _setup_list


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


@pytest.fixture
def rendered(monkeypatch):
    """Router'ın render çağrılarını (şablon adı, bağlam) olarak kaydeder."""
    calls: list[tuple[str, dict]] = []
    original = harvest_router.render

    def _capture(request, name, context=None, *args, **kwargs):
        calls.append((name, dict(context or {})))
        return original(request, name, context, *args, **kwargs)

    monkeypatch.setattr(harvest_router, "render", _capture)
    return calls


def _context(calls: list[tuple[str, dict]], template: str) -> dict:
    matching = [context for name, context in calls if name == template]
    assert len(matching) == 1, [name for name, _ in calls]
    return matching[0]


@pytest.mark.parametrize("user_key", ["producer", "consumer", "manager"])
async def test_detail_context_has_group_id(async_client, db_session, fixed_now, rendered, user_key):
    """harvest_lists/detail.html bağlamında listenin grubu (int)."""
    data = await _setup_group(db_session)
    list_id, _ = await _setup_list(db_session, data)
    await _login(async_client, email=data["emails"][user_key])

    response = await async_client.get(f"/harvest-lists/{list_id}")

    assert response.status_code == 200
    context = _context(rendered, "harvest_lists/detail.html")
    assert context["group_id"] == data["group_id"]
    assert type(context["group_id"]) is int


@pytest.mark.parametrize(
    ("user_key", "expected"),
    [("producer", True), ("consumer", False), ("manager", False)],
)
async def test_list_context_can_create(
    async_client, db_session, fixed_now, rendered, user_key, expected
):
    """harvest_lists/list.html bağlamında can_create: yalnız grubun aktif Üreticisi."""
    data = await _setup_group(db_session)
    await _login(async_client, email=data["emails"][user_key])

    response = await async_client.get(f"/groups/{data['group_id']}/harvest-lists")

    assert response.status_code == 200
    assert _context(rendered, "harvest_lists/list.html")["can_create"] is expected


async def test_pending_producer_gets_403(async_client, db_session, fixed_now, rendered):
    """Onay bekleyen üretici liste sayfasına erişemez; bağlam üretilmez (can_create yok)."""
    data = await _setup_group(db_session)
    group = await db_session.get(Group, data["group_id"])
    user = await create_user(db_session, email="bekleyen@example.com", password=PASSWORD)
    await create_membership(
        db_session, user=user, group=group, role=ROLE_PRODUCER, status=STATUS_PENDING
    )
    await _login(async_client, email="bekleyen@example.com")

    response = await async_client.get(f"/groups/{data['group_id']}/harvest-lists")

    assert response.status_code == 403
    assert [name for name, _ in rendered if name == "harvest_lists/list.html"] == []
