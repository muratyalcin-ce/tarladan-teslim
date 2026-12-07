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
from app.models.harvest_lists import HarvestList
from app.models.memberships import Membership
from app.permissions import require_active_producer, require_harvest_list_owner
from app.services.harvest_lists import (
    create_harvest_list,
    format_order_deadline,
    to_datetime_local_value,
    update_order_deadline,
)
from app.templating import render

router = APIRouter()


def _render_new_page(
    request: Request,
    *,
    group_id: int,
    order_deadline_value: str = "",
    status_code: int = status.HTTP_200_OK,
    error: str | None = None,
    field_errors: dict[str, str] | None = None,
) -> HTMLResponse:
    return render(
        request,
        "harvest_lists/new.html",
        {
            "group_id": group_id,
            "order_deadline_value": order_deadline_value,
            "error": error,
            "field_errors": field_errors or {},
        },
        status_code=status_code,
        headers=NO_STORE_HEADERS,
    )


def _render_detail_page(
    request: Request,
    *,
    list_id: int,
    order_deadline_label: str,
    order_deadline_value: str,
    status_code: int = status.HTTP_200_OK,
    error: str | None = None,
    field_errors: dict[str, str] | None = None,
) -> HTMLResponse:
    return render(
        request,
        "harvest_lists/detail.html",
        {
            "list_id": list_id,
            "order_deadline_label": order_deadline_label,
            "order_deadline_value": order_deadline_value,
            "error": error,
            "field_errors": field_errors or {},
        },
        status_code=status_code,
        headers=NO_STORE_HEADERS,
    )


@router.get("/groups/{group_id}/harvest-lists/new", response_class=HTMLResponse)
async def new_harvest_list_page(
    request: Request,
    membership: Annotated[Membership, Depends(require_active_producer)],
):
    """Render the harvest list creation form for an active producer (FR-4.5.1, FR-4.5.3)."""
    return _render_new_page(request, group_id=membership.group_id)


@router.post("/groups/{group_id}/harvest-lists/new", response_class=HTMLResponse)
async def create_harvest_list_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    membership: Annotated[Membership, Depends(require_active_producer)],
    order_deadline: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
):
    """Validate CSRF and the deadline, create a draft list and redirect to it (FR-4.5.4–4.5.7)."""
    group_id = membership.group_id
    preserved_value = order_deadline.strip()

    if not validate_csrf(request, csrf_token):
        return _render_new_page(
            request,
            group_id=group_id,
            order_deadline_value=preserved_value,
            status_code=status.HTTP_403_FORBIDDEN,
            error=CSRF_ERROR_MESSAGE,
        )

    result = await create_harvest_list(db, membership=membership, raw_deadline=order_deadline)

    if result.field_errors:
        return _render_new_page(
            request,
            group_id=group_id,
            order_deadline_value=preserved_value,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error=next(iter(result.field_errors.values())),
            field_errors=result.field_errors,
        )

    if not result.is_success or result.harvest_list is None:
        return _render_new_page(
            request,
            group_id=group_id,
            order_deadline_value=preserved_value,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            error=result.error or UNEXPECTED_ERROR_MESSAGE,
        )

    return RedirectResponse(
        url=f"/harvest-lists/{result.harvest_list.id}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/harvest-lists/{list_id}", response_class=HTMLResponse)
async def harvest_list_detail_page(
    request: Request,
    harvest_list: Annotated[HarvestList, Depends(require_harvest_list_owner)],
):
    """Render a draft harvest list for its owner producer (FR-4.5.8)."""
    return _render_detail_page(
        request,
        list_id=harvest_list.id,
        order_deadline_label=format_order_deadline(harvest_list.order_deadline),
        order_deadline_value=to_datetime_local_value(harvest_list.order_deadline),
    )


@router.post("/harvest-lists/{list_id}/deadline", response_class=HTMLResponse)
async def update_order_deadline_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    harvest_list: Annotated[HarvestList, Depends(require_harvest_list_owner)],
    order_deadline: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
):
    """Validate CSRF and the deadline, update a draft list's deadline (FR-4.5.9)."""
    # Read display values before the update: a rollback would expire the object.
    list_id = harvest_list.id
    current_label = format_order_deadline(harvest_list.order_deadline)
    preserved_value = order_deadline.strip()

    if not validate_csrf(request, csrf_token):
        return _render_detail_page(
            request,
            list_id=list_id,
            order_deadline_label=current_label,
            order_deadline_value=preserved_value,
            status_code=status.HTTP_403_FORBIDDEN,
            error=CSRF_ERROR_MESSAGE,
        )

    result = await update_order_deadline(
        db,
        harvest_list=harvest_list,
        raw_deadline=order_deadline,
    )

    if result.conflict:
        return _render_detail_page(
            request,
            list_id=list_id,
            order_deadline_label=current_label,
            order_deadline_value=preserved_value,
            status_code=status.HTTP_409_CONFLICT,
            error=result.error,
        )

    if result.field_errors:
        return _render_detail_page(
            request,
            list_id=list_id,
            order_deadline_label=current_label,
            order_deadline_value=preserved_value,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error=next(iter(result.field_errors.values())),
            field_errors=result.field_errors,
        )

    if not result.is_success:
        return _render_detail_page(
            request,
            list_id=list_id,
            order_deadline_label=current_label,
            order_deadline_value=preserved_value,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            error=result.error or UNEXPECTED_ERROR_MESSAGE,
        )

    return RedirectResponse(
        url=f"/harvest-lists/{list_id}",
        status_code=status.HTTP_303_SEE_OTHER,
    )
