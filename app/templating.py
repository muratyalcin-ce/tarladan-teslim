from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

BASE_DIR = Path(__file__).resolve().parent

templates = Jinja2Templates(directory=BASE_DIR / "templates")


def render(
    request: Request,
    name: str,
    context: dict | None = None,
    status_code: int = 200,
):
    data = {
        "app_name": "Tarladan Teslim",
        "current_user": None,
        "messages": [],
    }
    if context:
        data.update(context)
    return templates.TemplateResponse(
        request,
        name,
        data,
        status_code=status_code,
    )
