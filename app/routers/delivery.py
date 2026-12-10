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
    is_htmx_request,
)
from app.models.harvest_lists import HarvestList
from app.permissions import (
    OrderProducerAccess,
    require_harvest_list_owner,
    require_order_producer,
)
from app.routers.orders import run_read_time_cancel
from app.services.delivery import mark_order_ready
from app.services.orders import NO_PAID_ORDERS_MESSAGE, list_delivery_rows
from app.templating import render

router = APIRouter()


async def _render_delivery_page(
    request: Request,
    db: AsyncSession,
    *,
    list_id: int,
    status_code: int = status.HTTP_200_OK,
    error: str | None = None,
) -> HTMLResponse:
    return render(
        request,
        "harvest_lists/delivery.html",
        {
            "list_id": list_id,
            "orders": await list_delivery_rows(db, list_id),
            "empty_message": NO_PAID_ORDERS_MESSAGE,
            "error": error,
        },
        status_code=status_code,
        headers=NO_STORE_HEADERS,
    )


async def _render_delivery_row(
    request: Request,
    db: AsyncSession,
    *,
    list_id: int,
    order_id: int,
    status_code: int = status.HTTP_200_OK,
    error: str | None = None,
) -> HTMLResponse:
    """Only this order's row (FR-4.8.21).

    An unpaid order is not part of the delivery list: its row carries the id and
    the message, no order data.
    """
    rows = await list_delivery_rows(db, list_id, order_id=order_id)
    return render(
        request,
        "partials/delivery_row.html",
        {"order": rows[0] if rows else None, "order_id": order_id, "row_error": error},
        status_code=status_code,
        headers=NO_STORE_HEADERS,
    )


@router.get("/harvest-lists/{list_id}/delivery", response_class=HTMLResponse)
async def delivery_page(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    harvest_list: Annotated[HarvestList, Depends(require_harvest_list_owner)],
):
    """UC7 Teslim listesi: one row per paid order of the owner's list (FR-4.8.1 – FR-4.8.7)."""
    # Read before the cancel commit, which would expire the ORM object.
    list_id = harvest_list.id
    # Read-time cancel after the permission check, before the page data (FR-4.6.31).
    await run_read_time_cancel(db, harvest_list_id=list_id)
    return await _render_delivery_page(request, db, list_id=list_id)


@router.post("/orders/{order_id}/ready", response_class=HTMLResponse)
async def order_ready_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    access: Annotated[OrderProducerAccess, Depends(require_order_producer)],
    csrf_token: Annotated[str, Form()] = "",
):
    """Mark a paid order as left at the pickup point (FR-4.8.8 – FR-4.8.21).

    Order after the dependency (login, 404, 403): CSRF 403 → 409 → ready. htmx gets
    only the order's row; otherwise success redirects to the delivery list and an
    error returns the whole page. The code is never part of the response (FR-4.8.17).
    """
    order_id = access.order_id
    list_id = access.harvest_list_id
    is_htmx = is_htmx_request(request)

    async def respond(status_code: int, error: str | None = None) -> HTMLResponse:
        if is_htmx:
            return await _render_delivery_row(
                request,
                db,
                list_id=list_id,
                order_id=order_id,
                status_code=status_code,
                error=error,
            )
        return await _render_delivery_page(
            request, db, list_id=list_id, status_code=status_code, error=error
        )

    if not validate_csrf(request, csrf_token):
        return await respond(status.HTTP_403_FORBIDDEN, CSRF_ERROR_MESSAGE)

    result = await mark_order_ready(db, order_id=order_id)
    if result.conflict_message is not None:
        return await respond(status.HTTP_409_CONFLICT, result.conflict_message)
    if not result.is_success:
        return await respond(
            status.HTTP_500_INTERNAL_SERVER_ERROR, result.error or UNEXPECTED_ERROR_MESSAGE
        )

    if is_htmx:
        return await respond(status.HTTP_200_OK)
    return RedirectResponse(
        url=f"/harvest-lists/{list_id}/delivery",
        status_code=status.HTTP_303_SEE_OTHER,
    )
