"""UC5 Ön Sipariş Ver: sipariş, simüle ödeme, Siparişlerim ve okuma anında iptal (İsterler 4.6)."""

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.errors import UNEXPECTED_ERROR_MESSAGE, is_db_connection_error
from app.models.catalog_products import CatalogProduct
from app.models.harvest_list_items import HarvestListItem
from app.models.harvest_lists import HarvestList
from app.models.memberships import Membership
from app.models.order_items import OrderItem
from app.models.orders import Order
from app.models.users import User
from app.permissions import (
    LIST_STATUS_PUBLISHED,
    ROLE_CONSUMER,
    STATUS_ACTIVE,
)
from app.services.applications import format_datetime_tr
from app.services.harvest_lists import format_order_deadline, format_price_tr

logger = logging.getLogger(__name__)

ORDER_STATUS_PENDING_PAYMENT = "pending_payment"
ORDER_STATUS_PAID = "paid"
ORDER_STATUS_READY_FOR_PICKUP = "ready_for_pickup"
ORDER_STATUS_PICKED_UP = "picked_up"
ORDER_STATUS_CANCELLED = "cancelled"
PAYMENT_STATUS_UNPAID = "unpaid"
PAYMENT_STATUS_PAID = "paid"

# Durum metinleri (FR-4.6.27); büyük/küçük harf hasat listesi etiketleriyle aynı düzende.
ORDER_STATUS_LABELS: dict[str, str] = {
    ORDER_STATUS_PENDING_PAYMENT: "Ödeme bekliyor",
    ORDER_STATUS_PAID: "Ödendi",
    ORDER_STATUS_READY_FOR_PICKUP: "Teslimata hazır",
    ORDER_STATUS_PICKED_UP: "Teslim edildi",
    ORDER_STATUS_CANCELLED: "İptal edildi",
}
ORDER_STATUS_LABEL_NOT_PICKED_UP = "Alınmadı"

# Ödenmiş sipariş (UC6): ödendi, teslimata hazır, teslim edildi. "Alınmadı" ayrı bir
# durum değildir; ready_for_pickup olarak kalır ve okunurken etiketlenir, yani buradadır.
PAID_ORDER_STATUSES = (ORDER_STATUS_PAID, ORDER_STATUS_READY_FOR_PICKUP, ORDER_STATUS_PICKED_UP)
NO_PAID_ORDERS_MESSAGE = "Bu listede ödenmiş sipariş yok."
NO_UNCOLLECTED_ORDERS_MESSAGE = "Alınmadı durumunda sipariş yok."

# Ödenmemiş sipariş kuralları: ödeme süresi ve liste başına ödenmemiş sipariş sınırı.
PAYMENT_WINDOW = timedelta(minutes=30)
MAX_UNPAID_ORDERS_PER_LIST = 2
UNPAID_ORDER_STATUSES = (ORDER_STATUS_PENDING_PAYMENT, ORDER_STATUS_CANCELLED)
UNPAID_ORDER_LIMIT_MESSAGE = (
    f"Bu listede ödenmemiş {MAX_UNPAID_ORDERS_PER_LIST} siparişiniz olduğu için "
    "yeni sipariş veremezsiniz."
)

# Bitişe bu kadar ya da daha az kalınca hatırlatma gösterilir (FR-4.9.23).
PICKUP_REMINDER_WINDOW = timedelta(hours=24)
PICKUP_REMINDER_MESSAGE = "Hatırlatma: alma süresi {deadline} tarihinde bitiyor."

# PostgreSQL ICU Türkçe sıralaması (Ç, Ğ, İ, Ö, Ş, Ü doğru yerde); yalnız sorguda verilir.
TURKISH_COLLATION = "tr-TR-x-icu"

ALREADY_PAID_MESSAGE = "Bu siparişin ödemesi zaten yapıldı."
ORDER_CANCELLED_MESSAGE = "Bu sipariş iptal edildi."
NO_ORDERS_MESSAGE = "Henüz siparişiniz yok."
PAYMENT_SIMULATION_MESSAGE = "Bu ödeme adımı bir simülasyondur. Kart bilgisi istenmez."

ORDER_CLOSED_MESSAGE = "Son sipariş zamanı geçtiği için bu listeye sipariş verilemez."
ORDER_QUANTITY_INVALID_MESSAGE = "Miktar 0 ya da pozitif bir tam sayı olmalıdır."
ORDER_NO_QUANTITY_MESSAGE = "Sipariş vermek için en az bir ürünün miktarını girin."
ORDER_ACK_REQUIRED_MESSAGE = "Sipariş vermek için cayma hakkı olmadığını onaylayın."
ORDER_STOCK_MESSAGE = "En çok {quantity} {unit} sipariş verebilirsiniz."

