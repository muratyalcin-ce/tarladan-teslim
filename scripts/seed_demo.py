"""Create repeatable demo data for local demos, screenshots and pilot practice.

The script is idempotent: existing demo users, memberships, group, catalog
products, this week's open harvest list and last week's closed harvest list are
reused. The password is read from ``DEMO_PASSWORD`` so no credential is stored
in the repository.

Run through ``make demo-seed`` (or ``uv run python -m scripts.seed_demo`` with
``DATABASE_URL`` pointing at the target database and ``DEMO_PASSWORD`` set).
"""

import argparse
import asyncio
import os
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SessionLocal
from app.models.catalog_products import CatalogProduct
from app.models.delivery_codes import DeliveryCode
from app.models.group_pickup_days import GroupPickupDay
from app.models.groups import Group
from app.models.harvest_list_items import HarvestListItem
from app.models.harvest_lists import HarvestList
from app.models.memberships import Membership
from app.models.notifications import Notification
from app.models.order_items import OrderItem
from app.models.orders import Order
from app.models.users import User
from app.permissions import (
    LIST_STATUS_PUBLISHED,
    ROLE_CONSUMER,
    ROLE_MANAGER,
    ROLE_PRODUCER,
    STATUS_ACTIVE,
)
from app.security import hash_password, normalize_email, password_policy_errors, verify_password
from app.services.delivery import generate_delivery_code, hash_delivery_code
from app.services.groups import generate_invite_code
from app.services.orders import (
    ORDER_STATUS_PAID,
    ORDER_STATUS_PENDING_PAYMENT,
    ORDER_STATUS_PICKED_UP,
    ORDER_STATUS_READY_FOR_PICKUP,
    PAYMENT_STATUS_PAID,
    PAYMENT_STATUS_UNPAID,
)

DEMO_PASSWORD_ENV = "DEMO_PASSWORD"
DEMO_GROUP_NAME = "Demo Yerel Gıda Grubu"
DEMO_PICKUP_POINT = "Demo Teslim Noktası"
DEMO_PICKUP_DAYS = (1, 4)
DEMO_PICKUP_WINDOW_DAYS = 7

# İki haftalık demo döngüsü: geçen haftanın kapanmış listesi ve bu haftanın açık listesi.
DEMO_LAST_WEEK_DEADLINE_OFFSET = timedelta(days=9)
DEMO_OPEN_DEADLINE_OFFSET = timedelta(days=7)
DEMO_LAST_WEEK_CREATED_AT_OFFSET = timedelta(days=16)
DEMO_LAST_WEEK_ORDER_CREATED_AT_OFFSET = timedelta(days=15)
DEMO_OPEN_CREATED_AT_OFFSET = timedelta(days=1)
DEMO_OPEN_ORDER_CREATED_AT_OFFSET = timedelta(hours=12)

# (e-mail, display name, role)
DEMO_ACCOUNTS: tuple[tuple[str, str, str], ...] = (
    ("demo-yonetici@example.com", "Demo Yönetici", ROLE_MANAGER),
    ("demo-uretici@example.com", "Demo Üretici", ROLE_PRODUCER),
    ("demo-tuketici1@example.com", "Demo Tüketici 1", ROLE_CONSUMER),
    ("demo-tuketici2@example.com", "Demo Tüketici 2", ROLE_CONSUMER),
    ("demo-tuketici3@example.com", "Demo Tüketici 3", ROLE_CONSUMER),
)

# (name, unit, price, quantity)
DEMO_CATALOG: tuple[tuple[str, str, Decimal, int], ...] = (
    ("Domates", "kg", Decimal("25.00"), 50),
    ("Salatalık", "kg", Decimal("18.00"), 40),
    ("Marul", "adet", Decimal("12.00"), 30),
)


@dataclass(slots=True)
class DemoSeedSummary:
    group_id: int
    invite_code: str
    harvest_list_id: int
    last_week_harvest_list_id: int
    producer_membership_id: int
    demo_orders_created: int
    accounts: tuple[tuple[str, str, str], ...]


async def _ensure_user(db: AsyncSession, *, email: str, display_name: str, password: str) -> User:
    normalized = normalize_email(email)
    user = await db.scalar(select(User).where(User.email == normalized))
    if user is None:
        user = User(
            email=normalized,
            display_name=display_name,
            password_hash=hash_password(password),
            is_active=True,
            kvkk_accepted_at=datetime.now(UTC),
        )
        db.add(user)
        await db.flush()
        return user

    user.display_name = display_name
    user.is_active = True
    if not verify_password(password, user.password_hash):
        user.password_hash = hash_password(password)
    return user


