from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.csrf import get_csrf_token
from app.session import get_current_user

BASE_DIR = Path(__file__).resolve().parent

templates = Jinja2Templates(directory=BASE_DIR / "templates")


def render(
    request: Request,
    name: str,
    context: dict | None = None,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
):
    data = {
        "app_name": "Tarladan Teslim",
        "current_user": get_current_user(request),
        # Set by CurrentUserMiddleware; None when it was not counted.
        "unread_count": getattr(request.state, "unread_count", None),
        "csrf_token": get_csrf_token(request),
        "messages": [],
    }
    if context:
        data.update(context)
    return templates.TemplateResponse(
        request,
        name,
        data,
        status_code=status_code,
        headers=headers,
    )
