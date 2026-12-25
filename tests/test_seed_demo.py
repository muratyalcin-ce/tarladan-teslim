from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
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
CONSUMER1 = "demo-tuketici1@example.com"
CONSUMER2 = "demo-tuketici2@example.com"
CONSUMER3 = "demo-tuketici3@example.com"


def _assert_offset(
    value: datetime,
    *,
    start: datetime,
    end: datetime,
    offset: timedelta,
    message: str,
) -> None:
    assert start + offset <= value <= end + offset, message


async def _orders_with_consumer(
    db_session: AsyncSession,
) -> list[tuple[Order, str, datetime]]:
    rows = (
        await db_session.execute(
            select(Order, User.email, HarvestList.order_deadline)
            .join(Membership, Membership.id == Order.consumer_membership_id)
            .join(User, User.id == Membership.user_id)
            .join(HarvestList, HarvestList.id == Order.harvest_list_id)
        )
    ).all()
    return [(row[0], row[1], row[2]) for row in rows]


async def _stock_by_list(
    db_session: AsyncSession, list_ids: list[int]
) -> dict[int, dict[str, int]]:
    rows = (
        await db_session.execute(
            select(
                HarvestListItem.harvest_list_id,
                CatalogProduct.name,
                HarvestListItem.quantity_available,
            )
            .join(CatalogProduct, CatalogProduct.id == HarvestListItem.product_id)
            .where(HarvestListItem.harvest_list_id.in_(list_ids))
        )
    ).all()
    stock: dict[int, dict[str, int]] = {list_id: {} for list_id in list_ids}
    for list_id, name, quantity_available in rows:
        stock[list_id][name] = quantity_available
    return stock


async def test_seed_demo_creates_expected_data_and_is_idempotent(db_session: AsyncSession):
    first = await seed_demo(db_session, password=PASSWORD)
    second = await seed_demo(db_session, password=PASSWORD)

    assert first.group_id == second.group_id
    assert first.harvest_list_id == second.harvest_list_id
    assert first.last_week_harvest_list_id == second.last_week_harvest_list_id
    assert first.invite_code == second.invite_code
    assert first.demo_orders_created == 5
    assert second.demo_orders_created == 0

    assert await db_session.scalar(select(func.count(User.id))) == len(DEMO_ACCOUNTS)
    assert await db_session.scalar(select(func.count(Group.id))) == 1
    assert await db_session.scalar(select(func.count(Membership.id))) == len(DEMO_ACCOUNTS)
    assert await db_session.scalar(select(func.count(CatalogProduct.id))) == len(DEMO_CATALOG)
    assert await db_session.scalar(select(func.count(HarvestList.id))) == 2
    assert await db_session.scalar(select(func.count(HarvestListItem.id))) == (
        2 * len(DEMO_CATALOG)
    )
    assert await db_session.scalar(select(func.count(Order.id))) == 5
    assert await db_session.scalar(select(func.count(OrderItem.id))) == 6
    assert await db_session.scalar(select(func.count(DeliveryCode.id))) == 3
    assert await db_session.scalar(select(func.count(Notification.id))) == 3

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


