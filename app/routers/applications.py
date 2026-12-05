from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, status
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
    render_error,
)
from app.models.memberships import Membership
from app.permissions import require_group_manager
from app.services.applications import (
    decide_producer_application,
    get_group_name,
    get_producer_application,
    list_pending_producer_applications,
)
from app.templating import render

router = APIRouter()


async def _render_applications_page(
    request: Request,
    db: AsyncSession,
    *,
    group_id: int,
    status_code: int = status.HTTP_200_OK,
    error: str | None = None,
) -> HTMLResponse:
    group_name = await get_group_name(db, group_id=group_id)
    applications = await list_pending_producer_applications(db, group_id=group_id)
    context: dict[str, object] = {
        "group_id": group_id,
        "group_name": group_name,
        "applications": applications,
    }
    if error:
        context["error"] = error
    return render(
        request,
        "groups/applications.html",
        context,
        status_code=status_code,
        headers=NO_STORE_HEADERS,
    )


async def _handle_application_decision(
    request: Request,
    db: AsyncSession,
    *,
    group_id: int,
    membership_id: int,
    csrf_token: str,
    approve: bool,
):
    is_htmx = is_htmx_request(request)

    if not validate_csrf(request, csrf_token):
        if is_htmx:
            # Redraw the row with its buttons (and a fresh CSRF token) so the manager
            # can retry; the row keeps its id even if the application is not found.
            application = await get_producer_application(
                db,
                group_id=group_id,
                membership_id=membership_id,
            )
            return render(
                request,
                "partials/application_row.html",
                {
                    "application": application,
                    "membership_id": membership_id,
                    "row_error": CSRF_ERROR_MESSAGE,
                },
                status_code=status.HTTP_403_FORBIDDEN,
                headers=NO_STORE_HEADERS,
            )
        return await _render_applications_page(
            request,
            db,
            group_id=group_id,
            status_code=status.HTTP_403_FORBIDDEN,
            error=CSRF_ERROR_MESSAGE,
        )

    result = await decide_producer_application(
        db,
        group_id=group_id,
        membership_id=membership_id,
        approve=approve,
    )

    if result.not_found:
        message = result.error or NOT_FOUND_MESSAGE
        if is_htmx:
            return render(
                request,
                "partials/application_row.html",
                {"application": None, "membership_id": membership_id, "row_error": message},
                status_code=status.HTTP_404_NOT_FOUND,
                headers=NO_STORE_HEADERS,
            )
        return await _render_applications_page(
            request,
            db,
            group_id=group_id,
            status_code=status.HTTP_404_NOT_FOUND,
            error=message,
        )

    if result.conflict:
        if is_htmx:
            return render(
                request,
                "partials/application_row.html",
                {"application": result.item, "row_error": result.error},
                status_code=status.HTTP_409_CONFLICT,
                headers=NO_STORE_HEADERS,
            )
        return await _render_applications_page(
            request,
            db,
            group_id=group_id,
            status_code=status.HTTP_409_CONFLICT,
            error=result.error,
        )

    if not result.is_success or result.item is None:
        if is_htmx:
            return render(
                request,
                "partials/application_row.html",
                {
                    "application": result.item,
                    "row_error": result.error or UNEXPECTED_ERROR_MESSAGE,
                },
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                headers=NO_STORE_HEADERS,
            )
        # Show the shared error page instead of an empty (misleading) applications list.
        return render_error(
            request,
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            UNEXPECTED_ERROR_MESSAGE,
        )

    if is_htmx:
        return render(
            request,
            "partials/application_row.html",
            {"application": result.item},
            status_code=status.HTTP_200_OK,
            headers=NO_STORE_HEADERS,
        )

    return RedirectResponse(
        url=f"/groups/{group_id}/applications",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/groups/{group_id}/applications", response_class=HTMLResponse)
async def group_applications_page(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    membership: Annotated[Membership, Depends(require_group_manager)],
):
    """Render pending producer applications for a group manager."""
    return await _render_applications_page(
        request,
        db,
        group_id=membership.group_id,
    )


@router.post(
    "/groups/{group_id}/applications/{membership_id}/approve",
    response_class=HTMLResponse,
)
async def approve_producer_application(
    request: Request,
    membership_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
    membership: Annotated[Membership, Depends(require_group_manager)],
    csrf_token: Annotated[str, Form()] = "",
):
    """Approve a pending producer application within the manager's group."""
    return await _handle_application_decision(
        request,
        db,
        group_id=membership.group_id,
        membership_id=membership_id,
        csrf_token=csrf_token,
        approve=True,
    )


@router.post(
    "/groups/{group_id}/applications/{membership_id}/reject",
    response_class=HTMLResponse,
)
async def reject_producer_application(
    request: Request,
    membership_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
    membership: Annotated[Membership, Depends(require_group_manager)],
    csrf_token: Annotated[str, Form()] = "",
):
    """Reject a pending producer application within the manager's group."""
    return await _handle_application_decision(
        request,
        db,
        group_id=membership.group_id,
        membership_id=membership_id,
        csrf_token=csrf_token,
        approve=False,
    )
