"""UC7 Teslim Listesini Oluştur: Tüketicinin uygulama içi bildirimleri (İsterler 4.8).

Teslim kodu yalnız bildirim sahibinin sayfasına gider; burada günlüğe hiçbir şey
yazılmaz (FR-4.8.17, NFR-5.2.6). Veritabanı hataları ortak işleyicilere bırakılır.
"""

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.groups import Group
from app.models.harvest_lists import HarvestList
from app.models.notifications import Notification
from app.models.orders import Order
from app.services import harvest_lists as harvest_service
from app.services.applications import format_datetime_tr

NO_NOTIFICATIONS_MESSAGE = "Henüz bildiriminiz yok."


async def list_user_notifications(db: AsyncSession, *, user_id: int) -> list[dict]:
    """Kullanıcının kendi bildirimleri, en yeni üstte (FR-4.8.23).

    Teslim noktası grubun kaydından, bitiş zamanı siparişten okunur (FR-4.8.16).
    """
    rows = (
        await db.execute(
            select(
                Notification.id,
                Notification.delivery_code,
                Notification.read_at,
                Order.pickup_deadline,
                Group.pickup_point,
            )
            .join(Order, Order.id == Notification.order_id)
            .join(HarvestList, HarvestList.id == Order.harvest_list_id)
            .join(Group, Group.id == HarvestList.group_id)
            .where(Notification.user_id == user_id)
            .order_by(Notification.created_at.desc(), Notification.id.desc())
        )
    ).all()
    return [
        {
            "id": row.id,
            "pickup_point": row.pickup_point,
            "delivery_code": row.delivery_code,
            "deadline_label": (
                format_datetime_tr(row.pickup_deadline) if row.pickup_deadline is not None else None
            ),
            "is_read": row.read_at is not None,
        }
        for row in rows
    ]


async def count_unread(db: AsyncSession, *, user_id: int) -> int:
    """Kullanıcının okunmamış bildirim sayısı (FR-4.8.22, FR-4.8.25)."""
    return await db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.user_id == user_id, Notification.read_at.is_(None))
    )


async def mark_read(db: AsyncSession, *, notification_id: int, user_id: int) -> None:
    """Bildirimi okundu yapar; zaten okunmuşsa ilk okunma zamanı korunur (FR-4.8.24)."""
    await db.execute(
        update(Notification)
        .where(
            Notification.id == notification_id,
            Notification.user_id == user_id,
            Notification.read_at.is_(None),
        )
        .values(read_at=harvest_service.utc_now())
        .execution_options(synchronize_session=False)
    )
    await db.commit()
