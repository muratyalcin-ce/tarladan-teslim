from fastapi import FastAPI, Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import Response

from app.config import get_settings
from app.db import SessionLocal
from app.models.users import User

SESSION_COOKIE_NAME = "tarladan_session"
SESSION_MAX_AGE_SECONDS = 30 * 24 * 60 * 60


class CurrentUserMiddleware(BaseHTTPMiddleware):
    """Load the authenticated active user from the signed session onto request.state."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.state.current_user = None
        user_id = request.session.get("user_id")

        if isinstance(user_id, int) and not isinstance(user_id, bool):
            async with SessionLocal() as db:
                user = await db.get(User, user_id)
            if user is not None and user.is_active:
                request.state.current_user = user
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