async def _ensure_membership(
    db: AsyncSession,
    *,
    user: User,
    group: Group,
    role: str,
) -> Membership:
    membership = await db.scalar(
        select(Membership).where(
            Membership.user_id == user.id,
            Membership.group_id == group.id,
        )
    )
    if membership is None:
        membership = Membership(
            user_id=user.id,
            group_id=group.id,
            role=role,
            status=STATUS_ACTIVE,
        )
        db.add(membership)
        await db.flush()
        return membership

    membership.role = role
    membership.status = STATUS_ACTIVE
    return membership


async def _ensure_catalog_product(db: AsyncSession, *, name: str, unit: str) -> CatalogProduct:
    product = await db.scalar(select(CatalogProduct).where(CatalogProduct.name == name))
    if product is None:
        product = CatalogProduct(name=name, unit=unit)
        db.add(product)
        await db.flush()
    return product


async def _ensure_harvest_item(
    db: AsyncSession,
    *,
    harvest_list: HarvestList,
    product: CatalogProduct,
    unit: str,
    price: Decimal,
    quantity: int,
) -> HarvestListItem:
    item = await db.scalar(
        select(HarvestListItem).where(
            HarvestListItem.harvest_list_id == harvest_list.id,
            HarvestListItem.product_id == product.id,
        )
    )
    if item is None:
        item = HarvestListItem(
            harvest_list_id=harvest_list.id,
            product_id=product.id,
            unit=unit,
            price=price,
            quantity_available=quantity,
        )
        db.add(item)
        await db.flush()
    return item


async def _create_demo_order(
    db: AsyncSession,
    *,
    harvest_list: HarvestList,
    membership: Membership,
    lines: list[tuple[HarvestListItem, str, int]],
    status: str,
    payment_status: str,
    created_at: datetime | None = None,
    ready_at: datetime | None = None,
    pickup_deadline: datetime | None = None,
    picked_up_at: datetime | None = None,
) -> Order:
    total = sum((item.price * quantity for item, _, quantity in lines), Decimal("0.00"))
    order_values: dict = {
        "harvest_list_id": harvest_list.id,
        "consumer_membership_id": membership.id,
        "status": status,
        "payment_status": payment_status,
        "total_amount": total,
        "ready_at": ready_at,
        "pickup_deadline": pickup_deadline,
        "picked_up_at": picked_up_at,
    }
    if created_at is not None:
        order_values["created_at"] = created_at
    order = Order(**order_values)
    db.add(order)
    await db.flush()

    for item, product_name, quantity in lines:
        db.add(
            OrderItem(
                order_id=order.id,
                harvest_list_item_id=item.id,
                product_name=product_name,
                unit=item.unit,
                quantity=quantity,
                unit_price=item.price,
                line_total=item.price * quantity,
            )
        )
        item.quantity_available = max(0, item.quantity_available - quantity)
    return order


async def _delete_demo_order(db: AsyncSession, *, order_id: int) -> None:
    """Remove a demo order and restore its ordered quantities to the list items."""
    lines = (
        await db.execute(
            select(OrderItem.harvest_list_item_id, OrderItem.quantity).where(
                OrderItem.order_id == order_id
            )
        )
    ).all()
    for item_id, quantity in lines:
        await db.execute(
            update(HarvestListItem)
            .where(HarvestListItem.id == item_id)
            .values(quantity_available=HarvestListItem.quantity_available + quantity)
            .execution_options(synchronize_session=False)
        )
    await db.execute(delete(Notification).where(Notification.order_id == order_id))
    await db.execute(delete(DeliveryCode).where(DeliveryCode.order_id == order_id))
    await db.execute(delete(OrderItem).where(OrderItem.order_id == order_id))
    await db.execute(delete(Order).where(Order.id == order_id))


async def _create_active_demo_code(
    db: AsyncSession,
    *,
    order_id: int,
    expires_at: datetime,
    created_at: datetime | None = None,
) -> str:
    for _ in range(10):
        code = generate_delivery_code()
        code_hash = hash_delivery_code(code)
        existing = await db.scalar(
            select(DeliveryCode.id).where(
                DeliveryCode.code_hash == code_hash,
                DeliveryCode.used_at.is_(None),
            )
        )
        if existing is None:
            values: dict = {
                "order_id": order_id,
                "code_hash": code_hash,
                "expires_at": expires_at,
            }
            if created_at is not None:
                values["created_at"] = created_at
            db.add(DeliveryCode(**values))
            return code
    raise RuntimeError("Could not generate a unique demo delivery code.")


