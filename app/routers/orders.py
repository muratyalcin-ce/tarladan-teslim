from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.csrf import validate_csrf
from app.db import get_session
from app.errors import CSRF_ERROR_MESSAGE, NO_STORE_HEADERS, UNEXPECTED_ERROR_MESSAGE
from app.models.users import User
from app.permissions import (
    HarvestListAccess,
    OrderAccess,
    require_order_consumer,
    require_order_owner,
    require_user,
)
from app.services.harvest_lists import format_price_tr
from app.services.notifications import clear_expired_codes
from app.services.orders import (
    NO_ORDERS_MESSAGE,
    ORDER_CLOSED_MESSAGE,
    ORDER_NO_QUANTITY_MESSAGE,
    PAYMENT_SIMULATION_MESSAGE,
    UNPAID_ORDER_LIMIT_MESSAGE,
    OrderCancelError,
    OrderForm,
    cancel_expired_orders,
    compute_total,
    create_order,
    get_order_status,
    get_order_summary,
    has_reached_unpaid_limit,
    list_order_items,
    list_user_orders,
    parse_order_form,
    parse_quantities,
    pay_order,
    payment_conflict_message,
    quantity_field,
)
from app.templating import render

router = APIRouter()


async def run_read_time_cancel(db: AsyncSession, **scope: int) -> None:
    """Okuma anında iptal (FR-4.6.31); yetki kontrolünden sonra, sayfa verisinden önce çağrılır.

    Veritabanı hatasında işlem geri alınmıştır; istek 500 ile biter. Bağlantı
    hatası 503 için yukarı çıkar.
    """
    try:
        await cancel_expired_orders(db, **scope)
    except OrderCancelError:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=UNEXPECTED_ERROR_MESSAGE,
        ) from None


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
    limit_reached: bool = False,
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
            "limit_reached": limit_reached,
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
    list_id = access.list_id
    # Okuma anında iptal açık listelerde de çalışır; kalan miktarlar bundan sonra okunur.
    await run_read_time_cancel(db, harvest_list_id=list_id)
    if access.is_closed:
        return _render_closed(
            request, status_code=status.HTTP_409_CONFLICT, error=ORDER_CLOSED_MESSAGE
        )
    items = await list_order_items(db, list_id)
    if await has_reached_unpaid_limit(
        db,
        harvest_list_id=list_id,
        consumer_membership_id=access.membership_id,
    ):
        return _render_form(
            request,
            list_id=list_id,
            items=items,
            error=UNPAID_ORDER_LIMIT_MESSAGE,
            limit_reached=True,
        )
    return _render_form(request, list_id=list_id, items=items)


@router.get("/harvest-lists/{list_id}/order/total", response_class=HTMLResponse)
async def order_total(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    access: Annotated[HarvestListAccess, Depends(require_order_consumer)],
):
    """Return the server-computed total for the live order form (FR-4.6.6).

    htmx sends only the quantity fields; the response is the total fragment, so
    the page is not reloaded. Invalid quantities count as zero; the full form
    still validates them on submit. A closed list returns 409 and no total.
    """
    # Okuma anında iptal, kalan miktarlar okunmadan önce (açık listelerde de).
    await run_read_time_cancel(db, harvest_list_id=access.list_id)
    if access.is_closed:
        return HTMLResponse(status_code=status.HTTP_409_CONFLICT, headers=NO_STORE_HEADERS)

    items = await list_order_items(db, access.list_id)
    quantities, _, _ = parse_quantities(
        [item["id"] for item in items],
        request.query_params,
    )
    total = compute_total(items, quantities)
    return render(
        request,
        "partials/order_total.html",
        {"total_label": format_price_tr(total)},
        headers=NO_STORE_HEADERS,
    )


