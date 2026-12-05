from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.errors import FORBIDDEN_MESSAGE, NOT_FOUND_MESSAGE
from app.models.groups import Group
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