ACK_FIELD = "withdrawal_ack"
_QUANTITY_FIELD_PREFIX = "quantity_"
_QUANTITY_RE = re.compile(r"^\d+$", re.ASCII)
_MAX_QUANTITY_LENGTH = 20
_CENT = Decimal("0.01")


def quantity_field(item_id: int) -> str:
    """Form field name of an item's quantity (quantity_{item_id})."""
    return f"{_QUANTITY_FIELD_PREFIX}{item_id}"


def stock_message(quantity: int, unit: str) -> str:
    return ORDER_STOCK_MESSAGE.format(quantity=quantity, unit=unit)


def parse_order_quantity(raw: str) -> tuple[int | None, str | None]:
    """Parse an order quantity: blank is 0, otherwise a non-negative whole number (FR-4.6.9)."""
    cleaned = raw.strip()
    if not cleaned:
        return 0, None
    if len(cleaned) > _MAX_QUANTITY_LENGTH or not _QUANTITY_RE.match(cleaned):
        return None, ORDER_QUANTITY_INVALID_MESSAGE
    return int(cleaned), None


@dataclass(slots=True)
class OrderForm:
    """Submitted order form: raw values to show back, valid quantities, errors."""

    values: dict[str, str] = field(default_factory=dict)
    quantities: dict[int, int] = field(default_factory=dict)
    acknowledged: bool = False
    field_errors: dict[str, str] = field(default_factory=dict)
    error: str | None = None

    @property
    def has_errors(self) -> bool:
        return bool(self.field_errors) or self.error is not None


def parse_quantities(
    item_ids: list[int], values: Mapping[str, Any]
) -> tuple[dict[int, int], dict[str, str], dict[str, str]]:
    """Read the list's quantity fields (FR-4.6.9, FR-4.6.14).

    Returns the positive quantities by item id, the raw values for re-rendering,
    and field errors. Fields for other items and any client-side total are
    ignored. Shared by the full order form and the live-total endpoint.
    """
    quantities: dict[int, int] = {}
    raw_values: dict[str, str] = {}
    field_errors: dict[str, str] = {}

    for item_id in item_ids:
        name = quantity_field(item_id)
        raw = values.get(name, "")
        if not isinstance(raw, str):
            field_errors[name] = ORDER_QUANTITY_INVALID_MESSAGE
            continue
        raw_values[name] = raw.strip()
        quantity, error = parse_order_quantity(raw)
        if error is not None or quantity is None:
            field_errors[name] = error or ORDER_QUANTITY_INVALID_MESSAGE
        elif quantity > 0:
            quantities[item_id] = quantity

    return quantities, raw_values, field_errors


def parse_order_form(item_ids: list[int], form: Mapping[str, Any]) -> OrderForm:
    """Validate quantities and the withdrawal acknowledgement (FR-4.6.7 – FR-4.6.10).

    Only the given list's item ids are read; other quantity fields and any total
    sent with the form are ignored (FR-4.6.14).
    """
    result = OrderForm()
    result.quantities, result.values, result.field_errors = parse_quantities(item_ids, form)

    result.acknowledged = form.get(ACK_FIELD) == "1"
    if not result.acknowledged:
        result.field_errors[ACK_FIELD] = ORDER_ACK_REQUIRED_MESSAGE

    has_quantity_error = any(name != ACK_FIELD for name in result.field_errors)
    if not has_quantity_error and not result.quantities:
        result.error = ORDER_NO_QUANTITY_MESSAGE
    return result


async def list_order_items(db: AsyncSession, harvest_list_id: int) -> list[dict]:
    """Return the list's items as plain values for the order form (FR-4.6.5)."""
    result = await db.execute(
        select(
            HarvestListItem.id,
            HarvestListItem.unit,
            HarvestListItem.price,
            HarvestListItem.quantity_available,
            CatalogProduct.name,
        )
        .join(CatalogProduct, CatalogProduct.id == HarvestListItem.product_id)
        .where(HarvestListItem.harvest_list_id == harvest_list_id)
        .order_by(HarvestListItem.id)
    )
    return [
        {
            "id": row.id,
            "name": row.name,
            "unit": row.unit,
            "price": row.price,
            "price_label": format_price_tr(row.price),
            "quantity_available": row.quantity_available,
        }
        for row in result.all()
    ]


