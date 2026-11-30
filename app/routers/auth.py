from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.csrf import validate_csrf
from app.db import get_session
from app.models.users import User
from app.services.auth import INVALID_CREDENTIALS_MESSAGE, authenticate_user
from app.session import get_current_user
from app.templating import render

router = APIRouter()

NO_STORE_HEADERS = {"Cache-Control": "no-store"}


@router.get("/login", response_class=HTMLResponse)
async def login_page(
    request: Request,
    current_user: Annotated[User | None, Depends(get_current_user)],
):
    """Render the login form or redirect authenticated users to the home page."""
    if current_user is not None:
        return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    return render(request, "auth/login.html", headers=NO_STORE_HEADERS)


@router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    email: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
):
    """Validate CSRF, authenticate credentials, and establish a signed user session."""
    if not validate_csrf(request, csrf_token):
        return render(
            request,
            "auth/login.html",
            {
                "error": "Güvenlik doğrulaması başarısız oldu. Lütfen tekrar deneyin.",
                "email_value": email.strip(),
            },
            status_code=status.HTTP_403_FORBIDDEN,
            headers=NO_STORE_HEADERS,
        )

    user = await authenticate_user(db, email, password)
    if user is None:
        return render(
            request,
            "auth/login.html",
            {
                "error": INVALID_CREDENTIALS_MESSAGE,
                "email_value": email.strip(),
            },
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers=NO_STORE_HEADERS,
        )

    request.session.clear()
    request.session["user_id"] = user.id
    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/logout")
async def logout(
    request: Request,
    csrf_token: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Validate CSRF, clear the active session, and redirect to the home page."""
    if not validate_csrf(request, csrf_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Geçersiz güvenlik doğrulaması.",
        )

    request.session.clear()
    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
