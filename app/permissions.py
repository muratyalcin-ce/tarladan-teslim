from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.errors import FORBIDDEN_MESSAGE, NOT_FOUND_MESSAGE
from app.models.groups import Group
from app.models.harvest_lists import HarvestList
from app.models.memberships import Membership
from app.models.notifications import Notification
from app.models.orders import Order
from app.models.users import User
from app.security import build_login_redirect_url
from app.session import get_current_user

ROLE_MANAGER = "manager"
ROLE_PRODUCER = "producer"
ROLE_CONSUMER = "consumer"

STATUS_ACTIVE = "active"
STATUS_PENDING = "pending"
STATUS_REJECTED = "rejected"

# Harvest list status values (same values as app.services.harvest_lists.STATUS_*).
LIST_STATUS_DRAFT = "draft"
LIST_STATUS_PUBLISHED = "published"


async def get_active_membership(
    db: AsyncSession,
    *,
    user_id: int,
    group_id: int,
) -> Membership | None:
    """Return the user's active membership for a group, or None."""
    result = await db.execute(
        select(Membership).where(
            Membership.user_id == user_id,
            Membership.group_id == group_id,
            Membership.status == STATUS_ACTIVE,
        )
    )
    return result.scalar_one_or_none()


async def is_active_member(
    db: AsyncSession,
    *,
    user_id: int,
    group_id: int,
) -> bool:
    """Return True if the user has an active membership in the given group."""
    return await get_active_membership(db, user_id=user_id, group_id=group_id) is not None


async def is_group_manager(
    db: AsyncSession,
    *,
    user_id: int,
    group_id: int,
) -> bool:
    """Return True if the user is an active manager of the given group."""
    membership = await get_active_membership(db, user_id=user_id, group_id=group_id)
    return membership is not None and membership.role == ROLE_MANAGER


def build_login_url_for_request(request: Request) -> str:
    """Build the login redirect URL, preserving the target path for GET requests."""
    if request.method != "GET":
        return "/login"
    target = request.url.path
    if request.url.query:
        target = f"{target}?{request.url.query}"
    return build_login_redirect_url(target)


def require_user(
    request: Request,
    current_user: Annotated[User | None, Depends(get_current_user)],
) -> User:
    """Require an authenticated user or redirect anonymous requests to /login."""
    if current_user is None:
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            headers={"Location": build_login_url_for_request(request)},
        )
    return current_user


async def require_active_member(
    group_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
) -> Membership:
    """Require an active membership in the target group.

    A missing group raises HTTP 404 (FR-4.10.4); an existing group without an
    active membership raises HTTP 403 (FR-4.10.3). Both are read from the
    database on every request (FR-4.10.2).
    """
    group_exists = await db.scalar(select(Group.id).where(Group.id == group_id))
    if group_exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=NOT_FOUND_MESSAGE,
        )

    membership = await get_active_membership(
        db,
        user_id=current_user.id,
        group_id=group_id,
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=FORBIDDEN_MESSAGE,
        )
    return membership


async def require_group_manager(
    membership: Annotated[Membership, Depends(require_active_member)],
) -> Membership:
    """Require the authenticated user to be an active manager of the target group."""
    if membership.role != ROLE_MANAGER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=FORBIDDEN_MESSAGE,
        )
    return membership


async def require_active_producer(
    membership: Annotated[Membership, Depends(require_active_member)],
) -> Membership:
    """Require the authenticated user to be an active producer of the target group.

    Pending or rejected producer memberships are not active, so they get 403
    (FR-4.4.13); approval takes effect on the next request (FR-4.4.12).
    """
    if membership.role != ROLE_PRODUCER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=FORBIDDEN_MESSAGE,
        )
    return membership


async def require_harvest_list_owner(
    list_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
) -> HarvestList:
    """Require the authenticated user to be the producer who owns the harvest list.

    A missing list raises HTTP 404 (FR-4.5.2); any other user, including the
    group manager, consumers and other producers, gets HTTP 403 (FR-4.5.8).
    """
    harvest_list = await db.scalar(select(HarvestList).where(HarvestList.id == list_id))
    if harvest_list is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=NOT_FOUND_MESSAGE,
        )

    membership = await get_active_membership(
        db,
        user_id=current_user.id,
        group_id=harvest_list.group_id,
    )
    if (
        membership is None
        or membership.role != ROLE_PRODUCER
        or membership.id != harvest_list.producer_membership_id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=FORBIDDEN_MESSAGE,
        )
    return harvest_list