def compute_total(items: list[dict], quantities: Mapping[int, int]) -> Decimal:
    """Σ(quantity × unit price) of the given items, two decimals (FR-4.6.6, FR-4.6.14)."""
    total = Decimal("0.00")
    for item in items:
        quantity = quantities.get(item["id"], 0)
        if quantity > 0:
            total += (item["price"] * quantity).quantize(_CENT)
    return total


def _as_utc(value: datetime) -> datetime:
    """Treat a naive datetime as UTC, matching the existing formatter (K-034)."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def payment_deadline(created_at: datetime, order_deadline: datetime) -> datetime:
    """Ödeme sonu: sipariş oluşturulma + 30 dk ile listenin son sipariş zamanından erkeni."""
    return min(_as_utc(created_at) + PAYMENT_WINDOW, _as_utc(order_deadline))


def is_pending_order_expired(
    *,
    order_created_at: datetime,
    list_status: str,
    order_deadline: datetime,
    now: datetime,
) -> bool:
    """Ödeme bekleyen sipariş süresi doldu mu? Ödeme sonu sınır anında dolmuş sayılır.

    Liste son sipariş zamanı yalnız yayındaki listelerde uygulanır (mevcut davranış).
    """
    now = _as_utc(now)
    return _as_utc(order_created_at) + PAYMENT_WINDOW <= now or (
        list_status == LIST_STATUS_PUBLISHED and _as_utc(order_deadline) <= now
    )


async def count_unpaid_orders(
    db: AsyncSession, *, harvest_list_id: int, consumer_membership_id: int
) -> int:
    """Aynı listedeki, aynı tüketicinin ödenmemiş (bekleyen ya da iptal) sipariş sayısı."""
    count = await db.scalar(
        select(func.count(Order.id)).where(
            Order.harvest_list_id == harvest_list_id,
            Order.consumer_membership_id == consumer_membership_id,
            Order.status.in_(UNPAID_ORDER_STATUSES),
            Order.payment_status == PAYMENT_STATUS_UNPAID,
        )
    )
    return int(count or 0)


async def has_reached_unpaid_limit(
    db: AsyncSession, *, harvest_list_id: int, consumer_membership_id: int
) -> bool:
    """Tüketici bu listede en çok ödenmemiş sipariş sınırına ulaştı mı?"""
    return (
        await count_unpaid_orders(
            db,
            harvest_list_id=harvest_list_id,
            consumer_membership_id=consumer_membership_id,
        )
        >= MAX_UNPAID_ORDERS_PER_LIST
    )


async def _lock_membership(db: AsyncSession, consumer_membership_id: int) -> None:
    """Sipariş oluştururken tüketici üyeliğini kilitler; aynı tüketicinin eşzamanlı
    siparişleri sırayla sayılır ve ödenmemiş sipariş sınırı aşılmaz.

    Kilit, kalem kilitlerinden sonra alınır: mevcut kilit sırası korunur.
    """
    await db.execute(
        select(Membership.id).where(Membership.id == consumer_membership_id).with_for_update()
    )


@dataclass(slots=True)
class OrderResult:
    order_id: int | None = None
    field_errors: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    conflict: bool = False
    nothing_to_order: bool = False
    limit_reached: bool = False


async def _lock_items(
    db: AsyncSession, *, harvest_list_id: int, item_ids: list[int]
) -> list[tuple[HarvestListItem, str]]:
    """Lock the ordered items of the list in id order and read their current values.

    SELECT ... FOR UPDATE: a concurrent order on the same item waits here until
    this transaction ends, then reads the committed remaining quantity
    (FR-4.6.13). Locking in id order keeps multi-item orders deadlock-free.
    """
    result = await db.execute(
        select(HarvestListItem, CatalogProduct.name)
        .join(CatalogProduct, CatalogProduct.id == HarvestListItem.product_id)
        .where(
            HarvestListItem.harvest_list_id == harvest_list_id,
            HarvestListItem.id.in_(item_ids),
        )
        .order_by(HarvestListItem.id)
        .with_for_update(of=HarvestListItem)
        .execution_options(populate_existing=True)
    )
    return [(item, name) for item, name in result.all()]


async def _stock_conflict(
    db: AsyncSession, *, harvest_list_id: int, quantities: Mapping[int, int]
) -> OrderResult:
    """Read the current remaining quantities after a rollback and build the 409 messages.

    If no item is short (e.g. another constraint failed), every ordered item
    gets its current limit so the user still sees why nothing was saved.
    """
    rows = (
        await db.execute(
            select(
                HarvestListItem.id,
                HarvestListItem.unit,
                HarvestListItem.quantity_available,
            ).where(
                HarvestListItem.harvest_list_id == harvest_list_id,
                HarvestListItem.id.in_(list(quantities)),
            )
        )
    ).all()
    short = {
        quantity_field(row.id): stock_message(row.quantity_available, row.unit)
        for row in rows
        if quantities[row.id] > row.quantity_available
    }
    if not short:
        short = {
            quantity_field(row.id): stock_message(row.quantity_available, row.unit) for row in rows
        }
    return OrderResult(conflict=True, field_errors=short)


async def create_order(
    db: AsyncSession,
    *,
    harvest_list_id: int,
    consumer_membership_id: int,
    quantities: Mapping[int, int],
) -> OrderResult:
    """Create the order, its items and the stock decrease in one transaction (FR-4.6.11 – 4.6.16).

    A short item makes the whole order fail with 409 and nothing is saved. The
    total is computed here from the locked rows (FR-4.6.14); product name, unit
    and unit price are copied into the order items (FR-4.6.15).
    """
    item_ids = sorted(item_id for item_id, quantity in quantities.items() if quantity > 0)
    if not item_ids:
        return OrderResult(nothing_to_order=True)

    try:
        rows = await _lock_items(db, harvest_list_id=harvest_list_id, item_ids=item_ids)
        if not rows:
            # The items were removed from the list after the form was read.
            await db.rollback()
            return OrderResult(nothing_to_order=True)

        await _lock_membership(db, consumer_membership_id)
        if await has_reached_unpaid_limit(
            db,
            harvest_list_id=harvest_list_id,
            consumer_membership_id=consumer_membership_id,
        ):
            await db.rollback()
            return OrderResult(limit_reached=True)

        short = {
            quantity_field(item.id): stock_message(item.quantity_available, item.unit)
            for item, _ in rows
            if quantities[item.id] > item.quantity_available
        }
        if short:
            await db.rollback()
            return OrderResult(conflict=True, field_errors=short)

        lines: list[dict] = []
        total = Decimal("0.00")
        for item, name in rows:
            quantity = quantities[item.id]
            line_total = (item.price * quantity).quantize(_CENT)
            total += line_total
            item.quantity_available = item.quantity_available - quantity
            lines.append(
                {
                    "harvest_list_item_id": item.id,
                    "product_name": name,
                    "unit": item.unit,
                    "quantity": quantity,
                    "unit_price": item.price,
                    "line_total": line_total,
                }
            )

        order = Order(
            harvest_list_id=harvest_list_id,
            consumer_membership_id=consumer_membership_id,
            status=ORDER_STATUS_PENDING_PAYMENT,
            payment_status=PAYMENT_STATUS_UNPAID,
            total_amount=total,
            created_at=_now(),
        )
        db.add(order)
        await db.flush()
        order_id = order.id
        for line in lines:
            db.add(OrderItem(order_id=order_id, **line))
        await db.commit()
    except IntegrityError:
        await db.rollback()
        # E.g. the remaining-quantity CHECK constraint: same answer as a short item.
        logger.warning("Order creation integrity error")
        return await _stock_conflict(
            db,
            harvest_list_id=harvest_list_id,
            quantities={item_id: quantities[item_id] for item_id in item_ids},
        )
    except SQLAlchemyError as exc:
        await db.rollback()
        if is_db_connection_error(exc):
            # The handler turns this into 503 (FR-4.10.22).
            raise
        logger.warning("Order creation database error: %s", type(exc).__name__)
        return OrderResult(error=UNEXPECTED_ERROR_MESSAGE)
    return OrderResult(order_id=order_id)


# Okuma anında iptal (FR-4.6.31 – FR-4.6.33) ------------------------------------


class OrderCancelError(Exception):
    """Okuma anında iptal veritabanı hatasıyla geri alındı; çağıran 500 döner."""


def _now() -> datetime:
    """İstek zamanı; testler app.services.harvest_lists.utc_now'ı sabitler."""
    from app.services import harvest_lists as harvest_service

    return harvest_service.utc_now()


