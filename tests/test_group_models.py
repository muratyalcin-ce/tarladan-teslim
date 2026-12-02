import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models.group_pickup_days import GroupPickupDay
from app.models.groups import Group
from tests.factories import create_group, create_user


async def test_create_group_with_pickup_days(db_session):
    creator = await create_user(db_session)

    group = await create_group(db_session, creator=creator, weekdays=(1, 4))

    assert group.id is not None
    assert group.name == "Örnek Grup"
    assert group.pickup_point == "Kızılay"
    assert group.pickup_window_days == 7
    assert group.invite_code.startswith("davet-")
    assert group.created_by_user_id == creator.id
    assert group.created_at is not None
    assert [day.weekday for day in group.pickup_days] == [1, 4]


@pytest.mark.parametrize("pickup_window_days", [0, 8])
async def test_pickup_window_days_must_be_between_1_and_7(db_session, pickup_window_days):
    creator = await create_user(db_session)

    with pytest.raises(IntegrityError):
        await create_group(
            db_session,
            creator=creator,
            pickup_window_days=pickup_window_days,
        )
    await db_session.rollback()


@pytest.mark.parametrize("weekday", [0, 8])
async def test_pickup_weekday_must_be_between_1_and_7(db_session, weekday):
    creator = await create_user(db_session)

    with pytest.raises(IntegrityError):
        await create_group(db_session, creator=creator, weekdays=(weekday,))
    await db_session.rollback()


async def test_invite_code_is_unique(db_session):
    creator = await create_user(db_session)
    await create_group(db_session, creator=creator, invite_code="ayni-kod")

    with pytest.raises(IntegrityError):
        await create_group(db_session, creator=creator, invite_code="ayni-kod")
    await db_session.rollback()


async def test_pickup_day_is_unique_per_group(db_session):
    creator = await create_user(db_session)

    with pytest.raises(IntegrityError):
        await create_group(db_session, creator=creator, weekdays=(1, 1))
    await db_session.rollback()


async def test_deleting_group_cascades_pickup_days(db_session):
    creator = await create_user(db_session)
    group = await create_group(db_session, creator=creator, weekdays=(1, 4))
    group_id = group.id

    await db_session.delete(group)
    await db_session.commit()

    remaining = await db_session.scalar(
        select(func.count()).select_from(GroupPickupDay).where(GroupPickupDay.group_id == group_id)
    )
    assert remaining == 0


async def test_creator_must_exist(db_session):
    group = Group(
        name="Grup",
        pickup_point="Nokta",
        pickup_window_days=7,
        invite_code="kod",
        created_by_user_id=999_999,
    )
    db_session.add(group)

    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_creator_with_group_cannot_be_deleted(db_session):
    creator = await create_user(db_session)
    await create_group(db_session, creator=creator)

    with pytest.raises(IntegrityError):
        await db_session.delete(creator)
        await db_session.commit()
    await db_session.rollback()


async def test_group_requires_name(db_session):
    creator = await create_user(db_session)
    group = Group(
        name=None,
        pickup_point="Nokta",
        pickup_window_days=7,
        invite_code="kod",
        created_by_user_id=creator.id,
    )
    db_session.add(group)

    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_group_requires_pickup_point(db_session):
    creator = await create_user(db_session)
    group = Group(
        name="Grup",
        pickup_point=None,
        pickup_window_days=7,
        invite_code="kod",
        created_by_user_id=creator.id,
    )
    db_session.add(group)

    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()
