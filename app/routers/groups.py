from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.csrf import validate_csrf
from app.db import get_session
from app.models.users import User
from app.permissions import build_login_url_for_request, require_user
from app.services.groups import (
    UNEXPECTED_ERROR_MESSAGE,
    create_group,
    parse_preserved_pickup_days,
)
from app.session import get_current_user
from app.templating import render

router = APIRouter()

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
CSRF_ERROR_MESSAGE = "Güvenlik doğrulaması başarısız oldu. Lütfen tekrar deneyin."

# Values match GroupPickupDay.weekday (ISO: 1 = Monday ... 7 = Sunday).
WEEKDAYS = [
    (1, "Pazartesi"),
    (2, "Salı"),
    (3, "Çarşamba"),
    (4, "Perşembe"),
    (5, "Cuma"),
    (6, "Cumartesi"),
    (7, "Pazar"),
]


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