@router.post("/harvest-lists/{list_id}/order", response_class=HTMLResponse)
async def order_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    access: Annotated[HarvestListAccess, Depends(require_order_consumer)],
):
    """Validate and create the order; success redirects to the payment page (FR-4.6.8 – 4.6.18).

    Plain form POST (POST/Redirect/GET). Order of checks after the permission
    dependency (404, 403): CSRF 403, closed 409, unpaid limit 409, form 422,
    stock 409.
    """
    list_id = access.list_id
    membership_id = access.membership_id
    # İptal, kapalı/açık bütün listelerde ve biçim doğrulamasından önce kalıcı olur.
    await run_read_time_cancel(db, harvest_list_id=list_id)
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
    if await has_reached_unpaid_limit(
        db,
        harvest_list_id=list_id,
        consumer_membership_id=membership_id,
    ):
        return _render_form(
            request,
            list_id=list_id,
            items=items,
            form=form,
            error=UNPAID_ORDER_LIMIT_MESSAGE,
            status_code=status.HTTP_409_CONFLICT,
            limit_reached=True,
        )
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

    if result.limit_reached:
        return _render_form(
            request,
            list_id=list_id,
            items=await list_order_items(db, list_id),
            form=form,
            error=UNPAID_ORDER_LIMIT_MESSAGE,
            status_code=status.HTTP_409_CONFLICT,
            limit_reached=True,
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


def _render_payment_message(request: Request, *, status_code: int, error: str) -> HTMLResponse:
    """Only the message: no order data and no form (FR-4.6.24, UC5 A10)."""
    return render(
        request,
        "orders/payment.html",
        {"error": error, "order_id": None, "items": [], "total_label": None},
        status_code=status_code,
        headers=NO_STORE_HEADERS,
    )


@router.get("/orders/{order_id}/payment", response_class=HTMLResponse)
async def payment_page(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    access: Annotated[OrderAccess, Depends(require_order_owner)],
):
    """Simulated payment page of the owner's order (FR-4.6.19 – FR-4.6.21, FR-4.6.24).

    Order: dependency (login, 404, 403) → read-time cancel → 409 with the message
    only → page.
    """
    order_id = access.order_id
    await run_read_time_cancel(db, order_id=order_id)

    order_status = await get_order_status(db, order_id)
    conflict = payment_conflict_message(order_status or "")
    if conflict is not None:
        return _render_payment_message(
            request, status_code=status.HTTP_409_CONFLICT, error=conflict
        )

    summary = await get_order_summary(db, order_id)
    return render(
        request,
        "orders/payment.html",
        {
            "error": None,
            "order_id": order_id,
            "items": summary["items"],
            "total_label": summary["total_label"],
            "payment_deadline_label": summary["payment_deadline_label"],
            "simulation_message": PAYMENT_SIMULATION_MESSAGE,
        },
        headers=NO_STORE_HEADERS,
    )


@router.post("/orders/{order_id}/payment", response_class=HTMLResponse)
async def payment_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    access: Annotated[OrderAccess, Depends(require_order_owner)],
    csrf_token: Annotated[str, Form()] = "",
):
    """Mark the order paid; success redirects to /orders (FR-4.6.22 – FR-4.6.25).

    Only csrf_token is read from the form: card data sent with the request is
    never read, stored or logged (FR-4.6.23). Order after the dependency:
    CSRF 403 → read-time cancel → 409 → paid → 303 /orders; cancel, 409 and
    paid run under one row lock in pay_order.
    """
    if not validate_csrf(request, csrf_token):
        return _render_payment_message(
            request, status_code=status.HTTP_403_FORBIDDEN, error=CSRF_ERROR_MESSAGE
        )

    result = await pay_order(db, order_id=access.order_id)
    if result.conflict_message is not None:
        return _render_payment_message(
            request, status_code=status.HTTP_409_CONFLICT, error=result.conflict_message
        )
    if not result.is_success:
        return _render_payment_message(
            request,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            error=result.error or UNEXPECTED_ERROR_MESSAGE,
        )
    return RedirectResponse(url="/orders", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/orders", response_class=HTMLResponse)
async def my_orders_page(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
):
    """Siparişlerim: the user's own orders in every group (FR-4.6.26 – FR-4.6.30).

    A user without orders gets 200 and the empty message, never 403.
    """
    user_id = current_user.id
    await run_read_time_cancel(db, consumer_user_id=user_id)
    # Expired delivery codes are cleared on this read too (FR-4.9.20).
    await clear_expired_codes(db, user_id=user_id)
    return render(
        request,
        "orders/list.html",
        {
            "orders": await list_user_orders(db, user_id=user_id),
            "empty_message": NO_ORDERS_MESSAGE,
        },
        headers=NO_STORE_HEADERS,
    )
