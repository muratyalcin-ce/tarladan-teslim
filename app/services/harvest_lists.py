import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import UNEXPECTED_ERROR_MESSAGE, is_db_connection_error
from app.models.catalog_products import CatalogProduct
from app.models.harvest_list_items import HarvestListItem
from app.models.harvest_lists import HarvestList
from app.models.memberships import Membership
from app.models.order_items import OrderItem
from app.models.orders import Order
from app.models.users import User
from app.permissions import is_harvest_list_closed
from app.services.applications import TURKEY_TZ, format_datetime_tr

logger = logging.getLogger(__name__)

STATUS_DRAFT = "draft"
STATUS_PUBLISHED = "published"

DEADLINE_REQUIRED_MESSAGE = "Son sipariş tarihi ve saati zorunludur."
DEADLINE_INVALID_MESSAGE = "Geçerli bir tarih ve saat girin."
DEADLINE_NOT_FUTURE_MESSAGE = "Son sipariş zamanı şu andan sonra olmalıdır."
PUBLISHED_DEADLINE_CONFLICT_MESSAGE = "Yayındaki listenin son sipariş zamanı değiştirilemez."

ALREADY_PUBLISHED_MESSAGE = "Liste zaten yayında; yeniden yayınlanamaz."
PUBLISH_NO_ITEMS_MESSAGE = "Yayınlamak için listeye en az bir kalem ekleyin."
PUBLISH_DEADLINE_PASSED_MESSAGE = (
    "Son sipariş zamanı geçtiği için liste yayınlanamaz. Önce son sipariş zamanını güncelleyin."
)
PUBLISHED_ITEM_ADD_CONFLICT_MESSAGE = "Yayındaki listeye kalem eklenemez."
PUBLISHED_ITEM_DELETE_CONFLICT_MESSAGE = "Yayındaki listeden kalem silinemez."
REMOVE_ORDERED_ITEM_MESSAGE = "Bu kalem için sipariş verildiği için kaldırılamaz."
NO_HARVEST_LISTS_MESSAGE = "Bu grupta açık hasat listesi yok."

STATUS_LABEL_DRAFT = "Taslak"
STATUS_LABEL_PUBLISHED = "Yayında"
STATUS_LABEL_CLOSED = "Kapandı"

PRODUCT_REQUIRED_MESSAGE = "Ürün seçin."
PRODUCT_INVALID_MESSAGE = "Geçerli bir ürün seçin."
PRICE_REQUIRED_MESSAGE = "Fiyat zorunludur."
PRICE_INVALID_MESSAGE = "Geçerli bir fiyat girin."
PRICE_RANGE_MESSAGE = (
    "Fiyat sıfırdan büyük, en çok iki ondalık basamaklı ve en çok 99.999.999,99 olmalıdır."
)
QUANTITY_REQUIRED_MESSAGE = "Miktar zorunludur."
QUANTITY_RANGE_MESSAGE = "Miktar 1 ile 100.000 arasında bir tam sayı olmalıdır."
DUPLICATE_ITEM_MESSAGE = "Bu ürün listede zaten var."

PRICE_MAX = Decimal("99999999.99")
QUANTITY_MIN = 1
QUANTITY_MAX = 100_000

UNIQUE_LIST_PRODUCT_CONSTRAINT = "uq_harvest_list_items_list_product"

# Value format of <input type="datetime-local">: YYYY-MM-DDTHH:MM with optional :SS.
_DATETIME_LOCAL_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$", re.ASCII)
# <input type="number"> sends a dot as the decimal separator; a comma is rejected.
_PRICE_RE = re.compile(r"^-?(\d+)(?:\.(\d+))?$", re.ASCII)
_INTEGER_RE = re.compile(r"^-?\d+$", re.ASCII)
_MAX_NUMBER_LENGTH = 20


@dataclass(slots=True)
class HarvestListResult:
    harvest_list: HarvestList | None = None
    field_errors: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    conflict: bool = False

    @property
    def is_success(self) -> bool:
        return (
            self.harvest_list is not None
            and not self.field_errors
            and self.error is None
            and not self.conflict
        )


