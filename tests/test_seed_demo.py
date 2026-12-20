from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog_products import CatalogProduct
from app.models.delivery_codes import DeliveryCode
from app.models.groups import Group
from app.models.harvest_list_items import HarvestListItem
from app.models.harvest_lists import HarvestList
from app.models.memberships import Membership
from app.models.notifications import Notification
from app.models.order_items import OrderItem
from app.models.orders import Order
from app.models.users import User
from app.security import verify_password
from app.services.delivery import hash_delivery_code
from scripts.seed_demo import DEMO_ACCOUNTS, DEMO_CATALOG, seed_bulk, seed_demo

PASSWORD = "GucluParola123!"


async def test_seed_demo_creates_expected_data_and_is_idempotent(db_session: AsyncSession):
    first = await seed_demo(db_session, password=PASSWORD)
    second = await seed_demo(db_session, password=PASSWORD)

    assert first.group_id == second.group_id
    assert first.harvest_list_id == second.harvest_list_id
    assert first.invite_code == second.invite_code

    assert await db_session.scalar(select(func.count(User.id))) == len(DEMO_ACCOUNTS)
    assert await db_session.scalar(select(func.count(Group.id))) == 1
    assert await db_session.scalar(select(func.count(Membership.id))) == len(DEMO_ACCOUNTS)
    assert await db_session.scalar(select(func.count(CatalogProduct.id))) == len(DEMO_CATALOG)
    assert await db_session.scalar(select(func.count(HarvestList.id))) == 1
    assert await db_session.scalar(select(func.count(HarvestListItem.id))) == len(DEMO_CATALOG)
    assert await db_session.scalar(select(func.count(Order.id))) == 5
    assert await db_session.scalar(select(func.count(OrderItem.id))) == 6
    assert await db_session.scalar(select(func.count(DeliveryCode.id))) == 2
    assert await db_session.scalar(select(func.count(Notification.id))) == 2

    users = (await db_session.scalars(select(User).order_by(User.email))).all()
    assert {user.email for user in users} == {email for email, _, _ in DEMO_ACCOUNTS}
    for user in users:
        assert verify_password(PASSWORD, user.password_hash)

    roles = {
        (membership.user_id, membership.role, membership.status)
        for membership in (await db_session.scalars(select(Membership))).all()
    }
    assert len(roles) == len(DEMO_ACCOUNTS)
    assert sum(1 for _, role, status in roles if role == "consumer" and status == "active") == 3
    assert sum(1 for _, role, status in roles if role == "producer" and status == "active") == 1
    assert sum(1 for _, role, status in roles if role == "manager" and status == "active") == 1

    harvest_list = await db_session.get(HarvestList, first.harvest_list_id)
    assert harvest_list is not None
    assert harvest_list.status == "published"
    assert harvest_list.order_deadline is not None

    order_statuses = sorted((await db_session.scalars(select(Order.status))).all())
    assert order_statuses == [
        "paid",
        "pending_payment",
        "picked_up",
        "ready_for_pickup",
        "ready_for_pickup",
    ]

    stock = {
        item.product_id: item.quantity_available
        for item in (await db_session.scalars(select(HarvestListItem))).all()
    }
    products = {
        product.id: product.name
        for product in (await db_session.scalars(select(CatalogProduct))).all()
    }
    assert {products[product_id]: quantity for product_id, quantity in stock.items()} == {
        "Domates": 46,
        "Salatalık": 38,
        "Marul": 29,
    }

    codes = (await db_session.scalars(select(DeliveryCode))).all()
    active_codes = [code for code in codes if code.used_at is None]
    assert len(active_codes) == 1
    notification = await db_session.scalar(
        select(Notification).where(Notification.delivery_code.is_not(None))
    )
    assert notification is not None
    assert notification.delivery_code is not None
    assert active_codes[0].code_hash == hash_delivery_code(notification.delivery_code)


async def test_seed_bulk_adds_lists_and_orders_without_duplicates(db_session: AsyncSession):
    summary = await seed_demo(db_session, password=PASSWORD)

    created_lists, created_orders = await seed_bulk(
        db_session,
        group_id=summary.group_id,
        producer_membership_id=summary.producer_membership_id,
        list_count=3,
        orders_per_list=4,
    )
    assert created_lists == 3
    assert created_orders == 12
    assert await db_session.scalar(select(func.count(HarvestList.id))) == 4
    assert await db_session.scalar(select(func.count(Order.id))) == 17
    assert await db_session.scalar(select(func.count(OrderItem.id))) == 18

    again = await seed_bulk(
        db_session,
        group_id=summary.group_id,
        producer_membership_id=summary.producer_membership_id,
        list_count=3,
        orders_per_list=4,
    )
    assert again == (0, 0)
    assert await db_session.scalar(select(func.count(Order.id))) == 17