async def test_seed_demo_two_week_cycle_dates_stock_and_notifications(
    db_session: AsyncSession,
):
    start = datetime.now(UTC)
    summary = await seed_demo(db_session, password=PASSWORD)
    end = datetime.now(UTC)

    open_list = await db_session.get(HarvestList, summary.harvest_list_id)
    last_week_list = await db_session.get(HarvestList, summary.last_week_harvest_list_id)
    assert open_list is not None
    assert last_week_list is not None
    assert open_list.id != last_week_list.id
    assert open_list.status == "published"
    assert last_week_list.status == "published"

    _assert_offset(
        open_list.order_deadline,
        start=start,
        end=end,
        offset=timedelta(days=7),
        message="Bu haftanın listesi şu andan 7 gün sonra kapanmalı",
    )
    _assert_offset(
        last_week_list.order_deadline,
        start=start,
        end=end,
        offset=-timedelta(days=9),
        message="Geçen haftanın listesi 9 gün önce kapanmış olmalı",
    )
    _assert_offset(
        open_list.created_at,
        start=start,
        end=end,
        offset=-timedelta(days=1),
        message="Bu haftanın listesi siparişlerden önce oluşturulmuş olmalı",
    )
    _assert_offset(
        last_week_list.created_at,
        start=start,
        end=end,
        offset=-timedelta(days=16),
        message="Geçen haftanın listesi kendi kapanışından önce oluşturulmuş olmalı",
    )
    assert open_list.created_at < open_list.order_deadline
    assert last_week_list.created_at < last_week_list.order_deadline

    orders = await _orders_with_consumer(db_session)
    created_by_list = {
        open_list.id: open_list.created_at,
        last_week_list.id: last_week_list.created_at,
    }
    for order, _email, deadline in orders:
        assert order.created_at < deadline
        assert created_by_list[order.harvest_list_id] < order.created_at

    open_orders = {
        email: order for order, email, _deadline in orders if order.harvest_list_id == open_list.id
    }
    assert set(open_orders) == {CONSUMER1, CONSUMER2}
    assert open_orders[CONSUMER1].status == "pending_payment"
    assert open_orders[CONSUMER1].payment_status == "unpaid"
    assert open_orders[CONSUMER1].ready_at is None
    assert open_orders[CONSUMER2].status == "paid"
    assert open_orders[CONSUMER2].payment_status == "paid"
    assert open_orders[CONSUMER2].ready_at is None

    closed_orders = {
        email: order
        for order, email, _deadline in orders
        if order.harvest_list_id == last_week_list.id
    }
    assert set(closed_orders) == {CONSUMER1, CONSUMER2, CONSUMER3}
    uncollected = closed_orders[CONSUMER2]
    collected = closed_orders[CONSUMER1]
    ready = closed_orders[CONSUMER3]

    assert (uncollected.status, uncollected.payment_status) == ("ready_for_pickup", "paid")
    _assert_offset(
        uncollected.ready_at,
        start=start,
        end=end,
        offset=-timedelta(days=8),
        message="Alınmayan sipariş 8 gün önce teslimata hazır olmalı",
    )
    assert uncollected.pickup_deadline == uncollected.ready_at + timedelta(days=7)
    _assert_offset(
        uncollected.pickup_deadline,
        start=start,
        end=end,
        offset=-timedelta(days=1),
        message="Alınmayan siparişin alma süresi 1 gün önce dolmuş olmalı",
    )
    assert uncollected.picked_up_at is None

    assert (collected.status, collected.payment_status) == ("picked_up", "paid")
    _assert_offset(
        collected.ready_at,
        start=start,
        end=end,
        offset=-timedelta(days=8),
        message="Toplanan sipariş 8 gün önce teslimata hazır olmalı",
    )
    assert collected.pickup_deadline == collected.ready_at + timedelta(days=7)
    assert collected.picked_up_at is not None
    assert collected.ready_at < collected.picked_up_at < collected.pickup_deadline
    _assert_offset(
        collected.picked_up_at,
        start=start,
        end=end,
        offset=-timedelta(days=2),
        message="Toplanan sipariş 2 gün önce alınmış olmalı",
    )

    assert (ready.status, ready.payment_status) == ("ready_for_pickup", "paid")
    _assert_offset(
        ready.ready_at,
        start=start,
        end=end,
        offset=-timedelta(hours=2),
        message="Hazır sipariş 2 saat önce teslimata hazır olmalı",
    )
    assert ready.pickup_deadline == ready.ready_at + timedelta(days=7)
    assert ready.picked_up_at is None

    stock = await _stock_by_list(db_session, [open_list.id, last_week_list.id])
    assert stock[open_list.id] == {"Domates": 47, "Salatalık": 39, "Marul": 30}
    assert stock[last_week_list.id] == {"Domates": 49, "Salatalık": 39, "Marul": 29}

    users_by_email = {user.email: user for user in (await db_session.scalars(select(User))).all()}
    notifications = (await db_session.scalars(select(Notification))).all()
    notifications_by_order = {notification.order_id: notification for notification in notifications}
    assert len(notifications) == 3
    assert set(notifications_by_order) == {uncollected.id, collected.id, ready.id}
    assert all(order.ready_at is not None for order in closed_orders.values())
    assert not any(
        notification.order_id in {order.id for order in open_orders.values()}
        for notification in notifications
    )

    for email, order in closed_orders.items():
        notification = notifications_by_order[order.id]
        assert notification.user_id == users_by_email[email].id
        assert notification.created_at == order.ready_at

    assert notifications_by_order[uncollected.id].delivery_code is None
    assert notifications_by_order[uncollected.id].read_at is None
    assert notifications_by_order[collected.id].delivery_code is None
    assert notifications_by_order[collected.id].read_at == collected.picked_up_at
    ready_notification = notifications_by_order[ready.id]
    assert ready_notification.delivery_code is not None
    assert ready_notification.read_at is None
    assert [
        notification.order_id
        for notification in notifications
        if notification.delivery_code is not None
    ] == [ready.id]

    codes = (await db_session.scalars(select(DeliveryCode))).all()
    codes_by_order = {code.order_id: code for code in codes}
    assert len(codes) == 3
    assert set(codes_by_order) == {uncollected.id, collected.id, ready.id}
    uncollected_code = codes_by_order[uncollected.id]
    assert uncollected_code.expires_at == uncollected.pickup_deadline
    assert uncollected_code.used_at is None
    collected_code = codes_by_order[collected.id]
    assert collected_code.expires_at == collected.pickup_deadline
    assert collected_code.used_at == collected.picked_up_at
    ready_code = codes_by_order[ready.id]
    assert ready_code.expires_at == ready.pickup_deadline
    assert ready_code.used_at is None
    assert ready_code.code_hash == hash_delivery_code(ready_notification.delivery_code)
    assert [code.order_id for code in codes if code.used_at is None and code.expires_at > end] == [
        ready.id
    ]