async def _lock_expired_orders(db: AsyncSession, *, now: datetime, filters: list) -> list[int]:
    """Süresi dolmuş ödeme bekleyen siparişleri id sırasıyla kilitler.

    Ödeme süresi dolmuş (created_at + 30 dk ≤ now) ya da yayındaki listenin son
    sipariş zamanı geçmiş siparişler; açık listelerde de 30 dakika kuralı uygulanır.

    READ COMMITTED'da FOR UPDATE, başka işlemin kilitlediği satırı bekledikten sonra
    WHERE koşulunu yeniden değerlendirir: o arada ödenmiş ya da iptal edilmiş sipariş
    sonuçta yer almaz.
    """
    cutoff = now - PAYMENT_WINDOW
    result = await db.scalars(
        select(Order.id)
        .join(HarvestList, HarvestList.id == Order.harvest_list_id)
        .where(
            Order.status == ORDER_STATUS_PENDING_PAYMENT,
            or_(
                Order.created_at <= cutoff,
                and_(
                    HarvestList.status == LIST_STATUS_PUBLISHED,
                    HarvestList.order_deadline <= now,
                ),
            ),
            *filters,
        )
        .order_by(Order.id)
        .with_for_update(of=Order)
    )
    return list(result)


async def _cancel_locked(db: AsyncSession, order_ids: list[int]) -> list[int]:
    """Kilitli siparişleri iptal eder ve ayrılan miktarları kalemlere geri yazar.

    Durum güncellemesi koşulludur: yalnız hâlâ ödeme bekleyen sipariş iptal edilir
    ve stok yalnız RETURNING'le dönen siparişler için geri yazılır; aynı sipariş
    iki kez iptal edilmez, stok iki kez artmaz. Kalemler id sırasıyla kilitlenir
    (_lock_items ile aynı sıra); kilit sırası her yerde orders → harvest_list_items.
    Commit çağırana aittir (tek işlem, FR-4.6.32).
    """
    if not order_ids:
        return []
    cancelled = list(
        await db.scalars(
            update(Order)
            .where(Order.id.in_(order_ids), Order.status == ORDER_STATUS_PENDING_PAYMENT)
            .values(status=ORDER_STATUS_CANCELLED)
            .returning(Order.id)
            .execution_options(synchronize_session=False)
        )
    )
    if not cancelled:
        return []

    totals = (
        await db.execute(
            select(OrderItem.harvest_list_item_id, func.sum(OrderItem.quantity))
            .where(OrderItem.order_id.in_(cancelled))
            .group_by(OrderItem.harvest_list_item_id)
            .order_by(OrderItem.harvest_list_item_id)
        )
    ).all()
    item_ids = [item_id for item_id, _ in totals]
    await db.execute(
        select(HarvestListItem.id)
        .where(HarvestListItem.id.in_(item_ids))
        .order_by(HarvestListItem.id)
        .with_for_update()
    )
    for item_id, quantity in totals:
        await db.execute(
            update(HarvestListItem)
            .where(HarvestListItem.id == item_id)
            .values(quantity_available=HarvestListItem.quantity_available + int(quantity))
            .execution_options(synchronize_session=False)
        )
    return cancelled


