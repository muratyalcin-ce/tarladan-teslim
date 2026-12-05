from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.csrf import validate_csrf
from app.db import get_session
from app.models.users import User
from app.security import get_safe_next_url, resolve_next_url
from app.services.auth import INVALID_CREDENTIALS_MESSAGE, authenticate_user, register_user
from app.session import get_current_user
from app.templating import render

router = APIRouter()

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
CSRF_ERROR_MESSAGE = "Güvenlik doğrulaması başarısız oldu. Lütfen tekrar deneyin."
_TRUTHY_FORM_VALUES = {"1", "true", "on", "yes"}


def _is_checked(value: str) -> bool:
    return value.strip().lower() in _TRUTHY_FORM_VALUES


@router.get("/register", response_class=HTMLResponse)
async def register_page(
    request: Request,
    current_user: Annotated[User | None, Depends(get_current_user)],
    next_param: Annotated[str | None, Query(alias="next")] = None,
):
    """Render the registration form or redirect authenticated users to the home page."""
    if current_user is not None:
        return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    safe_next = get_safe_next_url(next_param)
    context = {"next_url": safe_next} if safe_next else None
    return render(request, "auth/register.html", context, headers=NO_STORE_HEADERS)


@router.post("/register", response_class=HTMLResponse)
async def register_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User | None, Depends(get_current_user)],
    display_name: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
    password_confirm: Annotated[str, Form()] = "",
    kvkk_accepted: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
    next_form: Annotated[str, Form(alias="next")] = "",
):
    """Validate CSRF and input, create the user account, and start a signed session."""
    accepted = _is_checked(kvkk_accepted)
    safe_next = get_safe_next_url(next_form)
    preserved = {
        "display_name_value": display_name.strip(),
        "email_value": email.strip(),
        "kvkk_accepted": accepted,
        **({"next_url": safe_next} if safe_next else {}),
    }

    if not validate_csrf(request, csrf_token):
        return render(
            request,
            "auth/register.html",
            {
                **preserved,
                "error": CSRF_ERROR_MESSAGE,
            },
            status_code=status.HTTP_403_FORBIDDEN,
            headers=NO_STORE_HEADERS,
        )

    if current_user is not None:
        return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

    result = await register_user(
        db,
        display_name=display_name,
        email=email,
        password=password,
        password_confirm=password_confirm,
        kvkk_accepted=accepted,
    )
    if not result.is_success or result.user is None:
        status_code = (
            status.HTTP_409_CONFLICT
            if result.duplicate_email
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        summary_error = (
            next(iter(result.field_errors.values()))
            if len(result.field_errors) == 1
            else "Lütfen formdaki hatalı alanları kontrol edip tekrar deneyin."
        )
        return render(
            request,
            "auth/register.html",
            {
                **preserved,
                "error": summary_error,
                "field_errors": result.field_errors,
            },
            status_code=status_code,
            headers=NO_STORE_HEADERS,
        )

    request.session.clear()
    request.session["user_id"] = result.user.id
    return RedirectResponse(
        url=resolve_next_url(safe_next),
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/login", response_class=HTMLResponse)
async def login_page(
    request: Request,
    current_user: Annotated[User | None, Depends(get_current_user)],
    next_param: Annotated[str | None, Query(alias="next")] = None,
):
    """Render the login form or redirect authenticated users to the target or home page."""
    safe_next = get_safe_next_url(next_param)
    if current_user is not None:
        return RedirectResponse(url=safe_next or "/", status_code=status.HTTP_303_SEE_OTHER)
    context = {"next_url": safe_next} if safe_next else None
    return render(request, "auth/login.html", context, headers=NO_STORE_HEADERS)


@router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    email: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
    csrf_token: Annotated[str, Form()] = "",
    next_form: Annotated[str, Form(alias="next")] = "",
):
    """Validate CSRF, authenticate credentials, and establish a signed user session."""
    raw_next = next_form or request.query_params.get("next", "")
    safe_next = get_safe_next_url(raw_next)
    next_context = {"next_url": safe_next} if safe_next else {}

    if not validate_csrf(request, csrf_token):
        return render(
            request,
            "auth/login.html",
            {
                "error": CSRF_ERROR_MESSAGE,
                "email_value": email.strip(),
                **next_context,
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
                **next_context,
            },
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers=NO_STORE_HEADERS,
        )

    request.session.clear()
    request.session["user_id"] = user.id
    return RedirectResponse(
        url=resolve_next_url(safe_next),
        status_code=status.HTTP_303_SEE_OTHER,
    )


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
