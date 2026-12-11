from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.csrf import validate_csrf
from app.db import get_session
from app.errors import CSRF_ERROR_MESSAGE, NO_STORE_HEADERS
from app.models.users import User
from app.permissions import require_notification_owner, require_user
from app.services.notifications import (
    NO_NOTIFICATIONS_MESSAGE,
    clear_expired_codes,
    list_user_notifications,
    mark_read,
)
from app.templating import render

router = APIRouter()


@router.get("/notifications", response_class=HTMLResponse)
async def notifications_page(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
):
    """The user's own notifications, newest first (FR-4.8.16, FR-4.8.23, FR-4.8.26).

    The page carries delivery codes, so it must not be cached (NFR-5.2.2).
    """
    user_id = current_user.id
    # Read-time write after the permission check, before the page data (FR-4.9.20).
    await clear_expired_codes(db, user_id=user_id)
    return render(
        request,
        "notifications/index.html",
        {
            "notifications": await list_user_notifications(db, user_id=user_id),
            "empty_message": NO_NOTIFICATIONS_MESSAGE,
        },
        headers=NO_STORE_HEADERS,
    )


@router.post("/notifications/{notification_id}/read", response_class=HTMLResponse)
async def notification_read_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
    notification_id: Annotated[int, Depends(require_notification_owner)],
    csrf_token: Annotated[str, Form()] = "",
):
    """Mark the user's own notification as read (FR-4.8.24).

    Order after the dependencies (login, 404, 403): CSRF 403 → read → 303.
    """
    if not validate_csrf(request, csrf_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=CSRF_ERROR_MESSAGE,
        )
    await mark_read(db, notification_id=notification_id, user_id=current_user.id)
    return RedirectResponse(url="/notifications", status_code=status.HTTP_303_SEE_OTHER)