async def cancel_expired_orders(
    db: AsyncSession,
    *,
    harvest_list_id: int | None = None,
    group_id: int | None = None,
    consumer_user_id: int | None = None,
    order_id: int | None = None,
    now: datetime | None = None,
) -> list[int]:
    """Okuma anında iptal: kapsamdaki, ödeme süresi ya da liste süresi dolmuş ödeme
    bekleyen siparişleri iptal eder ve stoğu geri yazar (FR-4.6.31 – FR-4.6.33).

    Ödeme süresi created_at + 30 dk ile listenin son sipariş zamanından erkenidir;
    açık listelerde de uygulanır. Kapsam: liste, grup, oturumdaki kullanıcının aktif
    Tüketici üyelikleri ya da tek sipariş. İptal edilecek sipariş yoksa hiçbir şey
    yazılmaz. Durum değişikliği ve geri yazım tek işlemdedir; hata olursa hiçbiri
    kalmaz. Bağlantı hatası yeniden fırlatılır (503); diğer hatada OrderCancelError
    (500). Arka plan işi yok; bu fonksiyon yalnız sipariş ya da listeyi okuyan
    isteklerden çağrılır.
    """
    filters: list = []
    if harvest_list_id is not None:
        filters.append(Order.harvest_list_id == harvest_list_id)
    if group_id is not None:
        filters.append(HarvestList.group_id == group_id)
    if order_id is not None:
        filters.append(Order.id == order_id)
    if consumer_user_id is not None:
        filters.append(
            Order.consumer_membership_id.in_(
                select(Membership.id).where(
                    Membership.user_id == consumer_user_id,
                    Membership.role == ROLE_CONSUMER,
                    Membership.status == STATUS_ACTIVE,
                )
            )
        )
    if not filters:
        raise ValueError("cancel_expired_orders needs a scope")

    try:
        locked = await _lock_expired_orders(db, now=now or _now(), filters=filters)
        if not locked:
            # Kilit yok, yazım yok: açık işlem yalnız okuma içerir; commit gerekmez.
            return []
        cancelled = await _cancel_locked(db, locked)
        await db.commit()
    except SQLAlchemyError as exc:
        await db.rollback()
        if is_db_connection_error(exc):
            # The handler turns this into 503 (FR-4.10.22).
            raise
        logger.warning("Order cancellation database error: %s", type(exc).__name__)
        raise OrderCancelError from None
    return cancelled