def utc_now() -> datetime:
    """Return the current time in UTC; tests patch this to fix the request time."""
    return datetime.now(UTC)


def to_datetime_local_value(value: datetime) -> str:
    """Format a stored deadline as a datetime-local input value in UTC+03:00."""
    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return aware.astimezone(TURKEY_TZ).strftime("%Y-%m-%dT%H:%M")


def format_order_deadline(value: datetime) -> str:
    """Format a stored deadline as gg.aa.yyyy ss:dd in UTC+03:00 (K-034)."""
    return format_datetime_tr(value)


def parse_order_deadline(raw: str, *, now: datetime) -> tuple[datetime | None, str | None]:
    """Parse a Turkey-time (UTC+03:00) deadline and return it in UTC (FR-4.5.4).

    Only a time strictly after the request time is accepted (FR-4.5.5).
    """
    cleaned = raw.strip()
    if not cleaned:
        return None, DEADLINE_REQUIRED_MESSAGE
    if not _DATETIME_LOCAL_RE.match(cleaned):
        return None, DEADLINE_INVALID_MESSAGE
    try:
        local_value = datetime.fromisoformat(cleaned)
    except ValueError:
        return None, DEADLINE_INVALID_MESSAGE

    deadline = local_value.replace(tzinfo=TURKEY_TZ).astimezone(UTC)
    if deadline <= now:
        return None, DEADLINE_NOT_FUTURE_MESSAGE
    return deadline, None


async def _commit(db: AsyncSession, *, action: str) -> str | None:
    """Commit the session; return a safe error message on a non-connection failure."""
    try:
        await db.commit()
    except SQLAlchemyError as exc:
        await db.rollback()
        if is_db_connection_error(exc):
            # The handler turns this into 503 (FR-4.10.22).
            raise
        logger.warning("Harvest list %s database error: %s", action, type(exc).__name__)
        return UNEXPECTED_ERROR_MESSAGE
    return None


async def create_harvest_list(
    db: AsyncSession,
    *,
    membership: Membership,
    raw_deadline: str,
) -> HarvestListResult:
    """Create a draft harvest list owned by the producer membership (FR-4.5.6)."""
    deadline, error = parse_order_deadline(raw_deadline, now=utc_now())
    if error is not None:
        return HarvestListResult(field_errors={"order_deadline": error})

    harvest_list = HarvestList(
        group_id=membership.group_id,
        producer_membership_id=membership.id,
        order_deadline=deadline,
        status=STATUS_DRAFT,
    )
    db.add(harvest_list)
    commit_error = await _commit(db, action="creation")
    if commit_error is not None:
        return HarvestListResult(error=commit_error)
    return HarvestListResult(harvest_list=harvest_list)


async def update_order_deadline(
    db: AsyncSession,
    *,
    harvest_list: HarvestList,
    raw_deadline: str,
) -> HarvestListResult:
    """Change the deadline of a draft list with the creation rules (FR-4.5.9).

    A published list cannot be changed (FR-4.5.22, HTTP 409).
    """
    if harvest_list.status != STATUS_DRAFT:
        return HarvestListResult(
            harvest_list=harvest_list,
            conflict=True,
            error=PUBLISHED_DEADLINE_CONFLICT_MESSAGE,
        )

    deadline, error = parse_order_deadline(raw_deadline, now=utc_now())
    if error is not None:
        return HarvestListResult(field_errors={"order_deadline": error})

    harvest_list.order_deadline = deadline
    commit_error = await _commit(db, action="update")
    if commit_error is not None:
        return HarvestListResult(error=commit_error)
    return HarvestListResult(harvest_list=harvest_list)


@dataclass(slots=True)
class HarvestItemResult:
    item: HarvestListItem | None = None
    field_errors: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    conflict: bool = False
    not_found: bool = False

    @property
    def is_success(self) -> bool:
        return (
            not self.field_errors
            and self.error is None
            and not self.conflict
            and not self.not_found
        )