def _request_now() -> datetime:
    """Return the request time from the harvest list service.

    Imported here, not at module level: the services import this module, and tests
    patch app.services.harvest_lists.utc_now, which this call must follow.
    """
    from app.services import harvest_lists as harvest_service

    return harvest_service.utc_now()


def is_harvest_list_closed(*, status: str, order_deadline: datetime, now: datetime) -> bool:
    """Return True if a published list's deadline has passed.

    "Kapandı" is not stored; it is computed on every read (FR-4.5.25).
    """
    return status == LIST_STATUS_PUBLISHED and order_deadline <= now


def can_view_harvest_list(
    *,
    status: str,
    order_deadline: datetime,
    producer_membership_id: int,
    membership_id: int | None,
    role: str | None,
    has_order: bool,
    now: datetime,
) -> bool:
    """Single visibility rule for a harvest list.

    membership_id and role describe the user's ACTIVE membership in the list's
    group (None for pending members and outsiders). has_order: the membership
    has any order on this list, whatever its status.

    - Draft: only the owner producer (FR-4.5.8).
    - Published, before the deadline: every active member (FR-4.5.23).
    - Published, after the deadline: the owner producer and consumers who
      ordered from this list (FR-4.5.24).
    """
    if membership_id is None:
        return False
    is_owner = role == ROLE_PRODUCER and membership_id == producer_membership_id
    if status != LIST_STATUS_PUBLISHED:
        return is_owner
    if not is_harvest_list_closed(status=status, order_deadline=order_deadline, now=now):
        return True
    return is_owner or (role == ROLE_CONSUMER and has_order)


@dataclass(frozen=True, slots=True)
class HarvestListAccess:
    """What the current user may see of a harvest list; plain values only, no ORM objects."""

    list_id: int
    group_id: int
    membership_id: int
    role: str
    is_owner: bool
    is_draft: bool
    is_closed: bool


async def require_harvest_list_viewer(
    list_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
) -> HarvestListAccess:
    """Require the user to be allowed to view the harvest list (can_view_harvest_list).

    A missing list raises HTTP 404 (FR-4.5.2); a user the rule rejects gets 403.
    """
    harvest_list = await db.scalar(select(HarvestList).where(HarvestList.id == list_id))
    if harvest_list is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=NOT_FOUND_MESSAGE,
        )

    now = _request_now()
    membership = await get_active_membership(
        db,
        user_id=current_user.id,
        group_id=harvest_list.group_id,
    )
    closed = is_harvest_list_closed(
        status=harvest_list.status,
        order_deadline=harvest_list.order_deadline,
        now=now,
    )
    has_order = False
    if membership is not None and closed and membership.role == ROLE_CONSUMER:
        has_order = (
            await db.scalar(
                select(Order.id)
                .where(
                    Order.harvest_list_id == harvest_list.id,
                    Order.consumer_membership_id == membership.id,
                )
                .limit(1)
            )
            is not None
        )

    if membership is None or not can_view_harvest_list(
        status=harvest_list.status,
        order_deadline=harvest_list.order_deadline,
        producer_membership_id=harvest_list.producer_membership_id,
        membership_id=membership.id,
        role=membership.role,
        has_order=has_order,
        now=now,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=FORBIDDEN_MESSAGE,
        )

    return HarvestListAccess(
        list_id=harvest_list.id,
        group_id=harvest_list.group_id,
        membership_id=membership.id,
        role=membership.role,
        is_owner=(
            membership.role == ROLE_PRODUCER
            and membership.id == harvest_list.producer_membership_id
        ),
        is_draft=harvest_list.status != LIST_STATUS_PUBLISHED,
        is_closed=closed,
    )