# Simüle ödeme (FR-4.6.19 – FR-4.6.25) ------------------------------------------


def payment_conflict_message(status: str) -> str | None:
    """Ödeme isteği 409 mu? Ödendi ya da sonraki durum / iptal edildi (FR-4.6.24)."""
    if status == ORDER_STATUS_CANCELLED:
        return ORDER_CANCELLED_MESSAGE
    if status in (ORDER_STATUS_PAID, ORDER_STATUS_READY_FOR_PICKUP, ORDER_STATUS_PICKED_UP):
        return ALREADY_PAID_MESSAGE
    return None


@dataclass(slots=True)
class PaymentResult:
    conflict_message: str | None = None
    error: str | None = None

    @property
    def is_success(self) -> bool:
        return self.conflict_message is None and self.error is None


async def _lock_order(db: AsyncSession, order_id: int):
    """Siparişi kilitler; durumunu, oluşturulma zamanını ve listesinin bilgisini okur."""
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


async def pay_order(
    db: AsyncSession, *, order_id: int, now: datetime | None = None
) -> PaymentResult:
    """Simüle ödeme: ödeme bekliyor → ödendi (FR-4.6.22).

    Sipariş satırı kilitlidir: iki eşzamanlı ödemede ya da ödeme ile okuma anında
    iptal yarışında yalnız biri kazanır. Ödeme süresi (30 dk ya da liste sonu)
    dolmuşsa sipariş aynı işlemde iptal edilir ve 409 "iptal edildi" döner; ödenmiş
    siparişe dokunulmaz. Kart verisi okunmaz (FR-4.6.23).
    """
    now = now or _now()
    try:
        row = await _lock_order(db, order_id)
        if row is None:
            await db.rollback()
            return PaymentResult(error=UNEXPECTED_ERROR_MESSAGE)

        if row.status == ORDER_STATUS_PENDING_PAYMENT and is_pending_order_expired(
            order_created_at=row.created_at,
            list_status=row.list_status,
            order_deadline=row.order_deadline,
            now=now,
        ):
            await _cancel_locked(db, [order_id])
            await db.commit()
            return PaymentResult(conflict_message=ORDER_CANCELLED_MESSAGE)

        conflict = payment_conflict_message(row.status)
        if conflict is not None:
            await db.rollback()
            return PaymentResult(conflict_message=conflict)

        await db.execute(
            update(Order)
            .where(Order.id == order_id, Order.status == ORDER_STATUS_PENDING_PAYMENT)
            .values(status=ORDER_STATUS_PAID, payment_status=PAYMENT_STATUS_PAID)
            .execution_options(synchronize_session=False)
        )
        await db.commit()
    except SQLAlchemyError as exc:
        await db.rollback()
        if is_db_connection_error(exc):
            raise
        logger.warning("Order payment database error: %s", type(exc).__name__)
        return PaymentResult(error=UNEXPECTED_ERROR_MESSAGE)
    return PaymentResult()


async def get_order_status(db: AsyncSession, order_id: int) -> str | None:
    return await db.scalar(select(Order.status).where(Order.id == order_id))


async def _order_lines(db: AsyncSession, order_ids: list[int]) -> dict[int, list[dict]]:
    """Siparişlerin kalemleri tek sorguda; sipariş id'sine göre gruplanır (N+1 yok)."""
    lines: dict[int, list[dict]] = {order_id: [] for order_id in order_ids}
    if not order_ids:
        return lines
    result = await db.execute(
        select(
            OrderItem.id,
            OrderItem.order_id,
            OrderItem.product_name,
            OrderItem.unit,
            OrderItem.quantity,
        )
        .where(OrderItem.order_id.in_(order_ids))
        .order_by(OrderItem.order_id, OrderItem.id)
    )
    for row in result.all():
        lines[row.order_id].append(
            {"id": row.id, "name": row.product_name, "unit": row.unit, "quantity": row.quantity}
        )
    return lines


