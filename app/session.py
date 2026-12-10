from fastapi import FastAPI, Request, status
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import Response

from app.config import get_settings
from app.db import SessionLocal
from app.models.users import User

SESSION_COOKIE_NAME = "tarladan_session"
SESSION_MAX_AGE_SECONDS = 30 * 24 * 60 * 60


class CurrentUserMiddleware(BaseHTTPMiddleware):
    """Load the authenticated active user from the signed session onto request.state.

    The user's unread notification count for the top bar is loaded with it on every
    request except static files (FR-4.8.22).
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.state.current_user = None
        request.state.unread_count = None
        user_id = request.session.get("user_id")

        if isinstance(user_id, int) and not isinstance(user_id, bool):
            # Imported here: the service imports app.errors, which is circular (see below).
            from app.services.notifications import count_unread

            unread_count = None
            # Exceptions raised here never reach the app's exception handlers
            # (BaseHTTPMiddleware sits outside them), so connection errors are
            # turned into the 503 response here (FR-4.10.22).
            try:
                async with SessionLocal() as db:
                    user = await db.get(User, user_id)
                    if (
                        user is not None
                        and user.is_active
                        and not request.url.path.startswith("/static/")
                    ):
                        unread_count = await count_unread(db, user_id=user.id)
            except Exception as exc:
                # Imported here: app.errors -> app.templating -> app.session is circular.
                from app.errors import (
                    CONNECTION_ERROR_MESSAGE,
                    is_db_connection_error,
                    render_error,
                )

                if not is_db_connection_error(exc):
                    raise
                return render_error(
                    request,
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    CONNECTION_ERROR_MESSAGE,
                )
            if user is not None and user.is_active:
                request.state.current_user = user
                request.state.unread_count = unread_count
            else:
                request.session.pop("user_id", None)
        elif user_id is not None:
            request.session.pop("user_id", None)

        return await call_next(request)


def configure_session_middleware(app: FastAPI) -> None:
    """Register CurrentUserMiddleware inside SessionMiddleware on the FastAPI app."""
    settings = get_settings()
    app.add_middleware(CurrentUserMiddleware)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        session_cookie=SESSION_COOKIE_NAME,
        max_age=SESSION_MAX_AGE_SECONDS,
        same_site="lax",
        https_only=settings.session_cookie_secure,
    )


def get_current_user(request: Request) -> User | None:
    """Return the authenticated user for the current request, or None."""
    return getattr(request.state, "current_user", None)