async def _ensure_demo_items(
    db: AsyncSession, *, harvest_list: HarvestList
) -> dict[str, HarvestListItem]:
    items_by_name: dict[str, HarvestListItem] = {}
    for name, unit, price, quantity in DEMO_CATALOG:
        product = await _ensure_catalog_product(db, name=name, unit=unit)
        items_by_name[name] = await _ensure_harvest_item(
            db,
            harvest_list=harvest_list,
            product=product,
            unit=unit,
            price=price,
            quantity=quantity,
        )
    return items_by_name


async def seed_demo(db: AsyncSession, *, password: str) -> DemoSeedSummary:
    """Create or refresh the demo accounts, group, catalog, harvest list and sample orders."""
    users_by_email: dict[str, User] = {}
    for email, display_name, _role in DEMO_ACCOUNTS:
        users_by_email[email] = await _ensure_user(
            db,
            email=email,
            display_name=display_name,
            password=password,
        )

    manager = users_by_email[DEMO_ACCOUNTS[0][0]]

    group = await db.scalar(
        select(Group)
        .where(Group.name == DEMO_GROUP_NAME, Group.created_by_user_id == manager.id)
        .order_by(Group.id)
    )
    if group is None:
        group = Group(
            name=DEMO_GROUP_NAME,
            pickup_point=DEMO_PICKUP_POINT,
            pickup_window_days=DEMO_PICKUP_WINDOW_DAYS,
            invite_code=generate_invite_code(),
            created_by_user_id=manager.id,
        )
        group.pickup_days = [GroupPickupDay(weekday=day) for day in DEMO_PICKUP_DAYS]
        db.add(group)
        await db.flush()

    memberships_by_email: dict[str, Membership] = {}
    for email, _display_name, role in DEMO_ACCOUNTS:
        memberships_by_email[email] = await _ensure_membership(
            db,
            user=users_by_email[email],
            group=group,
            role=role,
        )

    producer_membership = memberships_by_email[DEMO_ACCOUNTS[1][0]]
    consumer1 = memberships_by_email[DEMO_ACCOUNTS[2][0]]
    consumer2 = memberships_by_email[DEMO_ACCOUNTS[3][0]]
    consumer3 = memberships_by_email[DEMO_ACCOUNTS[4][0]]
    consumer1_user = users_by_email[DEMO_ACCOUNTS[2][0]]
    consumer2_user = users_by_email[DEMO_ACCOUNTS[3][0]]
    consumer3_user = users_by_email[DEMO_ACCOUNTS[4][0]]
    now = datetime.now(UTC)

    # Bu haftanın açık listesi; eski demo verisindeki fazla siparişler temizlenir.
    harvest_list = await db.scalar(
        select(HarvestList)
        .where(
            HarvestList.group_id == group.id,
            HarvestList.producer_membership_id == producer_membership.id,
            HarvestList.status == LIST_STATUS_PUBLISHED,
            HarvestList.order_deadline > now,
        )
        .order_by(HarvestList.id.desc())
    )
    if harvest_list is None:
        harvest_list = HarvestList(
            group_id=group.id,
            producer_membership_id=producer_membership.id,
            order_deadline=now + DEMO_OPEN_DEADLINE_OFFSET,
            status=LIST_STATUS_PUBLISHED,
            created_at=now - DEMO_OPEN_CREATED_AT_OFFSET,
        )
        db.add(harvest_list)
        await db.flush()

    items_by_name = await _ensure_demo_items(db, harvest_list=harvest_list)

    demo_orders_created = 0
    extra_order_ids = list(
        await db.scalars(
            select(Order.id).where(
                Order.harvest_list_id == harvest_list.id,
                Order.status.not_in((ORDER_STATUS_PENDING_PAYMENT, ORDER_STATUS_PAID)),
            )
        )
    )
    for order_id in extra_order_ids:
        await _delete_demo_order(db, order_id=order_id)

    existing_order = await db.scalar(
        select(Order.id).where(Order.harvest_list_id == harvest_list.id).limit(1)
    )
    if existing_order is None:
        open_order_created_at = now - DEMO_OPEN_ORDER_CREATED_AT_OFFSET
        await _create_demo_order(
            db,
            harvest_list=harvest_list,
            membership=consumer1,
            lines=[(items_by_name["Domates"], "Domates", 1)],
            status=ORDER_STATUS_PENDING_PAYMENT,
            payment_status=PAYMENT_STATUS_UNPAID,
            created_at=open_order_created_at,
        )
        await _create_demo_order(
            db,
            harvest_list=harvest_list,
            membership=consumer2,
            lines=[
                (items_by_name["Domates"], "Domates", 2),
                (items_by_name["Salatalık"], "Salatalık", 1),
            ],
            status=ORDER_STATUS_PAID,
            payment_status=PAYMENT_STATUS_PAID,
            created_at=open_order_created_at,
        )
        demo_orders_created += 2

    # Geçen haftanın kapanmış listesi.
    last_week_list = await db.scalar(
        select(HarvestList)
        .where(
            HarvestList.group_id == group.id,
            HarvestList.producer_membership_id == producer_membership.id,
            HarvestList.status == LIST_STATUS_PUBLISHED,
            HarvestList.order_deadline <= now - timedelta(days=8),
        )
        .order_by(HarvestList.id.desc())
    )
    if last_week_list is None:
        last_week_list = HarvestList(
            group_id=group.id,
            producer_membership_id=producer_membership.id,
            order_deadline=now - DEMO_LAST_WEEK_DEADLINE_OFFSET,
            status=LIST_STATUS_PUBLISHED,
            created_at=now - DEMO_LAST_WEEK_CREATED_AT_OFFSET,
        )
        db.add(last_week_list)
        await db.flush()

    last_week_items = await _ensure_demo_items(db, harvest_list=last_week_list)
    existing_last_week_order = await db.scalar(
        select(Order.id).where(Order.harvest_list_id == last_week_list.id).limit(1)
    )
    if existing_last_week_order is None:
        last_week_order_created_at = now - DEMO_LAST_WEEK_ORDER_CREATED_AT_OFFSET
        old_ready_at = now - timedelta(days=8)
        old_pickup_deadline = old_ready_at + timedelta(days=DEMO_PICKUP_WINDOW_DAYS)

        # Demo Tüketici 2: almaya gelmedi (Alınmadı), kodu süresi dolunca temizlenmiş.
        uncollected_order = await _create_demo_order(
            db,
            harvest_list=last_week_list,
            membership=consumer2,
            lines=[(last_week_items["Salatalık"], "Salatalık", 1)],
            status=ORDER_STATUS_READY_FOR_PICKUP,
            payment_status=PAYMENT_STATUS_PAID,
            created_at=last_week_order_created_at,
            ready_at=old_ready_at,
            pickup_deadline=old_pickup_deadline,
        )
        await _create_active_demo_code(
            db,
            order_id=uncollected_order.id,
            expires_at=old_pickup_deadline,
            created_at=old_ready_at,
        )
        db.add(
            Notification(
                user_id=consumer2_user.id,
                order_id=uncollected_order.id,
                delivery_code=None,
                created_at=old_ready_at,
            )
        )

        # Demo Tüketici 1: teslim aldı (toplandı), kodu kullanıldı ve temizlendi.
        picked_up_at = now - timedelta(days=2)
        collected_order = await _create_demo_order(
            db,
            harvest_list=last_week_list,
            membership=consumer1,
            lines=[(last_week_items["Domates"], "Domates", 1)],
            status=ORDER_STATUS_PICKED_UP,
            payment_status=PAYMENT_STATUS_PAID,
            created_at=last_week_order_created_at,
            ready_at=old_ready_at,
            pickup_deadline=old_pickup_deadline,
            picked_up_at=picked_up_at,
        )
        collected_code = generate_delivery_code()
        db.add(
            DeliveryCode(
                order_id=collected_order.id,
                code_hash=hash_delivery_code(collected_code),
                expires_at=old_pickup_deadline,
                used_at=picked_up_at,
                created_at=old_ready_at,
            )
        )
        db.add(
            Notification(
                user_id=consumer1_user.id,
                order_id=collected_order.id,
                delivery_code=None,
                created_at=old_ready_at,
                read_at=picked_up_at,
            )
        )

        # Demo Tüketici 3: teslimata hazır, kodu hâlâ okunabilir.
        ready_at = now - timedelta(hours=2)
        ready_deadline = ready_at + timedelta(days=DEMO_PICKUP_WINDOW_DAYS)
        ready_order = await _create_demo_order(
            db,
            harvest_list=last_week_list,
            membership=consumer3,
            lines=[(last_week_items["Marul"], "Marul", 1)],
            status=ORDER_STATUS_READY_FOR_PICKUP,
            payment_status=PAYMENT_STATUS_PAID,
            created_at=last_week_order_created_at,
            ready_at=ready_at,
            pickup_deadline=ready_deadline,
        )
        ready_code = await _create_active_demo_code(
            db,
            order_id=ready_order.id,
            expires_at=ready_deadline,
            created_at=ready_at,
        )
        db.add(
            Notification(
                user_id=consumer3_user.id,
                order_id=ready_order.id,
                delivery_code=ready_code,
                created_at=ready_at,
            )
        )
        demo_orders_created += 3

    await db.commit()
    return DemoSeedSummary(
        group_id=group.id,
        invite_code=group.invite_code,
        harvest_list_id=harvest_list.id,
        last_week_harvest_list_id=last_week_list.id,
        producer_membership_id=producer_membership.id,
        demo_orders_created=demo_orders_created,
        accounts=DEMO_ACCOUNTS,
    )