async def get_order_summary(db: AsyncSession, order_id: int) -> dict:
    """Ödeme sayfası: siparişin ürünleri, miktarları, toplamı ve ödeme sonu (FR-4.6.19)."""
    row = (
        await db.execute(
            select(Order.total_amount, Order.created_at, HarvestList.order_deadline)
            .join(HarvestList, HarvestList.id == Order.harvest_list_id)
            .where(Order.id == order_id)
        )
    ).one()
    lines = await _order_lines(db, [order_id])
    deadline = payment_deadline(row.created_at, row.order_deadline)
    return {
        "items": lines[order_id],
        "total_label": format_price_tr(row.total_amount),
        "payment_deadline_label": format_order_deadline(deadline),
    }


# Toplama listesi (UC6, FR-4.7.3 – FR-4.7.11) -----------------------------------


async def list_collection_rows(db: AsyncSession, harvest_list_id: int) -> list[dict]:
    """Ödenmiş siparişlerin kalemlerini hasat listesi kalemine göre toplar; tek sorgu.

    Ad ve birim, detay sayfasıyla aynı kaynaktan (katalog adı + kalem birimi) gelir;
    bir kalem tek satırdır. INNER JOIN: ödenmiş siparişi olmayan kalem gelmez
    (FR-4.7.6). Her istekte yeniden hesaplanır, sonuç saklanmaz (FR-4.7.9).
    Sıralama: Türkçe ada göre, eşitlikte kalem id (FR-4.7.11).
    """
    result = await db.execute(
        select(
            HarvestListItem.id,
            CatalogProduct.name,
            HarvestListItem.unit,
            func.sum(OrderItem.quantity).label("total_quantity"),
        )
        .join(OrderItem, OrderItem.harvest_list_item_id == HarvestListItem.id)
        .join(Order, Order.id == OrderItem.order_id)
        .join(CatalogProduct, CatalogProduct.id == HarvestListItem.product_id)
        .where(
            HarvestListItem.harvest_list_id == harvest_list_id,
            Order.harvest_list_id == harvest_list_id,
            Order.status.in_(PAID_ORDER_STATUSES),
        )
        .group_by(HarvestListItem.id, CatalogProduct.name, HarvestListItem.unit)
        .order_by(CatalogProduct.name.collate(TURKISH_COLLATION), HarvestListItem.id)
    )
    return [
        {
            "id": row.id,
            "name": row.name,
            "unit": row.unit,
            "total_quantity": int(row.total_quantity),
        }
        for row in result.all()
    ]


# Teslim listesi (UC7, FR-4.8.3 – FR-4.8.7) -------------------------------------


async def list_delivery_rows(
    db: AsyncSession,
    harvest_list_id: int,
    *,
    order_id: int | None = None,
    now: datetime | None = None,
) -> list[dict]:
    """Listenin ödenmiş siparişleri, sipariş id sırasıyla; order_id ile yalnız o satır.

    Miktarlar sipariş kalemi kopyalarından, toplam siparişten gelir (FR-4.8.5).
    Teslim kodu okunmaz (FR-4.8.17).
    """
    now = now or _now()
    query = (
        select(
            Order.id,
            Order.status,
            Order.total_amount,
            Order.pickup_deadline,
            User.display_name,
        )
        .join(Membership, Membership.id == Order.consumer_membership_id)
        .join(User, User.id == Membership.user_id)
        .where(
            Order.harvest_list_id == harvest_list_id,
            Order.status.in_(PAID_ORDER_STATUSES),
        )
        .order_by(Order.id)
    )
    if order_id is not None:
        query = query.where(Order.id == order_id)
    rows = (await db.execute(query)).all()
    lines = await _order_lines(db, [row.id for row in rows])
    return [
        {
            "id": row.id,
            "consumer_name": row.display_name,
            # "items" değil: Jinja'da order.items dict'in .items() metoduna çözülür.
            "lines": lines[row.id],
            "total_label": format_price_tr(row.total_amount),
            "status_label": order_status_label(row.status, row.pickup_deadline, now),
            "can_mark_ready": row.status == ORDER_STATUS_PAID,
        }
        for row in rows
    ]


# Alma süresi (UC8, FR-4.9.20 – FR-4.9.28) --------------------------------------


def is_pickup_expired(status: str, pickup_deadline: datetime | None, now: datetime) -> bool:
    """Teslimata hazır siparişin alma süresi doldu mu? Bitiş anı dolmuş sayılır (FR-4.10.17)."""
    return (
        status == ORDER_STATUS_READY_FOR_PICKUP
        and pickup_deadline is not None
        and pickup_deadline <= now
    )


def pickup_expired_filters(now: datetime) -> tuple:
    """is_pickup_expired kuralının sorgu koşulları; ikisi birlikte değişir."""
    return (Order.status == ORDER_STATUS_READY_FOR_PICKUP, Order.pickup_deadline <= now)