def format_price_tr(value: Decimal) -> str:
    """Format a price as 1.250,00 TL (K-034)."""
    grouped = f"{value:,.2f}"
    return grouped.replace(",", "_").replace(".", ",").replace("_", ".") + " TL"


def parse_product_id(raw: str) -> tuple[int | None, str | None]:
    """Parse the selected catalog product id; activity is checked against the database."""
    cleaned = raw.strip()
    if not cleaned:
        return None, PRODUCT_REQUIRED_MESSAGE
    if len(cleaned) > _MAX_NUMBER_LENGTH or not cleaned.isascii() or not cleaned.isdigit():
        return None, PRODUCT_INVALID_MESSAGE
    return int(cleaned), None


def parse_price(raw: str) -> tuple[Decimal | None, str | None]:
    """Parse a price: > 0, at most 2 written decimals, at most 99.999.999,99 (FR-4.5.13)."""
    cleaned = raw.strip()
    if not cleaned:
        return None, PRICE_REQUIRED_MESSAGE
    match = _PRICE_RE.match(cleaned) if len(cleaned) <= _MAX_NUMBER_LENGTH else None
    if match is None:
        return None, PRICE_INVALID_MESSAGE
    decimals = match.group(2)
    # The written digits count: 12.340 has three decimals and is rejected.
    if decimals is not None and len(decimals) > 2:
        return None, PRICE_RANGE_MESSAGE
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None, PRICE_INVALID_MESSAGE
    if value <= 0 or value > PRICE_MAX:
        return None, PRICE_RANGE_MESSAGE
    return value.quantize(Decimal("0.01")), None


def parse_quantity(raw: str) -> tuple[int | None, str | None]:
    """Parse a quantity: whole number between 1 and 100.000 (FR-4.5.14)."""
    cleaned = raw.strip()
    if not cleaned:
        return None, QUANTITY_REQUIRED_MESSAGE
    if len(cleaned) > _MAX_NUMBER_LENGTH or not _INTEGER_RE.match(cleaned):
        return None, QUANTITY_RANGE_MESSAGE
    value = int(cleaned)
    if not QUANTITY_MIN <= value <= QUANTITY_MAX:
        return None, QUANTITY_RANGE_MESSAGE
    return value, None


def _is_unique_list_product_violation(exc: IntegrityError) -> bool:
    diag = getattr(exc.orig, "diag", None)
    return getattr(diag, "constraint_name", None) == UNIQUE_LIST_PRODUCT_CONSTRAINT


async def list_active_products(db: AsyncSession) -> list[CatalogProduct]:
    """Return the active catalog products, ordered by name (FR-4.5.11)."""
    result = await db.scalars(
        select(CatalogProduct)
        .where(CatalogProduct.is_active.is_(True))
        .order_by(CatalogProduct.name, CatalogProduct.id)
    )
    return list(result)


async def list_items(db: AsyncSession, harvest_list_id: int) -> list[dict]:
    """Return a list's items for display; the name is read from the catalog (FR-4.5.12)."""
    result = await db.execute(
        select(HarvestListItem, CatalogProduct.name)
        .join(CatalogProduct, CatalogProduct.id == HarvestListItem.product_id)
        .where(HarvestListItem.harvest_list_id == harvest_list_id)
        .order_by(HarvestListItem.id)
    )
    return [
        {
            "id": item.id,
            "name": name,
            "unit": item.unit,
            "price_label": format_price_tr(item.price),
            "quantity_available": item.quantity_available,
        }
        for item, name in result.all()
    ]


