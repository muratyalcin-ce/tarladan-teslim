from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.csrf import validate_csrf
from app.db import get_session
from app.models.groups import Group
from app.models.users import User
from app.permissions import STATUS_ACTIVE, build_login_url_for_request, require_user
from app.services.memberships import (
    INVALID_INVITE_MESSAGE,
    JOIN_ROLE_OPTIONS,
    JOINABLE_ROLES,
    UNEXPECTED_ERROR_MESSAGE,
    format_pickup_day_labels,
    get_group_by_invite_code,
    get_membership_for_user,
    get_role_label,
    join_group_by_invite,
)
from app.session import get_current_user
from app.templating import render

router = APIRouter()

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
CSRF_ERROR_MESSAGE = "Güvenlik doğrulaması başarısız oldu. Lütfen tekrar deneyin."


def _group_context(group: Group) -> dict[str, object]:
    """Snapshot plain group fields so template rendering never depends on ORM expiration."""
    return {
        "group_id": group.id,
        "group_name": group.name,
        "pickup_point": group.pickup_point,
        "pickup_window_days": group.pickup_window_days,
        "pickup_day_labels": format_pickup_day_labels(group),
        "invite_code": group.invite_code,
        "role_options": JOIN_ROLE_OPTIONS,
    }


@router.get("/join/{invite_code}", response_class=HTMLResponse)
async def join_group_page(
    request: Request,
    invite_code: str,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User | None, Depends(get_current_user)],
):
    """Redirect anonymous users to login; show join form or existing membership status."""
    if current_user is None:
        return RedirectResponse(
            url=build_login_url_for_request(request),
            status_code=status.HTTP_303_SEE_OTHER,
        )

    group = await get_group_by_invite_code(db, invite_code=invite_code)
    if group is None:
        return render(
            request,
            "groups/join.html",
            {
                "invite_invalid": True,
                "error": INVALID_INVITE_MESSAGE,
            },
            status_code=status.HTTP_404_NOT_FOUND,
            headers=NO_STORE_HEADERS,
        )

    membership = await get_membership_for_user(
        db,
        user_id=current_user.id,
        group_id=group.id,
    )
    if membership is not None and membership.status == STATUS_ACTIVE:
        return RedirectResponse(
            url=f"/groups/{group.id}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    return render(
        request,
        "groups/join.html",
        {
            **_group_context(group),
            "membership_status": membership.status if membership is not None else None,
            "membership_role_label": (
                get_role_label(membership.role) if membership is not None else None
            ),
            "selected_role": "",
        },
        headers=NO_STORE_HEADERS,
    )


@router.post("/join/{invite_code}", response_class=HTMLResponse)
async def join_group_submit(
    request: Request,
    invite_code: str,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
    role: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
):
    """Validate CSRF and role, then join as active consumer or pending producer (K-006)."""
    cleaned_role = role.strip()
    preserved_role = cleaned_role if cleaned_role in JOINABLE_ROLES else ""

    if not validate_csrf(request, csrf_token):
        group = await get_group_by_invite_code(db, invite_code=invite_code)
        context: dict[str, object] = {"error": CSRF_ERROR_MESSAGE}
        if group is None:
            context["invite_invalid"] = True
        else:
            context.update(_group_context(group))
            context["selected_role"] = preserved_role
        return render(
            request,
            "groups/join.html",
            context,
            status_code=status.HTTP_403_FORBIDDEN,
            headers=NO_STORE_HEADERS,
        )

    group = await get_group_by_invite_code(db, invite_code=invite_code)
    if group is None:
        return render(
            request,
            "groups/join.html",
            {
                "invite_invalid": True,
                "error": INVALID_INVITE_MESSAGE,
            },
            status_code=status.HTTP_404_NOT_FOUND,
            headers=NO_STORE_HEADERS,
        )

    group_id = group.id
    canonical_invite_code = group.invite_code
    base_context = {
        **_group_context(group),
        "selected_role": preserved_role,
    }

    result = await join_group_by_invite(
        db,
        user_id=current_user.id,
        group_id=group_id,
        role=role,
    )

    if result.field_errors:
        summary_error = next(iter(result.field_errors.values()))
        return render(
            request,
            "groups/join.html",
            {
                **base_context,
                "error": summary_error,
                "field_errors": result.field_errors,
            },
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            headers=NO_STORE_HEADERS,
        )

    if result.is_conflict:
        existing = result.existing_membership
        return render(
            request,
            "groups/join.html",
            {
                **base_context,
                "error": result.conflict_message,
                "membership_status": existing.status if existing is not None else None,
                "membership_role_label": (
                    get_role_label(existing.role) if existing is not None else None
                ),
            },
            status_code=status.HTTP_409_CONFLICT,
            headers=NO_STORE_HEADERS,
        )

    if not result.is_success or result.membership is None:
        return render(
            request,
            "groups/join.html",
            {
                **base_context,
                "messages": [
                    {
                        "category": "error",
                        "text": result.error or UNEXPECTED_ERROR_MESSAGE,
                    }
                ],
            },
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            headers=NO_STORE_HEADERS,
        )

    if result.membership.status == STATUS_ACTIVE:
        return RedirectResponse(
            url=f"/groups/{group_id}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    return RedirectResponse(
        url=f"/join/{canonical_invite_code}",
        status_code=status.HTTP_303_SEE_OTHER,
    )