def pickup_reminder_label(
    status: str, pickup_deadline: datetime | None, now: datetime
) -> str | None:
    """Bitişe 24 saat ve daha az kalmış teslimata hazır siparişin hatırlatması (FR-4.9.23).

    Saklanmaz, okunurken hesaplanır (FR-4.9.22, K-009).
    """
    if status != ORDER_STATUS_READY_FOR_PICKUP or pickup_deadline is None:
        return None
    if not timedelta(0) < pickup_deadline - now <= PICKUP_REMINDER_WINDOW:
        return None
    return PICKUP_REMINDER_MESSAGE.format(deadline=format_datetime_tr(pickup_deadline))


async def list_uncollected_orders(
    db: AsyncSession, group_id: int, *, now: datetime | None = None
) -> list[dict]:
    """Grubun "Alınmadı" siparişleri; bitiş zamanı artan, eşitlikte sipariş id (FR-4.9.25).

    Hasat listesinin adı yoktur; grubun listeler sayfasındaki gibi Üretici ve son
    sipariş zamanıyla tanıtılır (FR-4.9.26). Teslim kodu okunmaz (FR-4.8.17).
    """
    consumer_membership = aliased(Membership)
    consumer = aliased(User)
    producer_membership = aliased(Membership)
    producer = aliased(User)
    result = await db.execute(
        select(
            Order.id,
            Order.pickup_deadline,
            HarvestList.order_deadline,
            consumer.display_name.label("consumer_name"),
            producer.display_name.label("producer_name"),
        )
        .select_from(Order)
        .join(HarvestList, HarvestList.id == Order.harvest_list_id)
        .join(consumer_membership, consumer_membership.id == Order.consumer_membership_id)
        .join(consumer, consumer.id == consumer_membership.user_id)
        .join(producer_membership, producer_membership.id == HarvestList.producer_membership_id)
        .join(producer, producer.id == producer_membership.user_id)
        .where(HarvestList.group_id == group_id, *pickup_expired_filters(now or _now()))
        .order_by(Order.pickup_deadline, Order.id)
    )
    return [
        {
            "id": row.id,
            "consumer_name": row.consumer_name,
            "list_label": (
                f"{row.producer_name} · "
                f"Son sipariş zamanı: {format_order_deadline(row.order_deadline)}"
            ),
            "deadline_label": format_datetime_tr(row.pickup_deadline),
        }
        for row in result.all()
    ]


# Siparişlerim (FR-4.6.26 – FR-4.6.30) ------------------------------------------


def order_status_label(status: str, pickup_deadline: datetime | None, now: datetime) -> str:
    """Durum metni; "Alınmadı" saklanmaz, okunurken hesaplanır (FR-4.6.27, FR-4.10.17).

    Teslimata hazır bir siparişin alma süresi sınır anında dolmuş sayılır.
    """
    if is_pickup_expired(status, pickup_deadline, now):
        return ORDER_STATUS_LABEL_NOT_PICKED_UP
    return ORDER_STATUS_LABELS.get(status, status)


async def list_user_orders(
    db: AsyncSession, *, user_id: int, now: datetime | None = None
) -> list[dict]:
    """Kullanıcının bütün gruplardaki aktif Tüketici üyelikleri üzerinden siparişleri.

    En yeni üstte: created_at azalan, eşitlikte id azalan (FR-4.6.28). Kalemler
    ikinci tek sorguyla gelir; toplam 2 sorgu.
    """
    now = now or _now()
    rows = (
        await db.execute(
            select(Order.id, Order.status, Order.total_amount, Order.pickup_deadline)
            .join(Membership, Membership.id == Order.consumer_membership_id)
            .where(
                Membership.user_id == user_id,
                Membership.role == ROLE_CONSUMER,
                Membership.status == STATUS_ACTIVE,
            )
            .order_by(Order.created_at.desc(), Order.id.desc())
        )
    ).all()
    lines = await _order_lines(db, [row.id for row in rows])
    return [
        {
            "id": row.id,
            # "items" değil: Jinja'da order.items dict'in .items() metoduna çözülür.
            "lines": lines[row.id],
            "total_label": format_price_tr(row.total_amount),
            "status_label": order_status_label(row.status, row.pickup_deadline, now),
            "reminder_label": pickup_reminder_label(row.status, row.pickup_deadline, now),
            "can_pay": row.status == ORDER_STATUS_PENDING_PAYMENT,
        }
        for row in rows
    ]
