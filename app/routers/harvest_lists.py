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
from app.permissions import (
    ROLE_CONSUMER,
    ROLE_MANAGER,
    ROLE_PRODUCER,
    HarvestListAccess,
    can_view_harvest_list,
    require_active_member,
    require_active_producer,
    require_harvest_list_manager,
    require_harvest_list_owner,
    require_harvest_list_viewer,
)
from app.routers.orders import run_read_time_cancel
from app.services import harvest_lists as harvest_service
from app.services.harvest_lists import (
    NO_HARVEST_LISTS_MESSAGE,
    STATUS_DRAFT,
    add_item,
    create_harvest_list,
    delete_item,
    format_order_deadline,
    get_list_header,
    get_status_label,
    list_active_products,
    list_group_harvest_lists,
    list_items,
    list_ordered_list_ids,
    publish_harvest_list,
    remove_item_by_manager,
    to_datetime_local_value,
    update_order_deadline,
)
from app.services.orders import NO_PAID_ORDERS_MESSAGE, list_collection_rows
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
    can_edit: bool,
    can_remove: bool,
    values: dict[str, str] | None = None,
    field_errors: dict[str, str] | None = None,
    item_error: str | None = None,
) -> dict:
    """Context of the item section (partials/harvest_items.html).

    can_edit: owner on a draft (add form, "Sil"); can_remove: manager on a
    published, open list ("Kaldır"). Everyone else gets a read-only list.
    """
    return {
        "list_id": list_id,
        "can_edit": can_edit,
        "can_remove": can_remove,
        "products": await list_active_products(db) if can_edit else [],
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
    can_edit: bool,
    can_remove: bool,
    can_order: bool = False,
    can_view_collection: bool = False,
    can_view_delivery: bool = False,
    order_deadline_value: str | None = None,
    status_code: int = status.HTTP_200_OK,
    error: str | None = None,
    field_errors: dict[str, str] | None = None,
    items_context: dict | None = None,
) -> HTMLResponse:
    """Render the list page (FR-4.5.26).

    can_order: "Sipariş ver" link for an active consumer on a published, open
    list (FR-4.6.4). can_view_collection: "Toplama listesi" link for the owner
    producer (FR-4.7.1). can_view_delivery: "Teslim listesi" link, same rule
    (FR-4.8.1).

    The header is read with a fresh query, so an object expired by a rollback
    is never touched. Read-time cancellation runs before any remaining quantity
    is read, on open and closed lists alike.
    """
    await run_read_time_cancel(db, harvest_list_id=list_id)
    header = await get_list_header(db, list_id)
    context = items_context or await _items_context(
        db, list_id, can_edit=can_edit, can_remove=can_remove
    )
    if order_deadline_value is None:
        order_deadline_value = to_datetime_local_value(header["order_deadline"])
    return render(
        request,
        "harvest_lists/detail.html",
        {
            **context,
            "list_id": list_id,
            "group_id": header["group_id"],
            "can_order": can_order,
            "can_view_collection": can_view_collection,
            "can_view_delivery": can_view_delivery,
            "producer_name": header["producer_name"],
            "status_label": get_status_label(
                header["status"], header["order_deadline"], harvest_service.utc_now()
            ),
            "order_deadline_label": format_order_deadline(header["order_deadline"]),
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
    can_edit: bool,
    status_code: int = status.HTTP_200_OK,
    values: dict[str, str] | None = None,
    field_errors: dict[str, str] | None = None,
    item_error: str | None = None,
) -> HTMLResponse:
    """Return only the item section for htmx, the whole list page otherwise (FR-4.5.18)."""
    await run_read_time_cancel(db, harvest_list_id=list_id)
    context = await _items_context(
        db,
        list_id,
        can_edit=can_edit,
        can_remove=False,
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
        can_edit=can_edit,
        can_remove=False,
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


@router.get("/groups/{group_id}/harvest-lists", response_class=HTMLResponse)
async def group_harvest_lists_page(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    membership: Annotated[Membership, Depends(require_active_member)],
):
    """List the group's harvest lists the user may view (FR-4.5.27, FR-4.5.29)."""
    group_id = membership.group_id
    membership_id = membership.id
    role = membership.role
    # Read-time cancel before the list data is read (FR-4.6.31).
    await run_read_time_cancel(db, group_id=group_id)
    now = harvest_service.utc_now()
    ordered_ids = await list_ordered_list_ids(db, membership_id) if role == ROLE_CONSUMER else set()
    rows = [
        {
            "id": row["id"],
            "producer_name": row["producer_name"],
            "status_label": get_status_label(row["status"], row["order_deadline"], now),
            "order_deadline_label": format_order_deadline(row["order_deadline"]),
            "is_owner": (role == ROLE_PRODUCER and row["producer_membership_id"] == membership_id),
        }
        for row in await list_group_harvest_lists(db, group_id)
        if can_view_harvest_list(
            status=row["status"],
            order_deadline=row["order_deadline"],
            producer_membership_id=row["producer_membership_id"],
            membership_id=membership_id,
            role=role,
            has_order=row["id"] in ordered_ids,
            now=now,
        )
    ]
    return render(
        request,
        "harvest_lists/list.html",
        {
            "group_id": group_id,
            # Same rule as /groups/{group_id}/harvest-lists/new (require_active_producer).
            "can_create": role == ROLE_PRODUCER,
            "harvest_lists": rows,
            "empty_message": NO_HARVEST_LISTS_MESSAGE,
        },
        headers=NO_STORE_HEADERS,
    )


@router.get("/harvest-lists/{list_id}", response_class=HTMLResponse)
async def harvest_list_detail_page(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    access: Annotated[HarvestListAccess, Depends(require_harvest_list_viewer)],
):
    """Render a harvest list for a user the visibility rule allows (FR-4.5.8, 4.5.23–4.5.26).

    Edit forms only for the owner on a draft; "Kaldır" only for the manager on a
    published, open list; everyone else sees it read-only.
    """
    return await _render_detail_page(
        request,
        db,
        list_id=access.list_id,
        can_edit=access.is_owner and access.is_draft,
        can_remove=(access.role == ROLE_MANAGER and not access.is_draft and not access.is_closed),
        can_order=(access.role == ROLE_CONSUMER and not access.is_draft and not access.is_closed),
        can_view_collection=access.is_owner,
        can_view_delivery=access.is_owner,
    )


@router.get("/harvest-lists/{list_id}/collection", response_class=HTMLResponse)
async def collection_page(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    harvest_list: Annotated[HarvestList, Depends(require_harvest_list_owner)],
):
    """UC6 Toplama listesi: paid order items summed per list item (FR-4.7.1 – FR-4.7.11).

    Only the owner producer (403 for others, 404 for a missing list). GET only:
    the page has no edit fields and a POST gets 405 (FR-4.7.8). Computed on
    every request from the current orders; nothing is stored (FR-4.7.9).
    """
    # Read before the cancel commit, which would expire the ORM object.
    list_id = harvest_list.id
    # Read-time cancel after the permission check, before the page data (FR-4.6.31).
    await run_read_time_cancel(db, harvest_list_id=list_id)
    return render(
        request,
        "harvest_lists/collection.html",
        {
            "list_id": list_id,
            "rows": await list_collection_rows(db, list_id),
            "empty_message": NO_PAID_ORDERS_MESSAGE,
        },
        headers=NO_STORE_HEADERS,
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
    # Read values before the update: a rollback would expire the object.
    list_id = harvest_list.id
    is_draft = harvest_list.status == STATUS_DRAFT
    preserved_value = order_deadline.strip()

    if not validate_csrf(request, csrf_token):
        return await _render_detail_page(
            request,
            db,
            list_id=list_id,
            can_edit=is_draft,
            can_remove=False,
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
            can_edit=is_draft,
            can_remove=False,
            order_deadline_value=preserved_value,
            status_code=status.HTTP_409_CONFLICT,
            error=result.error,
        )

    if result.field_errors:
        return await _render_detail_page(
            request,
            db,
            list_id=list_id,
            can_edit=is_draft,
            can_remove=False,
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
            can_edit=is_draft,
            can_remove=False,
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
    # Read values before the service call: a rollback would expire the object.
    list_id = harvest_list.id
    is_draft = harvest_list.status == STATUS_DRAFT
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
            can_edit=is_draft,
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
    is_draft = harvest_list.status == STATUS_DRAFT

    async def respond(status_code: int, **kwargs) -> HTMLResponse:
        return await _render_items(
            request,
            db,
            list_id=list_id,
            can_edit=is_draft,
            status_code=status_code,
            **kwargs,
        )

    if not validate_csrf(request, csrf_token):
        return await respond(status.HTTP_403_FORBIDDEN, item_error=CSRF_ERROR_MESSAGE)

    result = await delete_item(db, harvest_list=harvest_list, item_id=item_id)

    if result.conflict:
        return await respond(status.HTTP_409_CONFLICT, item_error=result.error)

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


@router.post("/harvest-lists/{list_id}/publish", response_class=HTMLResponse)
async def publish_harvest_list_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    harvest_list: Annotated[HarvestList, Depends(require_harvest_list_owner)],
    csrf_token: Annotated[str, Form()] = "",
):
    """Publish the owner's draft list (FR-4.5.19 – FR-4.5.22).

    Plain form POST: on success redirect to the list page (POST/Redirect/GET);
    on an error the whole list page is returned with the status code.
    """
    list_id = harvest_list.id
    is_draft = harvest_list.status == STATUS_DRAFT

    async def respond(status_code: int, error: str, *, can_edit: bool = is_draft) -> HTMLResponse:
        return await _render_detail_page(
            request,
            db,
            list_id=list_id,
            can_edit=can_edit,
            can_remove=False,
            status_code=status_code,
            error=error,
        )

    if not validate_csrf(request, csrf_token):
        return await respond(status.HTTP_403_FORBIDDEN, CSRF_ERROR_MESSAGE)

    result = await publish_harvest_list(db, harvest_list=harvest_list)

    if result.conflict:
        # Already published: the page is shown without edit forms.
        return await respond(
            status.HTTP_409_CONFLICT, result.error or UNEXPECTED_ERROR_MESSAGE, can_edit=False
        )

    if result.field_errors:
        return await respond(
            status.HTTP_422_UNPROCESSABLE_CONTENT, next(iter(result.field_errors.values()))
        )

    if not result.is_success:
        return await respond(
            status.HTTP_500_INTERNAL_SERVER_ERROR, result.error or UNEXPECTED_ERROR_MESSAGE
        )

    return RedirectResponse(
        url=f"/harvest-lists/{list_id}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/harvest-lists/{list_id}/items/{item_id}/remove", response_class=HTMLResponse)
async def remove_item_submit(
    request: Request,
    item_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
    harvest_list: Annotated[HarvestList, Depends(require_harvest_list_manager)],
    csrf_token: Annotated[str, Form()] = "",
):
    """Group manager removes an item without orders from a published, open list.

    FR-4.5.30 – FR-4.5.32, UC4 A10. Separate from the owner's delete path.
    Plain form POST: success redirects to the list page; an item with orders
    returns the list page with 409.
    """
    list_id = harvest_list.id

    async def respond(status_code: int, error: str) -> HTMLResponse:
        return await _render_detail_page(
            request,
            db,
            list_id=list_id,
            can_edit=False,
            can_remove=True,
            status_code=status_code,
            error=error,
        )

    if not validate_csrf(request, csrf_token):
        return await respond(status.HTTP_403_FORBIDDEN, CSRF_ERROR_MESSAGE)

    result = await remove_item_by_manager(db, harvest_list=harvest_list, item_id=item_id)

    if result.not_found:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND_MESSAGE)

    if result.conflict:
        return await respond(status.HTTP_409_CONFLICT, result.error or UNEXPECTED_ERROR_MESSAGE)

    if not result.is_success:
        return await respond(
            status.HTTP_500_INTERNAL_SERVER_ERROR, result.error or UNEXPECTED_ERROR_MESSAGE
        )

    return RedirectResponse(
        url=f"/harvest-lists/{list_id}",
        status_code=status.HTTP_303_SEE_OTHER,
    )
