"""UC8 Teslimi İşaretle: teslim kodunu doğrulama ve hatalı deneme kilidi (İsterler 4.9).

Girilen kod dönüş değerinde, hata iletisinde ya da günlükte yer almaz (NFR-5.2.6).
"""

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import UNEXPECTED_ERROR_MESSAGE, is_db_connection_error
from app.models.delivery_codes import DeliveryCode
from app.models.memberships import Membership
from app.models.notifications import Notification
from app.models.orders import Order
from app.models.users import User
from app.permissions import ROLE_CONSUMER, STATUS_ACTIVE
from app.services import harvest_lists as harvest_service
from app.services.delivery import DELIVERY_CODE_LENGTH, hash_delivery_code
from app.services.orders import ORDER_STATUS_PICKED_UP, ORDER_STATUS_READY_FOR_PICKUP

logger = logging.getLogger(__name__)

PICKUP_OPENED_MESSAGE = "Bölme açıldı."
CODE_FORMAT_MESSAGE = f"Teslim kodu {DELIVERY_CODE_LENGTH} haneli bir sayıdır."
# Doğrulanamayan her kodda aynı ileti; neden belirtilmez (FR-4.9.11).
CODE_REJECTED_MESSAGE = "Teslim kodu doğrulanamadı. Kodu kontrol edip yeniden deneyin."

# Giriş kilidinden ayrı sayaç ve ayrı sınırlar (K-027).
MAX_FAILED_PICKUP_ATTEMPTS = 5
PICKUP_LOCKOUT_DURATION = timedelta(minutes=15)

# \d değil: ASCII dışı rakamları da kabul ederdi.
_CODE_RE = re.compile(rf"[0-9]{{{DELIVERY_CODE_LENGTH}}}")


@dataclass(slots=True)
class PickupResult:
    rejection_message: str | None = None
    error: str | None = None

    @property
    def is_success(self) -> bool:
        return self.rejection_message is None and self.error is None


async def _lock_user(db: AsyncSession, user_id: int):
    """Kullanıcı satırını kilitler: aynı kullanıcının denemeleri sırayla işlenir."""
    return (
        await db.execute(
            select(User.failed_pickup_count, User.pickup_locked_until)
            .where(User.id == user_id)
            .with_for_update()
        )
    ).one_or_none()


async def _save_attempts(
    db: AsyncSession, *, user_id: int, count: int, locked_until: datetime | None = None
) -> None:
    await db.execute(
        update(User)
        .where(User.id == user_id)
        .values(failed_pickup_count=count, pickup_locked_until=locked_until)
        .execution_options(synchronize_session=False)
    )


async def _lock_matching_code(db: AsyncSession, *, user_id: int, code: str, now: datetime):
    """Kullanıcının teslimata hazır siparişiyle eşleşen geçerli kodu ve siparişini kilitler.

    Sahiplik require_order_owner ile aynıdır: siparişin üyeliği kullanıcının aktif
    Tüketici üyeliğidir. Başkasının siparişi koşula takılır ve kilitlenmez (K-031).
    Bitiş anı dolmuş sayılır (FR-4.9.19, FR-4.10.17).
    """
    return (
        await db.execute(
            select(DeliveryCode.id, DeliveryCode.order_id)
            .join(Order, Order.id == DeliveryCode.order_id)
            .join(Membership, Membership.id == Order.consumer_membership_id)
            .where(
                DeliveryCode.code_hash == hash_delivery_code(code),
                DeliveryCode.used_at.is_(None),
                DeliveryCode.expires_at > now,
                Order.status == ORDER_STATUS_READY_FOR_PICKUP,
                Membership.user_id == user_id,
                Membership.role == ROLE_CONSUMER,
                Membership.status == STATUS_ACTIVE,
            )
            .with_for_update(of=[DeliveryCode, Order])
        )
    ).one_or_none()


async def _clear_notification_code(db: AsyncSession, *, order_id: int) -> None:
    """Kullanılan kodun okunabilir tek kopyasını siler (FR-4.9.20, K-029)."""
    await db.execute(
        update(Notification)
        .where(Notification.order_id == order_id)
        .values(delivery_code=None)
        .execution_options(synchronize_session=False)
    )


async def verify_delivery_code(
    db: AsyncSession, *, user_id: int, code: str, now: datetime | None = None
) -> PickupResult:
    """Teslimata hazır → teslim edildi; kod tek kullanımlıktır (FR-4.9.4 – FR-4.9.19).

    Durum, kodun kullanım zamanı, bildirimdeki kodun silinmesi ve sayacın sıfırlanması
    tek işlemdedir (FR-4.9.10). Aynı kodla eşzamanlı ikinci istek kullanıcı satırında
    bekler, sonra kullanılmış kodu bulamaz (FR-4.9.18). Kilit sırası users →
    delivery_codes/orders → notifications.
    """
    now = now or harvest_service.utc_now()
    try:
        user = await _lock_user(db, user_id)
        if user is None:
            await db.rollback()
            return PickupResult(error=UNEXPECTED_ERROR_MESSAGE)

        failed_count = user.failed_pickup_count
        if user.pickup_locked_until is not None:
            if user.pickup_locked_until > now:
                # Biçime bakılmadan ret; sayaç artmaz, kilit uzamaz (FR-4.9.14).
                await db.rollback()
                return PickupResult(rejection_message=CODE_REJECTED_MESSAGE)
            failed_count = 0
            await _save_attempts(db, user_id=user_id, count=0)

        if _CODE_RE.fullmatch(code) is None:
            # Deneme sayılmaz (FR-4.9.4); yazılmışsa yalnız biten kilidin sıfırlaması kalır.
            await db.commit()
            return PickupResult(rejection_message=CODE_FORMAT_MESSAGE)

        match = await _lock_matching_code(db, user_id=user_id, code=code, now=now)
        if match is None:
            failed_count += 1
            is_locked = failed_count >= MAX_FAILED_PICKUP_ATTEMPTS
            await _save_attempts(
                db,
                user_id=user_id,
                count=failed_count,
                locked_until=now + PICKUP_LOCKOUT_DURATION if is_locked else None,
            )
            await db.commit()
            return PickupResult(rejection_message=CODE_REJECTED_MESSAGE)

        await db.execute(
            update(Order)
            .where(Order.id == match.order_id)
            .values(status=ORDER_STATUS_PICKED_UP, picked_up_at=now)
            .execution_options(synchronize_session=False)
        )
        await db.execute(
            update(DeliveryCode)
            .where(DeliveryCode.id == match.id)
            .values(used_at=now)
            .execution_options(synchronize_session=False)
        )
        await _save_attempts(db, user_id=user_id, count=0)
        await _clear_notification_code(db, order_id=match.order_id)
        await db.commit()
    except SQLAlchemyError as exc:
        await db.rollback()
        if is_db_connection_error(exc):
            # The handler turns this into 503 (FR-4.10.22).
            raise
        # Yalnız tür: hata metni sorgu parametrelerini içerebilir.
        logger.warning("Pickup verification database error: %s", type(exc).__name__)
        return PickupResult(error=UNEXPECTED_ERROR_MESSAGE)
    return PickupResult()
