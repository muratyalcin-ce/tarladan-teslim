from app.routers.applications import router as applications_router
from app.routers.auth import router as auth_router
from app.routers.delivery import router as delivery_router
from app.routers.groups import router as groups_router
from app.routers.guide import router as guide_router
from app.routers.harvest_lists import router as harvest_lists_router
from app.routers.legal import router as legal_router
from app.routers.memberships import router as memberships_router
from app.routers.notifications import router as notifications_router
from app.routers.orders import router as orders_router
from app.routers.pickup import router as pickup_router

__all__ = [
    "applications_router",
    "auth_router",
    "delivery_router",
    "groups_router",
    "guide_router",
    "harvest_lists_router",
    "legal_router",
    "memberships_router",
    "notifications_router",
    "orders_router",
    "pickup_router",
]