async def require_order_consumer(
    list_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
) -> HarvestListAccess:
    """Require an active consumer of the list's group on a published list (FR-4.6.1, FR-4.6.2).

    A missing list raises HTTP 404. A user without an active consumer membership,
    or a draft list, gets HTTP 403. The visibility rule is not used here: a
    consumer without an order on a closed list must get 409 (FR-4.6.3), so the
    caller decides on is_closed and shows only the message.
    """
    harvest_list = await db.scalar(select(HarvestList).where(HarvestList.id == list_id))
    if harvest_list is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=NOT_FOUND_MESSAGE,
        )

    membership = await get_active_membership(
        db,
        user_id=current_user.id,
        group_id=harvest_list.group_id,
    )
    if (
        membership is None
        or membership.role != ROLE_CONSUMER
        or harvest_list.status != LIST_STATUS_PUBLISHED
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=FORBIDDEN_MESSAGE,
        )

    return HarvestListAccess(
        list_id=harvest_list.id,
        group_id=harvest_list.group_id,
        membership_id=membership.id,
        role=membership.role,
        is_owner=False,
        is_draft=False,
        is_closed=is_harvest_list_closed(
            status=harvest_list.status,
            order_deadline=harvest_list.order_deadline,
            now=_request_now(),
        ),
    )


async def require_harvest_list_manager(
    list_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
) -> HarvestList:
    """Require an active manager of the list's group on a published, open list.

    A missing list raises HTTP 404 (FR-4.5.2). A non-manager gets 403
    (FR-4.5.32). A draft or closed list is not visible to the manager
    (FR-4.5.8, FR-4.5.24), so it is 403 too and no list data is shown.
    """
    harvest_list = await db.scalar(select(HarvestList).where(HarvestList.id == list_id))
    if harvest_list is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=NOT_FOUND_MESSAGE,
        )

    membership = await get_active_membership(
        db,
        user_id=current_user.id,
        group_id=harvest_list.group_id,
    )
    if (
        membership is None
        or membership.role != ROLE_MANAGER
        or harvest_list.status != LIST_STATUS_PUBLISHED
        or is_harvest_list_closed(
            status=harvest_list.status,
            order_deadline=harvest_list.order_deadline,
            now=_request_now(),
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=FORBIDDEN_MESSAGE,
        )
    return harvest_list


@dataclass(frozen=True, slots=True)
class OrderAccess:
    """The current user's own order; plain values only, no ORM objects."""

    order_id: int
    harvest_list_id: int
    membership_id: int


async def require_order_owner(
    order_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
) -> OrderAccess:
    """Require the order to belong to the user's active consumer membership.

    A missing order raises HTTP 404 (FR-4.6.2); any other user, including the
    list's producer and the group manager, gets HTTP 403 (FR-4.6.21). The
    membership is read from the database on every request (FR-4.10.2).
    """
    order = (
        await db.execute(
            select(Order.id, Order.harvest_list_id, Order.consumer_membership_id).where(
                Order.id == order_id
            )
        )
    ).one_or_none()
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=NOT_FOUND_MESSAGE,
        )

    owner = await db.scalar(
        select(Membership.id).where(
            Membership.id == order.consumer_membership_id,
            Membership.user_id == current_user.id,
            Membership.role == ROLE_CONSUMER,
            Membership.status == STATUS_ACTIVE,
        )
    )
    if owner is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=FORBIDDEN_MESSAGE,
        )
    return OrderAccess(
        order_id=order.id,
        harvest_list_id=order.harvest_list_id,
        membership_id=order.consumer_membership_id,
    )


@dataclass(frozen=True, slots=True)
class OrderProducerAccess:
    """An order on the current producer's own list; plain values only, no ORM objects."""

    order_id: int
    harvest_list_id: int


async def require_order_producer(
    order_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
) -> OrderProducerAccess:
    """Require the user to be the producer who owns the order's harvest list (FR-4.8.8).

    A missing order raises HTTP 404 (FR-4.8.2). Ownership is decided by
    require_harvest_list_owner, so consumers, other producers and the group
    manager get HTTP 403.
    """
    list_id = await db.scalar(select(Order.harvest_list_id).where(Order.id == order_id))
    if list_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=NOT_FOUND_MESSAGE,
        )
    await require_harvest_list_owner(list_id=list_id, db=db, current_user=current_user)
    return OrderProducerAccess(order_id=order_id, harvest_list_id=list_id)


async def require_notification_owner(
    notification_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
) -> int:
    """Require the notification to belong to the user and return its id (FR-4.8.24).

    A missing notification raises HTTP 404; another user's notification gets HTTP 403.
    """
    owner_id = await db.scalar(
        select(Notification.user_id).where(Notification.id == notification_id)
    )
    if owner_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=NOT_FOUND_MESSAGE,
        )
    if owner_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=FORBIDDEN_MESSAGE,
        )
    return notification_id