async def add_item(
    db: AsyncSession,
    *,
    harvest_list: HarvestList,
    raw_product_id: str,
    raw_price: str,
    raw_quantity: str,
) -> HarvestItemResult:
    """Add a catalog product to a harvest list (FR-4.5.11 – FR-4.5.16).

    The unit is copied from the catalog product; the remaining quantity starts
    equal to the entered quantity.

    A published list cannot be changed (FR-4.5.22, HTTP 409).
    """
    if harvest_list.status != STATUS_DRAFT:
        return HarvestItemResult(conflict=True, error=PUBLISHED_ITEM_ADD_CONFLICT_MESSAGE)

    list_id = harvest_list.id
    field_errors: dict[str, str] = {}

    product_id, product_error = parse_product_id(raw_product_id)
    product: CatalogProduct | None = None
    if product_error is None:
        product = await db.scalar(select(CatalogProduct).where(CatalogProduct.id == product_id))
        if product is None or not product.is_active:
            product_error = PRODUCT_INVALID_MESSAGE
    if product_error is not None:
        field_errors["product_id"] = product_error

    price, price_error = parse_price(raw_price)
    if price_error is not None:
        field_errors["price"] = price_error

    quantity, quantity_error = parse_quantity(raw_quantity)
    if quantity_error is not None:
        field_errors["quantity"] = quantity_error

    if field_errors or product is None or price is None or quantity is None:
        return HarvestItemResult(field_errors=field_errors)

    existing = await db.scalar(
        select(HarvestListItem.id).where(
            HarvestListItem.harvest_list_id == list_id,
            HarvestListItem.product_id == product.id,
        )
    )
    if existing is not None:
        return HarvestItemResult(conflict=True, error=DUPLICATE_ITEM_MESSAGE)

    item = HarvestListItem(
        harvest_list_id=list_id,
        product_id=product.id,
        unit=product.unit,
        price=price,
        quantity_available=quantity,
    )
    db.add(item)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        # A concurrent request added the same product first (FR-4.5.16).
        if _is_unique_list_product_violation(exc):
            return HarvestItemResult(conflict=True, error=DUPLICATE_ITEM_MESSAGE)
        logger.warning("Harvest list item creation integrity error")
        return HarvestItemResult(error=UNEXPECTED_ERROR_MESSAGE)
    except SQLAlchemyError as exc:
        await db.rollback()
        if is_db_connection_error(exc):
            raise
        logger.warning("Harvest list item creation database error: %s", type(exc).__name__)
        return HarvestItemResult(error=UNEXPECTED_ERROR_MESSAGE)
    return HarvestItemResult(item=item)


async def delete_item(
    db: AsyncSession,
    *,
    harvest_list: HarvestList,
    item_id: int,
) -> HarvestItemResult:
    """Delete an item of the given list; an item of another list is not found (FR-4.5.17).

    A published list cannot be changed (FR-4.5.22, HTTP 409); this is checked first.
    """
    if harvest_list.status != STATUS_DRAFT:
        return HarvestItemResult(conflict=True, error=PUBLISHED_ITEM_DELETE_CONFLICT_MESSAGE)

    item = await db.scalar(
        select(HarvestListItem).where(
            HarvestListItem.id == item_id,
            HarvestListItem.harvest_list_id == harvest_list.id,
        )
    )
    if item is None:
        return HarvestItemResult(not_found=True)

    await db.delete(item)
    commit_error = await _commit(db, action="item deletion")
    if commit_error is not None:
        return HarvestItemResult(error=commit_error)
    return HarvestItemResult()


def get_status_label(status: str, order_deadline: datetime, now: datetime) -> str:
    """Return "Taslak", "Yayında" or "Kapandı"; "Kapandı" is computed, not stored (FR-4.5.25)."""
    if status != STATUS_PUBLISHED:
        return STATUS_LABEL_DRAFT
    if is_harvest_list_closed(status=status, order_deadline=order_deadline, now=now):
        return STATUS_LABEL_CLOSED
    return STATUS_LABEL_PUBLISHED


