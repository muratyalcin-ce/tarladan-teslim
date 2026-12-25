from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.csrf import validate_csrf
from app.db import get_session
from app.errors import (
    CSRF_ERROR_MESSAGE,
    NO_STORE_HEADERS,
    UNEXPECTED_ERROR_MESSAGE,
)
from app.models.memberships import Membership
from app.models.users import User
from app.permissions import (
    ROLE_CONSUMER,
    ROLE_MANAGER,
    ROLE_PRODUCER,
    build_login_url_for_request,
    require_active_member,
    require_group_manager,
    require_user,
)
from app.routers.orders import run_read_time_cancel
from app.services.dashboard import list_open_lists_for_groups, list_owned_lists_for_producer
from app.services.groups import (
    WEEKDAYS,
    build_invite_path,
    create_group,
    format_pickup_day_labels,
    get_group_with_pickup_days,
    get_role_label,
    list_user_groups,
    parse_preserved_pickup_days,
    update_group_settings,
)
from app.services.orders import NO_UNCOLLECTED_ORDERS_MESSAGE, list_uncollected_orders
from app.session import get_current_user
from app.templating import render

router = APIRouter()

SUMMARY_VALIDATION_ERROR = "Lütfen formdaki hatalı alanları kontrol edip tekrar deneyin."


@router.get("/groups", response_class=HTMLResponse)
async def user_groups_page(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
):
    """List the active groups of the logged-in user."""
    return render(
        request,
        "groups/list.html",
        {"groups": await list_user_groups(db, user_id=current_user.id)},
        headers=NO_STORE_HEADERS,
    )


