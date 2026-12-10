from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, status
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.csrf import validate_csrf
from app.db import get_session
from app.errors import CSRF_ERROR_MESSAGE, NO_STORE_HEADERS, is_htmx_request
from app.models.users import User
from app.permissions import require_user
from app.services.pickup import PICKUP_OPENED_MESSAGE, verify_delivery_code
from app.templating import render

router = APIRouter()


@router.get("/pickup", response_class=HTMLResponse)
async def pickup_page(
    request: Request,
    _current_user: Annotated[User, Depends(require_user)],
):
    """Pickup point screen: only the code field and its button (FR-4.9.1 – FR-4.9.3)."""
    return render(
        request,
        "pickup/index.html",
        {"message": None, "error": None},
        headers=NO_STORE_HEADERS,
    )


@router.post("/pickup/verify", response_class=HTMLResponse)
async def pickup_verify_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_user)],
    code: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
):
    """Verify the user's delivery code (FR-4.9.4 – FR-4.9.19).

    Order after the login check: CSRF 403 → verification. htmx gets only the result
    area, otherwise the whole page; both with the same status code and no redirect
    (FR-4.9.9). The submitted code is never part of the response.
    """

    def respond(
        status_code: int, *, message: str | None = None, error: str | None = None
    ) -> HTMLResponse:
        template = (
            "partials/pickup_result.html" if is_htmx_request(request) else "pickup/index.html"
        )
        return render(
            request,
            template,
            {"message": message, "error": error},
            status_code=status_code,
            headers=NO_STORE_HEADERS,
        )

    if not validate_csrf(request, csrf_token):
        return respond(status.HTTP_403_FORBIDDEN, error=CSRF_ERROR_MESSAGE)

    result = await verify_delivery_code(db, user_id=current_user.id, code=code)
    if result.rejection_message is not None:
        return respond(status.HTTP_422_UNPROCESSABLE_CONTENT, error=result.rejection_message)
    if not result.is_success:
        return respond(status.HTTP_500_INTERNAL_SERVER_ERROR, error=result.error)
    return respond(status.HTTP_200_OK, message=PICKUP_OPENED_MESSAGE)
