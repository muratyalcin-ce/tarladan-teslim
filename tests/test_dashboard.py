import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog_products import CatalogProduct
from app.models.harvest_list_items import HarvestListItem
from app.models.harvest_lists import HarvestList
from app.permissions import ROLE_CONSUMER, ROLE_MANAGER, ROLE_PRODUCER
from tests.factories import create_group, create_membership, create_user
from tests.test_orders_create import OPEN_DEADLINE, _login

PASSWORD = "GucluParola123!"


async def _dashboard_setup(db_session: AsyncSession) -> dict:
    manager = await create_user(db_session, email="manager@example.com", password=PASSWORD)
    producer = await create_user(db_session, email="producer@example.com", password=PASSWORD)
    other_producer = await create_user(
        db_session, email="other-producer@example.com", password=PASSWORD
    )
    consumer = await create_user(db_session, email="consumer@example.com", password=PASSWORD)
    group = await create_group(db_session, creator=manager)
    await create_membership(db_session, user=manager, group=group, role=ROLE_MANAGER)
    producer_membership = await create_membership(
        db_session, user=producer, group=group, role=ROLE_PRODUCER
    )
    other_membership = await create_membership(
        db_session, user=other_producer, group=group, role=ROLE_PRODUCER
    )
    consumer_membership = await create_membership(
        db_session, user=consumer, group=group, role=ROLE_CONSUMER
    )
    product = CatalogProduct(name="Domates", unit="kg")
    db_session.add(product)
    await db_session.commit()
    await db_session.refresh(product)
    harvest_list = HarvestList(
        group_id=group.id,
        producer_membership_id=producer_membership.id,
        order_deadline=OPEN_DEADLINE,
        status="published",
    )
    db_session.add(harvest_list)
    await db_session.commit()
    await db_session.refresh(harvest_list)
    item = HarvestListItem(
        harvest_list_id=harvest_list.id,
        product_id=product.id,
        unit="kg",
        price=10,
        quantity_available=10,
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)
    other_list = HarvestList(
        group_id=group.id,
        producer_membership_id=other_membership.id,
        order_deadline=OPEN_DEADLINE,
        status="published",
    )
    db_session.add(other_list)
    await db_session.commit()
    await db_session.refresh(other_list)
    return {
        "manager": manager,
        "producer": producer,
        "other_producer": other_producer,
        "consumer": consumer,
        "group": group,
        "harvest_list": harvest_list,
        "other_list": other_list,
        "product": product,
        "consumer_membership": consumer_membership,
        "item": item,
    }


