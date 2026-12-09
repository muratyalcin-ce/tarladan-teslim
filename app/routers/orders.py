from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.csrf import validate_csrf
from app.db import get_session
from app.errors import CSRF_ERROR_MESSAGE, NO_STORE_HEADERS, UNEXPECTED_ERROR_MESSAGE
from app.permissions import HarvestListAccess, require_order_consumer
from app.services.harvest_lists import format_price_tr
from app.services.orders import (
    ORDER_CLOSED_MESSAGE,
    ORDER_NO_QUANTITY_MESSAGE,
    OrderForm,
    compute_total,
    create_order,
    list_order_items,
    parse_order_form,
    quantity_field,
)
from app.templating import render

router = APIRouter()


def _render_closed(request: Request, *, status_code: int, error: str) -> HTMLResponse:
    """Only the message: no form and no list data (FR-4.6.3)."""
    return render(
        request,
        "orders/new.html",
        {"closed": True, "error": error},
        status_code=status_code,
        headers=NO_STORE_HEADERS,
    )


def _render_form(
    request: Request,
    *,
    list_id: int,
    items: list[dict],
    form: OrderForm | None = None,
    field_errors: dict[str, str] | None = None,
    error: str | None = None,
    status_code: int = status.HTTP_200_OK,
) -> HTMLResponse:
    """Order form; on 422/409 the entered values and the checkbox are kept (FR-4.6.8)."""
    form = form or OrderForm()
    return render(
        request,
        "orders/new.html",
        {
            "closed": False,
            "list_id": list_id,
            "items": [{**item, "field": quantity_field(item["id"])} for item in items],
            "values": form.values,
            "acknowledged": form.acknowledged,
            "field_errors": field_errors if field_errors is not None else form.field_errors,
            "error": error if error is not None else form.error,
            # Server-computed total of the valid quantities (FR-4.6.6, FR-4.6.14).
            "total_label": format_price_tr(compute_total(items, form.quantities)),
        },
        status_code=status_code,
        headers=NO_STORE_HEADERS,
    )


@router.get("/harvest-lists/{list_id}/order", response_class=HTMLResponse)
async def order_page(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    access: Annotated[HarvestListAccess, Depends(require_order_consumer)],
):
    """Order form for an active consumer on a published, open list (FR-4.6.1 – FR-4.6.7)."""
    if access.is_closed:
        return _render_closed(
            request, status_code=status.HTTP_409_CONFLICT, error=ORDER_CLOSED_MESSAGE
        )
    items = await list_order_items(db, access.list_id)
    return _render_form(request, list_id=access.list_id, items=items)


@router.post("/harvest-lists/{list_id}/order", response_class=HTMLResponse)
async def order_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    access: Annotated[HarvestListAccess, Depends(require_order_consumer)],
):
    """Validate and create the order; success redirects to the payment page (FR-4.6.8 – 4.6.18).

    Plain form POST (POST/Redirect/GET). Order of checks after the permission
    dependency (404, 403): CSRF 403, closed 409, form 422, stock 409.
    """
    list_id = access.list_id
    membership_id = access.membership_id
    # Field names depend on the item ids (quantity_{id}), so the form is read directly.
    submitted = await request.form()
    csrf_token = submitted.get("csrf_token")

    if not isinstance(csrf_token, str) or not validate_csrf(request, csrf_token):
        if access.is_closed:
            return _render_closed(
                request, status_code=status.HTTP_403_FORBIDDEN, error=CSRF_ERROR_MESSAGE
            )
        items = await list_order_items(db, list_id)
        return _render_form(
            request,
            list_id=list_id,
            items=items,
            error=CSRF_ERROR_MESSAGE,
            status_code=status.HTTP_403_FORBIDDEN,
        )

    if access.is_closed:
        return _render_closed(
            request, status_code=status.HTTP_409_CONFLICT, error=ORDER_CLOSED_MESSAGE
        )

    items = await list_order_items(db, list_id)
    form = parse_order_form([item["id"] for item in items], submitted)
    if form.has_errors:
        return _render_form(
            request,
            list_id=list_id,
            items=items,
            form=form,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    result = await create_order(
        db,
        harvest_list_id=list_id,
        consumer_membership_id=membership_id,
        quantities=form.quantities,
    )

    if result.conflict:
        # Show the current remaining quantities next to the messages (FR-4.6.11).
        return _render_form(
            request,
            list_id=list_id,
            items=await list_order_items(db, list_id),
            form=form,
            field_errors=result.field_errors,
            status_code=status.HTTP_409_CONFLICT,
        )

    if result.nothing_to_order:
        return _render_form(
            request,
            list_id=list_id,
            items=await list_order_items(db, list_id),
            form=form,
            error=ORDER_NO_QUANTITY_MESSAGE,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    if result.error is not None or result.order_id is None:
        return _render_form(
            request,
            list_id=list_id,
            items=await list_order_items(db, list_id),
            form=form,
            error=result.error or UNEXPECTED_ERROR_MESSAGE,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    return RedirectResponse(
        url=f"/orders/{result.order_id}/payment",
        status_code=status.HTTP_303_SEE_OTHER,
    )