async def seed_bulk(
    db: AsyncSession,
    *,
    group_id: int,
    producer_membership_id: int,
    list_count: int = 100,
    orders_per_list: int = 10,
) -> tuple[int, int]:
    """Add bulk harvest lists and paid orders for the NFR-5.1.3 performance scenario."""
    existing_lists = await db.scalar(
        select(func.count(HarvestList.id)).where(
            HarvestList.group_id == group_id,
            HarvestList.producer_membership_id == producer_membership_id,
        )
    )
    if (existing_lists or 0) >= list_count:
        return 0, 0

    product = await _ensure_catalog_product(db, name="Domates", unit="kg")
    consumer_memberships = (
        await db.scalars(
            select(Membership)
            .where(
                Membership.group_id == group_id,
                Membership.role == ROLE_CONSUMER,
                Membership.status == STATUS_ACTIVE,
            )
            .order_by(Membership.id)
        )
    ).all()
    if not consumer_memberships:
        raise RuntimeError("Bulk seed requires at least one active consumer membership.")

    created_lists = 0
    created_orders = 0
    deadline = datetime.now(UTC) + timedelta(days=7)
    price = Decimal("25.00")
    for _ in range(list_count):
        harvest_list = HarvestList(
            group_id=group_id,
            producer_membership_id=producer_membership_id,
            order_deadline=deadline,
            status=LIST_STATUS_PUBLISHED,
        )
        db.add(harvest_list)
        await db.flush()
        created_lists += 1

        item = HarvestListItem(
            harvest_list_id=harvest_list.id,
            product_id=product.id,
            unit="kg",
            price=price,
            quantity_available=1000,
        )
        db.add(item)
        await db.flush()

        for index in range(orders_per_list):
            membership = consumer_memberships[index % len(consumer_memberships)]
            order = Order(
                harvest_list_id=harvest_list.id,
                consumer_membership_id=membership.id,
                status="paid",
                payment_status="paid",
                total_amount=price,
            )
            db.add(order)
            await db.flush()
            db.add(
                OrderItem(
                    order_id=order.id,
                    harvest_list_item_id=item.id,
                    product_name=product.name,
                    unit=product.unit,
                    quantity=1,
                    unit_price=price,
                    line_total=price,
                )
            )
            created_orders += 1

    await db.commit()
    return created_lists, created_orders


