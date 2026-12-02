from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.group_pickup_days import GroupPickupDay
from app.models.groups import Group
from app.models.memberships import Membership
from app.models.users import User
from app.security import hash_password, normalize_email


async def create_user(
    session: AsyncSession,
    *,
    email: str = "ornek@example.com",
    display_name: str = "Örnek Kullanıcı",
    password: str = "GucluParola123!",
    is_active: bool = True,
    failed_login_count: int = 0,
    locked_until: datetime | None = None,
    kvkk_accepted_at: datetime | None = None,
) -> User:
    """Create and persist a test user with an Argon2-hashed password."""
    user = User(
        email=normalize_email(email),
        display_name=display_name,
        password_hash=hash_password(password),
        is_active=is_active,
        failed_login_count=failed_login_count,
        locked_until=locked_until,
        kvkk_accepted_at=kvkk_accepted_at or datetime.now(UTC),
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


async def create_group(
    session: AsyncSession,
    *,
    creator: User,
    name: str = "Örnek Grup",
    pickup_point: str = "Kızılay",
    pickup_window_days: int = 7,
    invite_code: str | None = None,
    weekdays: tuple[int, ...] = (1, 4),
) -> Group:
    """Create and persist a test group with its pickup days."""
    group = Group(
        name=name,
        pickup_point=pickup_point,
        pickup_window_days=pickup_window_days,
        invite_code=invite_code or f"davet-{uuid4().hex[:12]}",
        created_by_user_id=creator.id,
    )
    group.pickup_days = [GroupPickupDay(weekday=weekday) for weekday in weekdays]
    session.add(group)
    await session.commit()

    result = await session.execute(
        select(Group).options(selectinload(Group.pickup_days)).where(Group.id == group.id)
    )
    return result.scalar_one()


async def create_membership(
    session: AsyncSession,
    *,
    user: User,
    group: Group,
    role: str = "consumer",
    status: str = "active",
) -> Membership:
    """Create and persist a test group membership."""
    membership = Membership(
        user_id=user.id,
        group_id=group.id,
        role=role,
        status=status,
    )
    session.add(membership)
    await session.commit()
    await session.refresh(membership)
    return membership
