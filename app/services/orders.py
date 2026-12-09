"""UC5 Ön Sipariş Ver: sipariş formu doğrulaması ve sipariş oluşturma (İsterler 4.6)."""

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import UNEXPECTED_ERROR_MESSAGE, is_db_connection_error
from app.models.catalog_products import CatalogProduct
from app.models.harvest_list_items import HarvestListItem
from app.models.order_items import OrderItem
from app.models.orders import Order
from app.services.harvest_lists import format_price_tr

logger = logging.getLogger(__name__)

ORDER_STATUS_PENDING_PAYMENT = "pending_payment"
PAYMENT_STATUS_UNPAID = "unpaid"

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


def parse_order_form(item_ids: list[int], form: Mapping[str, Any]) -> OrderForm:
    """Validate quantities and the withdrawal acknowledgement (FR-4.6.7 – FR-4.6.10).

    Only the given list's item ids are read; other quantity fields and any total
    sent with the form are ignored (FR-4.6.14).
    """
    result = OrderForm()
    for item_id in item_ids:
        name = quantity_field(item_id)
        raw = form.get(name, "")
        if not isinstance(raw, str):
            result.field_errors[name] = ORDER_QUANTITY_INVALID_MESSAGE
            continue
        result.values[name] = raw.strip()
        quantity, error = parse_order_quantity(raw)
        if error is not None or quantity is None:
            result.field_errors[name] = error or ORDER_QUANTITY_INVALID_MESSAGE
        elif quantity > 0:
            result.quantities[item_id] = quantity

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


@dataclass(slots=True)
class OrderResult:
    order_id: int | None = None
    field_errors: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    conflict: bool = False
    nothing_to_order: bool = False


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