@router.get("/groups/new", response_class=HTMLResponse)
async def new_group_page(
    request: Request,
    current_user: Annotated[User | None, Depends(get_current_user)],
):
    """Render the group creation form or redirect anonymous users to the login page."""
    if current_user is None:
        return RedirectResponse(
            url=build_login_url_for_request(request),
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return render(
        request,
        "groups/new.html",
        {"weekdays": WEEKDAYS},
        headers=NO_STORE_HEADERS,
    )


@router.post("/groups/new", response_class=HTMLResponse)
async def create_group_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
    name: Annotated[str, Form()] = "",
    pickup_point: Annotated[str, Form()] = "",
    pickup_days: Annotated[list[str] | None, Form()] = None,
    pickup_window_days: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
):
    """Validate CSRF and input, create the group with manager membership, and redirect."""
    preserved = {
        "name_value": name.strip(),
        "pickup_point_value": pickup_point.strip(),
        "pickup_days_value": parse_preserved_pickup_days(pickup_days),
        "pickup_window_days_value": pickup_window_days.strip(),
    }

    if not validate_csrf(request, csrf_token):
        return render(
            request,
            "groups/new.html",
            {
                "weekdays": WEEKDAYS,
                **preserved,
                "error": CSRF_ERROR_MESSAGE,
            },
            status_code=status.HTTP_403_FORBIDDEN,
            headers=NO_STORE_HEADERS,
        )

    result = await create_group(
        db,
        creator_user_id=current_user.id,
        name=name,
        pickup_point=pickup_point,
        pickup_days=pickup_days,
        pickup_window_days=pickup_window_days,
    )

    if result.field_errors:
        summary_error = (
            next(iter(result.field_errors.values()))
            if len(result.field_errors) == 1
            else "Lütfen formdaki hatalı alanları kontrol edip tekrar deneyin."
        )
        return render(
            request,
            "groups/new.html",
            {
                "weekdays": WEEKDAYS,
                **preserved,
                "error": summary_error,
                "field_errors": result.field_errors,
            },
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            headers=NO_STORE_HEADERS,
        )

    if not result.is_success or result.group is None:
        return render(
            request,
            "groups/new.html",
            {
                "weekdays": WEEKDAYS,
                **preserved,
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

    return RedirectResponse(
        url=f"/groups/{result.group.id}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/groups/{group_id}", response_class=HTMLResponse)
async def group_detail_page(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    membership: Annotated[Membership, Depends(require_active_member)],
):
    """Render the group detail page for active group members."""
    group_id = membership.group_id
    membership_id = membership.id
    role = membership.role
    # Kalan miktarlar gösterilmeden önce süresi dolan siparişleri iptal et.
    await run_read_time_cancel(db, group_id=group_id)
    group = await get_group_with_pickup_days(db, group_id=group_id)

    is_manager = role == ROLE_MANAGER
    is_producer = role == ROLE_PRODUCER
    # Full invite URL (scheme + host) for the manager to share; behind nginx the
    # scheme comes from X-Forwarded-Proto (uvicorn proxy_headers, FORWARDED_ALLOW_IPS).
    invite_url = (
        str(request.base_url).rstrip("/") + build_invite_path(group.invite_code)
        if is_manager
        else None
    )
    open_lists = (
        await list_open_lists_for_groups(db, group_ids=[group.id]) if role == ROLE_CONSUMER else []
    )
    producer_lists = (
        await list_owned_lists_for_producer(db, membership_ids=[membership_id])
        if is_producer
        else []
    )
    # Pass only display fields, never the ORM object: invite_code must not reach
    # the template context of non-manager members (FR-4.2.17).
    return render(
        request,
        "groups/detail.html",
        {
            "group_id": group.id,
            "group_name": group.name,
            "pickup_point": group.pickup_point,
            "pickup_window_days": group.pickup_window_days,
            "pickup_day_labels": format_pickup_day_labels(group),
            "is_manager": is_manager,
            "is_producer": is_producer,
            "role_label": get_role_label(role),
            "invite_url": invite_url,
            "open_lists": open_lists,
            "producer_lists": producer_lists,
        },
        headers=NO_STORE_HEADERS,
    )


@router.get("/groups/{group_id}/uncollected", response_class=HTMLResponse)
async def uncollected_orders_page(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    membership: Annotated[Membership, Depends(require_group_manager)],
):
    """The group's "Alınmadı" orders, only for its manager (FR-4.9.25 – FR-4.9.28).

    Computed on every request; delivery codes are never read here (FR-4.8.17).
    """
    group_id = membership.group_id
    return render(
        request,
        "groups/uncollected.html",
        {
            "group_id": group_id,
            "orders": await list_uncollected_orders(db, group_id),
            "empty_message": NO_UNCOLLECTED_ORDERS_MESSAGE,
        },
        headers=NO_STORE_HEADERS,
    )


@router.get("/groups/{group_id}/settings", response_class=HTMLResponse)
async def group_settings_page(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    membership: Annotated[Membership, Depends(require_group_manager)],
):
    """Render the group settings form for an active group manager."""
    group = await get_group_with_pickup_days(db, group_id=membership.group_id)

    return render(
        request,
        "groups/settings.html",
        {
            "group_id": group.id,
            "group_name": group.name,
            "weekdays": WEEKDAYS,
            "pickup_days_value": [day.weekday for day in group.pickup_days],
            "pickup_window_days_value": str(group.pickup_window_days),
        },
        headers=NO_STORE_HEADERS,
    )


@router.post("/groups/{group_id}/settings", response_class=HTMLResponse)
async def group_settings_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    membership: Annotated[Membership, Depends(require_group_manager)],
    pickup_days: Annotated[list[str] | None, Form()] = None,
    pickup_window_days: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
):
    """Validate CSRF and input, update pickup days and window atomically, and redirect.

    Only pickup days and pickup window are editable (FR-4.2.21); any extra form
    fields such as name or pickup_point are ignored.
    """
    group = await get_group_with_pickup_days(db, group_id=membership.group_id)

    group_id = group.id
    group_name = group.name
    preserved = {
        "group_id": group_id,
        "group_name": group_name,
        "weekdays": WEEKDAYS,
        "pickup_days_value": parse_preserved_pickup_days(pickup_days),
        "pickup_window_days_value": pickup_window_days.strip(),
    }

    if not validate_csrf(request, csrf_token):
        return render(
            request,
            "groups/settings.html",
            {
                **preserved,
                "error": CSRF_ERROR_MESSAGE,
            },
            status_code=status.HTTP_403_FORBIDDEN,
            headers=NO_STORE_HEADERS,
        )

    result = await update_group_settings(
        db,
        group=group,
        pickup_days=pickup_days,
        pickup_window_days=pickup_window_days,
    )

    if result.field_errors:
        summary_error = (
            next(iter(result.field_errors.values()))
            if len(result.field_errors) == 1
            else SUMMARY_VALIDATION_ERROR
        )
        return render(
            request,
            "groups/settings.html",
            {
                **preserved,
                "error": summary_error,
                "field_errors": result.field_errors,
            },
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            headers=NO_STORE_HEADERS,
        )

    if not result.is_success or result.group is None:
        return render(
            request,
            "groups/settings.html",
            {
                **preserved,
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

    return RedirectResponse(
        url=f"/groups/{group_id}",
        status_code=status.HTTP_303_SEE_OTHER,
    )
