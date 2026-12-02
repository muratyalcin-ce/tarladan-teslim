import asyncio

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models.memberships import Membership
from tests.factories import create_group, create_membership, create_user


async def test_create_membership(db_session):
    user = await create_user(db_session)
    group = await create_group(db_session, creator=user)

    membership = await create_membership(
        db_session,
        user=user,
        group=group,
        role="manager",
        status="active",
    )

    assert membership.id is not None
    assert membership.user_id == user.id
    assert membership.group_id == group.id
    assert membership.role == "manager"
    assert membership.status == "active"
    assert membership.created_at is not None
    assert membership.updated_at is not None


async def test_membership_is_unique_per_user_and_group(db_session):
    user = await create_user(db_session)
    group = await create_group(db_session, creator=user)
    await create_membership(db_session, user=user, group=group)

    with pytest.raises(IntegrityError):
        await create_membership(db_session, user=user, group=group)
    await db_session.rollback()


@pytest.mark.parametrize("role", ["owner", ""])
async def test_membership_role_must_be_valid(db_session, role):
    user = await create_user(db_session)
    group = await create_group(db_session, creator=user)

    with pytest.raises(IntegrityError):
        await create_membership(db_session, user=user, group=group, role=role)
    await db_session.rollback()


@pytest.mark.parametrize("status", ["unknown", ""])
async def test_membership_status_must_be_valid(db_session, status):
    user = await create_user(db_session)
    group = await create_group(db_session, creator=user)

    with pytest.raises(IntegrityError):
        await create_membership(db_session, user=user, group=group, status=status)
    await db_session.rollback()


async def test_deleting_group_cascades_memberships(db_session):
    creator = await create_user(db_session)
    group = await create_group(db_session, creator=creator)
    member = await create_user(db_session, email="uye@example.com")
    await create_membership(db_session, user=member, group=group)

    await db_session.delete(group)
    await db_session.commit()

    remaining = await db_session.scalar(select(func.count()).select_from(Membership))
    assert remaining == 0


async def test_deleting_user_cascades_memberships(db_session):
    creator = await create_user(db_session)
    group = await create_group(db_session, creator=creator)
    member = await create_user(db_session, email="uye@example.com")
    await create_membership(db_session, user=member, group=group)

    await db_session.delete(member)
    await db_session.commit()

    remaining = await db_session.scalar(select(func.count()).select_from(Membership))
    assert remaining == 0


async def test_membership_updated_at_changes_on_update(db_session):
    user = await create_user(db_session)
    group = await create_group(db_session, creator=user)
    membership = await create_membership(
        db_session,
        user=user,
        group=group,
        status="pending",
    )
    previous_updated_at = membership.updated_at

    await asyncio.sleep(0.01)
    membership.status = "active"
    await db_session.commit()
    await db_session.refresh(membership)

    assert membership.updated_at > previous_updated_at
