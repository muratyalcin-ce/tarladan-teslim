from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.templating import render

router = APIRouter()


@router.get("/kvkk", response_class=HTMLResponse)
async def kvkk_page(request: Request) -> HTMLResponse:
    """Render the public KVKK disclosure page."""
    return render(request, "legal/kvkk.html")
