"""UC7 Teslim Listesini Oluştur: "teslim noktasına bırakıldı" işareti, teslim kodu ve
bildirim kaydı (İsterler 4.8).

Okunabilir kod yalnız Tüketicinin bildirim kaydına yazılır; dönüş değerinde, hata
iletisinde ya da günlükte yer almaz (FR-4.8.14, FR-4.8.17, NFR-5.2.6).
"""

import hashlib
import hmac
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.errors import UNEXPECTED_ERROR_MESSAGE, is_db_connection_error
from app.models.delivery_codes import DeliveryCode
from app.models.groups import Group
from app.models.harvest_lists import HarvestList
from app.models.memberships import Membership
from app.models.notifications import Notification
from app.models.orders import Order
from app.services import harvest_lists as harvest_service
from app.services.orders import (
    ORDER_STATUS_PAID,
    ORDER_STATUS_PENDING_PAYMENT,
    ORDER_STATUS_PICKED_UP,
    ORDER_STATUS_READY_FOR_PICKUP,
    OrderCancelError,
    cancel_expired_orders,
    is_pending_order_expired,
)

logger = logging.getLogger(__name__)

ORDER_NOT_PAID_MESSAGE = "Bu sipariş ödenmediği için teslim noktasına bırakılamaz."
ALREADY_READY_MESSAGE = "Bu sipariş zaten teslim noktasına bırakıldı."

DELIVERY_CODE_LENGTH = 6
MAX_CODE_ATTEMPTS = 5
ACTIVE_CODE_HASH_INDEX = "uq_delivery_codes_active_code_hash"


def generate_delivery_code() -> str:
    """6 haneli rastgele kod; baştaki sıfırlar korunur (FR-4.8.11)."""
    return f"{secrets.randbelow(10**DELIVERY_CODE_LENGTH):0{DELIVERY_CODE_LENGTH}d}"


def hash_delivery_code(code: str) -> str:
    """Kodun anahtarlı tek yönlü özeti (FR-4.8.14).

    6 haneli kodun düz özeti bütün kodlar denenerek çözülebilir; HMAC bunun için
    uygulamanın gizli anahtarını da gerektirir.
    """
    key = get_settings().session_secret.encode()
    return hmac.new(key, code.encode(), hashlib.sha256).hexdigest()


@dataclass(slots=True)
class ReadyResult:
    conflict_message: str | None = None
    error: str | None = None

    @property
    def is_success(self) -> bool:
        return self.conflict_message is None and self.error is None


def ready_conflict_message(status: str) -> str | None:
    """İşaretleme 409 mu? Ödenmemiş/iptal ya da zaten bırakılmış (FR-4.8.9, FR-4.8.20)."""
    if status == ORDER_STATUS_PAID:
        return None
    if status in (ORDER_STATUS_READY_FOR_PICKUP, ORDER_STATUS_PICKED_UP):
        return ALREADY_READY_MESSAGE
    return ORDER_NOT_PAID_MESSAGE


async def _lock_order(db: AsyncSession, order_id: int):
    """Yalnız sipariş satırını kilitler; durumunu, oluşturulma zamanını ve liste bilgisini okur."""
    return (
        await db.execute(
            select(
                Order.status,
                Order.created_at,
                HarvestList.status.label("list_status"),
                HarvestList.order_deadline,
            )
            .join(HarvestList, HarvestList.id == Order.harvest_list_id)
            .where(Order.id == order_id)
            .with_for_update(of=Order)
        )
    ).one_or_none()


async def _read_pickup_target(db: AsyncSession, order_id: int):
    """Siparişin Tüketicisi ve grubun o anki alma süresi.

    Kilitten sonra ayrı sorgudur: kilit beklenirken değişen grup ayarı da görülür
    (FR-4.2.24).
    """
    return (
        await db.execute(
            select(Membership.user_id, Group.pickup_window_days)
            .select_from(Order)
            .join(Membership, Membership.id == Order.consumer_membership_id)
            .join(HarvestList, HarvestList.id == Order.harvest_list_id)
            .join(Group, Group.id == HarvestList.group_id)
            .where(Order.id == order_id)
        )
    ).one()


async def _is_code_in_use(db: AsyncSession, code_hash: str) -> bool:
    """Kullanılmamış bir kod aynı özete sahip mi (FR-4.8.12)?"""
    existing = await db.scalar(
        select(DeliveryCode.id).where(
            DeliveryCode.code_hash == code_hash, DeliveryCode.used_at.is_(None)
        )
    )
    return existing is not None


