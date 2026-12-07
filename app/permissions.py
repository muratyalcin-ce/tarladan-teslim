from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.errors import FORBIDDEN_MESSAGE, NOT_FOUND_MESSAGE
from app.models.groups import Group
from app.models.harvest_lists import HarvestList
from app.models.memberships import Membership
from app.models.users import User
from app.security import build_login_redirect_url
from app.session import get_current_user

ROLE_MANAGER = "manager"
ROLE_PRODUCER = "producer"
ROLE_CONSUMER = "consumer"

STATUS_ACTIVE = "active"
STATUS_PENDING = "pending"
STATUS_REJECTED = "rejected"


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