async def _main() -> int:
    parser = argparse.ArgumentParser(description="Create demo data for Tarladan Teslim.")
    parser.add_argument(
        "--bulk",
        action="store_true",
        help="Also create 100 harvest lists and 1,000 paid orders (NFR-5.1.3).",
    )
    args = parser.parse_args()

    password = os.environ.get(DEMO_PASSWORD_ENV, "").strip()
    if not password:
        print(
            f"{DEMO_PASSWORD_ENV} is required. Example: "
            f"{DEMO_PASSWORD_ENV}='GucluParola123!' make demo-seed",
            file=sys.stderr,
        )
        return 2
    errors = password_policy_errors(password)
    if errors:
        print(f"{DEMO_PASSWORD_ENV} is not valid: {' '.join(errors)}", file=sys.stderr)
        return 2

    async with SessionLocal() as db:
        summary = await seed_demo(db, password=password)
        bulk_lists = bulk_orders = 0
        if args.bulk:
            bulk_lists, bulk_orders = await seed_bulk(
                db,
                group_id=summary.group_id,
                producer_membership_id=summary.producer_membership_id,
            )

    print("Demo data ready.")
    print(f"Group: {DEMO_GROUP_NAME} (id={summary.group_id})")
    print(f"Invite link: /join/{summary.invite_code}")
    print(f"Open harvest list: /harvest-lists/{summary.harvest_list_id}")
    print(f"Last week's closed harvest list: /harvest-lists/{summary.last_week_harvest_list_id}")
    if summary.demo_orders_created:
        print(f"Sample orders: {summary.demo_orders_created} created")
    else:
        print("Sample orders: already present")
    print("Accounts:")
    for email, display_name, role in summary.accounts:
        print(f"  - {role:8} {email} ({display_name})")
    if args.bulk:
        print(f"Bulk data: {bulk_lists} harvest lists, {bulk_orders} paid orders created.")
    print(f"Password: the {DEMO_PASSWORD_ENV} value")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
