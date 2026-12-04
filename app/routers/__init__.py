from app.routers.auth import router as auth_router
from app.routers.groups import router as groups_router
from app.routers.legal import router as legal_router
from app.routers.memberships import router as memberships_router

__all__ = ["auth_router", "groups_router", "legal_router", "memberships_router"]