async def test_seed_demo_reconciles_legacy_single_open_list(db_session: AsyncSession):
    summary = await seed_demo(db_session, password=PASSWORD)
    open_list = await db_session.get(HarvestList, summary.harvest_list_id)
    last_week_list = await db_session.get(HarvestList, summary.last_week_harvest_list_id)
    assert open_list is not None
    assert last_week_list is not None

    open_items = dict(
        (
            await db_session.execute(
                select(HarvestListItem.id, CatalogProduct.name)
                .join(CatalogProduct, CatalogProduct.id == HarvestListItem.product_id)
                .where(HarvestListItem.harvest_list_id == open_list.id)
            )
        ).all()
    )
    open_item_by_name = {name: item_id for item_id, name in open_items.items()}
    legacy_orders = (
        await db_session.scalars(select(Order).where(Order.harvest_list_id == last_week_list.id))
    ).all()
    for order in legacy_orders:
        order_items = (
            await db_session.scalars(select(OrderItem).where(OrderItem.order_id == order.id))
        ).all()
        for order_item in order_items:
            order_item.harvest_list_item_id = open_item_by_name[order_item.product_name]
        order.harvest_list_id = open_list.id

    # Eski tek listeli demo verisi: beş siparişin ardından kalan stoklar.
    for name, quantity in {"Domates": 46, "Salatalık": 38, "Marul": 29}.items():
        await db_session.execute(
            update(HarvestListItem)
            .where(HarvestListItem.id == open_item_by_name[name])
            .values(quantity_available=quantity)
        )
    await db_session.execute(
        delete(HarvestListItem).where(HarvestListItem.harvest_list_id == last_week_list.id)
    )
    await db_session.execute(delete(HarvestList).where(HarvestList.id == last_week_list.id))
    await db_session.commit()

    reconciled = await seed_demo(db_session, password=PASSWORD)

    assert reconciled.harvest_list_id == open_list.id
    assert reconciled.last_week_harvest_list_id != last_week_list.id
    assert reconciled.demo_orders_created == 3
    assert await db_session.scalar(select(func.count(HarvestList.id))) == 2
    assert await db_session.scalar(select(func.count(HarvestListItem.id))) == 6
    assert await db_session.scalar(select(func.count(Order.id))) == 5
    assert await db_session.scalar(select(func.count(OrderItem.id))) == 6
    assert await db_session.scalar(select(func.count(DeliveryCode.id))) == 3
    assert await db_session.scalar(select(func.count(Notification.id))) == 3
    stock = await _stock_by_list(db_session, [open_list.id, reconciled.last_week_harvest_list_id])
    assert stock[open_list.id] == {"Domates": 47, "Salatalık": 39, "Marul": 30}
    assert stock[reconciled.last_week_harvest_list_id] == {
        "Domates": 49,
        "Salatalık": 39,
        "Marul": 29,
    }
    notifications = (await db_session.scalars(select(Notification))).all()
    assert len([n for n in notifications if n.delivery_code is not None]) == 1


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
    assert await db_session.scalar(select(func.count(HarvestList.id))) == 5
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
