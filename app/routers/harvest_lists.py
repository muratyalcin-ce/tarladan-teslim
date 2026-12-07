from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.csrf import validate_csrf
from app.db import get_session
from app.errors import (
    CSRF_ERROR_MESSAGE,
    NO_STORE_HEADERS,
    NOT_FOUND_MESSAGE,
    UNEXPECTED_ERROR_MESSAGE,
    is_htmx_request,
)
from app.models.harvest_lists import HarvestList
from app.models.memberships import Membership
from app.permissions import require_active_producer, require_harvest_list_owner
from app.services.harvest_lists import (
    add_item,
    create_harvest_list,
    delete_item,
    format_order_deadline,
    list_active_products,
    list_items,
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


async def _items_context(
    db: AsyncSession,
    list_id: int,
    *,
    values: dict[str, str] | None = None,
    field_errors: dict[str, str] | None = None,
    item_error: str | None = None,
) -> dict:
    """Context of the item section (partials/harvest_items.html)."""
    return {
        "list_id": list_id,
        "products": await list_active_products(db),
        "items": await list_items(db, list_id),
        "item_values": values or {},
        "item_field_errors": field_errors or {},
        "item_error": item_error,
    }


async def _render_detail_page(
    request: Request,
    db: AsyncSession,
    *,
    list_id: int,
    order_deadline_label: str,
    order_deadline_value: str,
    status_code: int = status.HTTP_200_OK,
    error: str | None = None,
    field_errors: dict[str, str] | None = None,
    items_context: dict | None = None,
) -> HTMLResponse:
    context = items_context or await _items_context(db, list_id)
    return render(
        request,
        "harvest_lists/detail.html",
        {
            **context,
            "list_id": list_id,
            "order_deadline_label": order_deadline_label,
            "order_deadline_value": order_deadline_value,
            "error": error,
            "field_errors": field_errors or {},
        },
        status_code=status_code,
        headers=NO_STORE_HEADERS,
    )


async def _render_items(
    request: Request,
    db: AsyncSession,
    *,
    list_id: int,
    order_deadline_label: str,
    order_deadline_value: str,
    status_code: int = status.HTTP_200_OK,
    values: dict[str, str] | None = None,
    field_errors: dict[str, str] | None = None,
    item_error: str | None = None,
) -> HTMLResponse:
    """Return only the item section for htmx, the whole list page otherwise (FR-4.5.18)."""
    context = await _items_context(
        db,
        list_id,
        values=values,
        field_errors=field_errors,
        item_error=item_error,
    )
    if is_htmx_request(request):
        return render(
            request,
            "partials/harvest_items.html",
            context,
            status_code=status_code,
            headers=NO_STORE_HEADERS,
        )
    return await _render_detail_page(
        request,
        db,
        list_id=list_id,
        order_deadline_label=order_deadline_label,
        order_deadline_value=order_deadline_value,
        status_code=status_code,
        items_context=context,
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
    db: Annotated[AsyncSession, Depends(get_session)],
    harvest_list: Annotated[HarvestList, Depends(require_harvest_list_owner)],
):
    """Render a draft harvest list with its items for its owner producer (FR-4.5.8, 4.5.10)."""
    return await _render_detail_page(
        request,
        db,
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
        return await _render_detail_page(
            request,
            db,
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
        return await _render_detail_page(
            request,
            db,
            list_id=list_id,
            order_deadline_label=current_label,
            order_deadline_value=preserved_value,
            status_code=status.HTTP_409_CONFLICT,
            error=result.error,
        )

    if result.field_errors:
        return await _render_detail_page(
            request,
            db,
            list_id=list_id,
            order_deadline_label=current_label,
            order_deadline_value=preserved_value,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error=next(iter(result.field_errors.values())),
            field_errors=result.field_errors,
        )

    if not result.is_success:
        return await _render_detail_page(
            request,
            db,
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


@router.post("/harvest-lists/{list_id}/items", response_class=HTMLResponse)
async def add_item_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    harvest_list: Annotated[HarvestList, Depends(require_harvest_list_owner)],
    product_id: Annotated[str, Form()] = "",
    price: Annotated[str, Form()] = "",
    quantity: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
):
    """Add a catalog product to the owner's list (FR-4.5.10 – FR-4.5.18).

    Product name and unit fields sent with the request are not read (FR-4.5.12).
    """
    # Read display values before the service call: a rollback would expire the object.
    list_id = harvest_list.id
    deadline_label = format_order_deadline(harvest_list.order_deadline)
    deadline_value = to_datetime_local_value(harvest_list.order_deadline)
    values = {
        "product_id": product_id.strip(),
        "price": price.strip(),
        "quantity": quantity.strip(),
    }

    async def respond(status_code: int, **kwargs) -> HTMLResponse:
        return await _render_items(
            request,
            db,
            list_id=list_id,
            order_deadline_label=deadline_label,
            order_deadline_value=deadline_value,
            status_code=status_code,
            **kwargs,
        )

    if not validate_csrf(request, csrf_token):
        return await respond(
            status.HTTP_403_FORBIDDEN, values=values, item_error=CSRF_ERROR_MESSAGE
        )

    result = await add_item(
        db,
        harvest_list=harvest_list,
        raw_product_id=product_id,
        raw_price=price,
        raw_quantity=quantity,
    )

    if result.field_errors:
        return await respond(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            values=values,
            field_errors=result.field_errors,
        )

    if result.conflict:
        return await respond(status.HTTP_409_CONFLICT, values=values, item_error=result.error)

    if not result.is_success:
        return await respond(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            values=values,
            item_error=result.error or UNEXPECTED_ERROR_MESSAGE,
        )

    if is_htmx_request(request):
        return await respond(status.HTTP_200_OK)
    return RedirectResponse(
        url=f"/harvest-lists/{list_id}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/harvest-lists/{list_id}/items/{item_id}/delete", response_class=HTMLResponse)
async def delete_item_submit(
    request: Request,
    item_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
    harvest_list: Annotated[HarvestList, Depends(require_harvest_list_owner)],
    csrf_token: Annotated[str, Form()] = "",
):
    """Delete an item of the owner's list; an item of another list is 404 (FR-4.5.17)."""
    list_id = harvest_list.id
    deadline_label = format_order_deadline(harvest_list.order_deadline)
    deadline_value = to_datetime_local_value(harvest_list.order_deadline)

    async def respond(status_code: int, **kwargs) -> HTMLResponse:
        return await _render_items(
            request,
            db,
            list_id=list_id,
            order_deadline_label=deadline_label,
            order_deadline_value=deadline_value,
            status_code=status_code,
            **kwargs,
        )

    if not validate_csrf(request, csrf_token):
        return await respond(status.HTTP_403_FORBIDDEN, item_error=CSRF_ERROR_MESSAGE)

    result = await delete_item(db, harvest_list=harvest_list, item_id=item_id)

    if result.not_found:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND_MESSAGE)

    if not result.is_success:
        return await respond(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            item_error=result.error or UNEXPECTED_ERROR_MESSAGE,
        )

    if is_htmx_request(request):
        return await respond(status.HTTP_200_OK)
    return RedirectResponse(
        url=f"/harvest-lists/{list_id}",
        status_code=status.HTTP_303_SEE_OTHER,
    )