async def publish_harvest_list(db: AsyncSession, *, harvest_list: HarvestList) -> HarvestListResult:
    """Publish a draft list that has an item and a future deadline (FR-4.5.19, FR-4.5.20).

    An already published list is 409 (FR-4.5.22); failed conditions are 422 and
    the list stays a draft (UC4 A7).
    """
    if harvest_list.status != STATUS_DRAFT:
        return HarvestListResult(conflict=True, error=ALREADY_PUBLISHED_MESSAGE)

    list_id = harvest_list.id
    item_count = await db.scalar(
        select(func.count())
        .select_from(HarvestListItem)
        .where(HarvestListItem.harvest_list_id == list_id)
    )
    if not item_count:
        return HarvestListResult(field_errors={"publish": PUBLISH_NO_ITEMS_MESSAGE})
    if harvest_list.order_deadline <= utc_now():
        return HarvestListResult(field_errors={"publish": PUBLISH_DEADLINE_PASSED_MESSAGE})

    # Conditional update: of two concurrent publish requests only one changes the row.
    result = await db.execute(
        update(HarvestList)
        .where(HarvestList.id == list_id, HarvestList.status == STATUS_DRAFT)
        .values(status=STATUS_PUBLISHED)
    )
    if result.rowcount == 0:
        await db.rollback()
        return HarvestListResult(conflict=True, error=ALREADY_PUBLISHED_MESSAGE)
    commit_error = await _commit(db, action="publishing")
    if commit_error is not None:
        return HarvestListResult(error=commit_error)
    return HarvestListResult(harvest_list=harvest_list)


async def remove_item_by_manager(
    db: AsyncSession,
    *,
    harvest_list: HarvestList,
    item_id: int,
) -> HarvestItemResult:
    """Remove an item without orders from a published, open list (FR-4.5.30, FR-4.5.31).

    The permission dependency has already checked the manager role and that the
    list is published and open. An item of another list is not found; an item
    with an order is 409 and nothing changes.
    """
    item = await db.scalar(
        select(HarvestListItem).where(
            HarvestListItem.id == item_id,
            HarvestListItem.harvest_list_id == harvest_list.id,
        )
    )
    if item is None:
        return HarvestItemResult(not_found=True)

    ordered = await db.scalar(
        select(OrderItem.id).where(OrderItem.harvest_list_item_id == item.id).limit(1)
    )
    if ordered is not None:
        return HarvestItemResult(conflict=True, error=REMOVE_ORDERED_ITEM_MESSAGE)

    await db.delete(item)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        # An order for this item was created concurrently; the foreign key refuses the delete.
        return HarvestItemResult(conflict=True, error=REMOVE_ORDERED_ITEM_MESSAGE)
    except SQLAlchemyError as exc:
        await db.rollback()
        if is_db_connection_error(exc):
            raise
        logger.warning("Harvest list item removal database error: %s", type(exc).__name__)
        return HarvestItemResult(error=UNEXPECTED_ERROR_MESSAGE)
    return HarvestItemResult()


def _list_header_query():
    return (
        select(
            HarvestList.id,
            HarvestList.group_id,
            HarvestList.status,
            HarvestList.order_deadline,
            HarvestList.producer_membership_id,
            User.display_name,
        )
        .join(Membership, Membership.id == HarvestList.producer_membership_id)
        .join(User, User.id == Membership.user_id)
    )


async def get_list_header(db: AsyncSession, list_id: int) -> dict:
    """Return the list's status, deadline and producer name as plain values (FR-4.5.26)."""
    row = (await db.execute(_list_header_query().where(HarvestList.id == list_id))).one()
    return {
        "group_id": row.group_id,
        "status": row.status,
        "order_deadline": row.order_deadline,
        "producer_name": row.display_name,
    }


async def list_group_harvest_lists(db: AsyncSession, group_id: int) -> list[dict]:
    """Return every list of the group as plain values, ordered by deadline (FR-4.5.27).

    The caller filters them with the visibility rule.
    """
    result = await db.execute(
        _list_header_query()
        .where(HarvestList.group_id == group_id)
        .order_by(HarvestList.order_deadline, HarvestList.id)
    )
    return [
        {
            "id": row.id,
            "status": row.status,
            "order_deadline": row.order_deadline,
            "producer_membership_id": row.producer_membership_id,
            "producer_name": row.display_name,
        }
        for row in result.all()
    ]


async def list_ordered_list_ids(db: AsyncSession, membership_id: int) -> set[int]:
    """Return the ids of the lists the membership has any order on (FR-4.5.24)."""
    result = await db.scalars(
        select(Order.harvest_list_id)
        .where(Order.consumer_membership_id == membership_id)
        .distinct()
    )
    return set(result)
