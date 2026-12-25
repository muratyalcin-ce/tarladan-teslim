import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import engine, get_session
from app.errors import register_exception_handlers
from app.routers import (
    applications_router,
    auth_router,
    delivery_router,
    groups_router,
    guide_router,
    harvest_lists_router,
    legal_router,
    memberships_router,
    notifications_router,
    orders_router,
    pickup_router,
)
from app.routers.orders import run_read_time_cancel
from app.services.dashboard import get_home_dashboard
from app.services.groups import list_user_groups
from app.session import configure_session_middleware, get_current_user
from app.templating import render

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    yield
    await engine.dispose()


app = FastAPI(title="Tarladan Teslim", lifespan=lifespan)
configure_session_middleware(app)
register_exception_handlers(app)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
app.include_router(auth_router)
app.include_router(groups_router)
app.include_router(memberships_router)
app.include_router(legal_router)
app.include_router(guide_router)
app.include_router(applications_router)
app.include_router(harvest_lists_router)
app.include_router(orders_router)
app.include_router(delivery_router)
app.include_router(notifications_router)
app.include_router(pickup_router)


@app.get("/", response_class=HTMLResponse)
async def index(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
) -> HTMLResponse:
    current_user = get_current_user(request)
    dashboard = None
    if current_user is not None:
        user_id = current_user.id
        # Kalan miktarlar gösterilmeden önce kullanıcının gruplarındaki süresi dolanları iptal et.
        for group in await list_user_groups(db, user_id=user_id):
            await run_read_time_cancel(db, group_id=group["group_id"])
        dashboard = await get_home_dashboard(db, user_id=user_id)
    return render(request, "index.html", {"dashboard": dashboard})


@app.get("/hello", response_class=HTMLResponse)
async def hello(request: Request, name: str = "world") -> HTMLResponse:
    return render(
        request,
        "partials/greeting.html",
        {"name": name.strip() or "world"},
    )


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/readyz")
async def readyz() -> dict[str, str]:
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("Database readiness check failed: %s", exc)
        raise HTTPException(status_code=503, detail="database unavailable") from exc

    return {"status": "ok", "database": "ok"}