def _is_active_code_violation(exc: IntegrityError) -> bool:
    diag = getattr(exc.orig, "diag", None)
    return getattr(diag, "constraint_name", None) == ACTIVE_CODE_HASH_INDEX


async def _create_delivery_code(
    db: AsyncSession, *, order_id: int, expires_at: datetime
) -> str | None:
    """Kodu üretir, özetini yazar ve kodu döndürür; bütün denemeler çakışırsa None.

    Ön kontrol ile yazma arasında başka bir işlem aynı kodu kaydedebilir. Bunu kısmi
    benzersiz indeks yakalar; savepoint yalnız o INSERT'i geri alır, sipariş kilidi ve
    durum güncellemesi korunur (FR-4.8.12, FR-4.10.14).
    """
    for _ in range(MAX_CODE_ATTEMPTS):
        code = generate_delivery_code()
        code_hash = hash_delivery_code(code)
        if await _is_code_in_use(db, code_hash):
            continue
        try:
            async with db.begin_nested():
                await db.execute(
                    insert(DeliveryCode).values(
                        order_id=order_id, code_hash=code_hash, expires_at=expires_at
                    )
                )
        except IntegrityError as exc:
            if not _is_active_code_violation(exc):
                raise
            continue
        return code
    return None


async def _create_notification(db: AsyncSession, *, user_id: int, order_id: int, code: str) -> None:
    """Tüketicinin bildirim kaydı; teslim noktası ve alma süresi siparişten okunur (FR-4.8.16)."""
    await db.execute(
        insert(Notification).values(user_id=user_id, order_id=order_id, delivery_code=code)
    )


async def mark_order_ready(
    db: AsyncSession, *, order_id: int, now: datetime | None = None
) -> ReadyResult:
    """Ödendi → teslimata hazır; alma süresi, kod ve bildirim tek işlemde (FR-4.8.19).

    Sipariş satırı kilitlidir: eşzamanlı ikinci istek bekler, sonra 409 alır ve yeni
    kod üretilmez (FR-4.8.20). Ödeme süresi (30 dk ya da liste sonu) dolmuşsa ödeme
    bekleyen sipariş önce iptal edilir. Kilit sırası orders → diğerleri.
    """
    now = now or harvest_service.utc_now()
    try:
        row = await _lock_order(db, order_id)
        if row is None:
            await db.rollback()
            return ReadyResult(error=UNEXPECTED_ERROR_MESSAGE)

        if row.status == ORDER_STATUS_PENDING_PAYMENT and is_pending_order_expired(
            order_created_at=row.created_at,
            list_status=row.list_status,
            order_deadline=row.order_deadline,
            now=now,
        ):
            # Aynı işlemde çalışır (kilit bizdedir) ve commit eder.
            await cancel_expired_orders(db, order_id=order_id, now=now)
            return ReadyResult(conflict_message=ORDER_NOT_PAID_MESSAGE)

        conflict = ready_conflict_message(row.status)
        if conflict is not None:
            await db.rollback()
            return ReadyResult(conflict_message=conflict)

        target = await _read_pickup_target(db, order_id)
        pickup_deadline = now + timedelta(days=target.pickup_window_days)
        await db.execute(
            update(Order)
            .where(Order.id == order_id, Order.status == ORDER_STATUS_PAID)
            .values(
                status=ORDER_STATUS_READY_FOR_PICKUP,
                ready_at=now,
                pickup_deadline=pickup_deadline,
            )
            .execution_options(synchronize_session=False)
        )
        code = await _create_delivery_code(db, order_id=order_id, expires_at=pickup_deadline)
        if code is None:
            await db.rollback()
            logger.warning("Delivery code could not be generated: all attempts collided")
            return ReadyResult(error=UNEXPECTED_ERROR_MESSAGE)
        await _create_notification(db, user_id=target.user_id, order_id=order_id, code=code)
        await db.commit()
    except OrderCancelError:
        return ReadyResult(error=UNEXPECTED_ERROR_MESSAGE)
    except SQLAlchemyError as exc:
        await db.rollback()
        if is_db_connection_error(exc):
            # The handler turns this into 503 (FR-4.10.22).
            raise
        # Yalnız tür: hata metni sorgu parametrelerini, yani kodu içerebilir.
        logger.warning("Order ready database error: %s", type(exc).__name__)
        return ReadyResult(error=UNEXPECTED_ERROR_MESSAGE)
    return ReadyResult()