@pytest.fixture
def fixed_now(monkeypatch):
    from app.services import harvest_lists as harvest_service
    from tests.test_orders_create import FIXED_NOW

    monkeypatch.setattr(harvest_service, "utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


async def test_producer_home_links_directly_to_collection_and_delivery(
    async_client: AsyncClient, db_session: AsyncSession, fixed_now
):
    data = await _dashboard_setup(db_session)
    await _login(async_client, email=data["producer"].email)

    response = await async_client.get("/")

    assert response.status_code == 200
    assert "Hasat listelerim" in response.text
    assert f'href="/harvest-lists/{data["harvest_list"].id}"' in response.text
    assert f'href="/harvest-lists/{data["harvest_list"].id}/collection"' in response.text
    assert f'href="/harvest-lists/{data["harvest_list"].id}/delivery"' in response.text
    assert "Hasat listesi oluştur" in response.text
    assert "Domates" in response.text
    assert "10,00 TL/kg" in response.text
    assert "10 kg kaldı" in response.text


async def test_consumer_home_shows_open_order_link_but_not_other_lists(
    async_client: AsyncClient, db_session: AsyncSession, fixed_now
):
    data = await _dashboard_setup(db_session)
    await _login(async_client, email=data["consumer"].email)

    response = await async_client.get("/")

    assert response.status_code == 200
    assert "Açık listeler" in response.text
    assert f'href="/harvest-lists/{data["harvest_list"].id}/order"' in response.text
    assert "Domates" in response.text
    assert "10,00 TL/kg" in response.text
    assert f"/harvest-lists/{data['harvest_list'].id}/collection" not in response.text
    assert "Domates" in response.text
    assert "10,00 TL/kg" in response.text


async def test_manager_home_shows_direct_management_links(
    async_client: AsyncClient, db_session: AsyncSession, fixed_now
):
    data = await _dashboard_setup(db_session)
    await _login(async_client, email=data["manager"].email)

    response = await async_client.get("/")

    assert response.status_code == 200
    assert "Yönettiğim gruplar" in response.text
    group_id = data["group"].id
    assert f'href="/groups/{group_id}/applications"' in response.text
    assert f'href="/groups/{group_id}/uncollected"' in response.text
    assert f'href="/groups/{group_id}/settings"' in response.text


async def test_group_detail_consumer_sees_open_order_link(
    async_client: AsyncClient, db_session: AsyncSession, fixed_now
):
    data = await _dashboard_setup(db_session)
    await _login(async_client, email=data["consumer"].email)

    response = await async_client.get(f"/groups/{data['group'].id}")

    assert response.status_code == 200
    assert "Açık listeler" in response.text
    assert f'href="/harvest-lists/{data["harvest_list"].id}/order"' in response.text
    assert "Domates" in response.text
    assert "10,00 TL/kg" in response.text


async def test_group_detail_producer_sees_quick_actions(
    async_client: AsyncClient, db_session: AsyncSession, fixed_now
):
    data = await _dashboard_setup(db_session)
    await _login(async_client, email=data["producer"].email)

    response = await async_client.get(f"/groups/{data['group'].id}")

    assert response.status_code == 200
    assert "Bu gruptaki listeleriniz" in response.text
    assert f'href="/harvest-lists/{data["harvest_list"].id}/collection"' in response.text
    assert f'href="/harvest-lists/{data["harvest_list"].id}/delivery"' in response.text
    assert f'href="/groups/{data["group"].id}/harvest-lists/new"' in response.text


async def test_home_has_group_specific_create_links_for_multiple_producer_groups(
    async_client: AsyncClient, db_session: AsyncSession
):
    producer = await create_user(db_session, email="multi-producer@example.com", password=PASSWORD)
    manager1 = await create_user(db_session, email="manager1@example.com", password=PASSWORD)
    manager2 = await create_user(db_session, email="manager2@example.com", password=PASSWORD)
    group1 = await create_group(db_session, creator=manager1, name="Birinci Üretici Grubu")
    group2 = await create_group(db_session, creator=manager2, name="İkinci Üretici Grubu")
    await create_membership(db_session, user=producer, group=group1, role=ROLE_PRODUCER)
    await create_membership(db_session, user=producer, group=group2, role=ROLE_PRODUCER)
    await _login(async_client, email=producer.email)

    response = await async_client.get("/")

    assert response.status_code == 200
    assert f'href="/groups/{group1.id}/harvest-lists/new"' in response.text
    assert f'href="/groups/{group2.id}/harvest-lists/new"' in response.text
    assert "Birinci Üretici Grubu" in response.text
    assert "İkinci Üretici Grubu" in response.text
    assert response.text.count("Hasat listesi oluştur") == 2


async def test_home_supports_mixed_roles_in_different_groups(
    async_client: AsyncClient, db_session: AsyncSession, fixed_now
):
    user = await create_user(db_session, email="mixed@example.com", password=PASSWORD)
    other_manager = await create_user(
        db_session, email="other-manager@example.com", password=PASSWORD
    )
    other_producer = await create_user(
        db_session, email="other-producer@example.com", password=PASSWORD
    )

    producer_group = await create_group(
        db_session, creator=other_manager, name="Üretici Olduğum Grup"
    )
    consumer_group = await create_group(
        db_session, creator=other_manager, name="Tüketici Olduğum Grup"
    )
    manager_group = await create_group(db_session, creator=other_manager, name="Yönettiğim Grup")
    await create_membership(db_session, user=user, group=producer_group, role=ROLE_PRODUCER)
    await create_membership(db_session, user=user, group=consumer_group, role=ROLE_CONSUMER)
    await create_membership(db_session, user=user, group=manager_group, role=ROLE_MANAGER)

    producer_membership = await create_membership(
        db_session, user=other_producer, group=consumer_group, role=ROLE_PRODUCER
    )
    product = CatalogProduct(name="Salatalık", unit="kg")
    db_session.add(product)
    await db_session.commit()
    await db_session.refresh(product)
    harvest_list = HarvestList(
        group_id=consumer_group.id,
        producer_membership_id=producer_membership.id,
        order_deadline=OPEN_DEADLINE,
        status="published",
    )
    db_session.add(harvest_list)
    await db_session.commit()
    await db_session.refresh(harvest_list)
    db_session.add(
        HarvestListItem(
            harvest_list_id=harvest_list.id,
            product_id=product.id,
            unit="kg",
            price=12,
            quantity_available=8,
        )
    )
    await db_session.commit()
    await _login(async_client, email=user.email)

    response = await async_client.get("/")

    assert response.status_code == 200
    assert "Hasat listelerim" in response.text
    assert "Açık listeler" in response.text
    assert "Yönettiğim gruplar" in response.text
    assert f'href="/groups/{producer_group.id}/harvest-lists/new"' in response.text
    assert f'href="/harvest-lists/{harvest_list.id}/order"' in response.text
    assert f'href="/groups/{manager_group.id}/applications"' in response.text
    assert f'href="/groups/{consumer_group.id}/harvest-lists/new"' not in response.text
    assert f'href="/groups/{producer_group.id}/applications"' not in response.text
    assert "Salatalık" in response.text
    assert "12,00 TL/kg" in response.text
