from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse

from app.models.users import User
from app.permissions import build_login_url_for_request
from app.session import get_current_user
from app.templating import render

router = APIRouter()

NO_STORE_HEADERS = {"Cache-Control": "no-store"}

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
