"""Create repeatable demo data for local demos, screenshots and pilot practice.

The script is idempotent: existing demo users, memberships, group, catalog
products and open harvest list are reused. The password is read from
``DEMO_PASSWORD`` so no credential is stored in the repository.

Run through ``make demo-seed`` (or ``uv run python scripts/seed_demo.py`` with
``DATABASE_URL`` pointing at the target database and ``DEMO_PASSWORD`` set).
"""

import asyncio
import os
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SessionLocal
from app.models.catalog_products import CatalogProduct
from app.models.group_pickup_days import GroupPickupDay
from app.models.groups import Group
from app.models.harvest_list_items import HarvestListItem
from app.models.harvest_lists import HarvestList
from app.models.memberships import Membership
from app.models.users import User
from app.permissions import (
    LIST_STATUS_PUBLISHED,
    ROLE_CONSUMER,
    ROLE_MANAGER,
    ROLE_PRODUCER,
    STATUS_ACTIVE,
)
from app.security import hash_password, normalize_email, password_policy_errors, verify_password
from app.services.groups import generate_invite_code

DEMO_PASSWORD_ENV = "DEMO_PASSWORD"
DEMO_GROUP_NAME = "Demo Yerel Gıda Grubu"
DEMO_PICKUP_POINT = "Demo Teslim Noktası"
DEMO_PICKUP_DAYS = (1, 4)
DEMO_PICKUP_WINDOW_DAYS = 7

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


async def seed_demo(db: AsyncSession, *, password: str) -> DemoSeedSummary:
    """Create or refresh the demo accounts, group, catalog and open harvest list."""
    users: dict[str, User] = {}
    for email, display_name, role in DEMO_ACCOUNTS:
        users[role if role != ROLE_CONSUMER else email] = await _ensure_user(
            db,
            email=email,
            display_name=display_name,
            password=password,
        )

    manager = users[ROLE_MANAGER]
    producer = users[ROLE_PRODUCER]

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

    for email, _, role in DEMO_ACCOUNTS:
        key = role if role in (ROLE_MANAGER, ROLE_PRODUCER) else email
        await _ensure_membership(db, user=users[key], group=group, role=role)

    producer_membership = await db.scalar(
        select(Membership).where(
            Membership.user_id == producer.id,
            Membership.group_id == group.id,
        )
    )
    assert producer_membership is not None

    now = datetime.now(UTC)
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
            order_deadline=now + timedelta(days=7),
            status=LIST_STATUS_PUBLISHED,
        )
        db.add(harvest_list)
        await db.flush()

    for name, unit, price, quantity in DEMO_CATALOG:
        product = await _ensure_catalog_product(db, name=name, unit=unit)
        item = await db.scalar(
            select(HarvestListItem).where(
                HarvestListItem.harvest_list_id == harvest_list.id,
                HarvestListItem.product_id == product.id,
            )
        )
        if item is None:
            db.add(
                HarvestListItem(
                    harvest_list_id=harvest_list.id,
                    product_id=product.id,
                    unit=unit,
                    price=price,
                    quantity_available=quantity,
                )
            )

    await db.commit()
    return DemoSeedSummary(
        group_id=group.id,
        invite_code=group.invite_code,
        harvest_list_id=harvest_list.id,
        accounts=DEMO_ACCOUNTS,
    )


async def _main() -> int:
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

    print("Demo data ready.")
    print(f"Group: {DEMO_GROUP_NAME} (id={summary.group_id})")
    print(f"Invite link: /join/{summary.invite_code}")
    print(f"Open harvest list: /harvest-lists/{summary.harvest_list_id}")
    print("Accounts:")
    for email, display_name, role in summary.accounts:
        print(f"  - {role:8} {email} ({display_name})")
    print(f"Password: the {DEMO_PASSWORD_ENV} value")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
