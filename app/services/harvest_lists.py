import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import UNEXPECTED_ERROR_MESSAGE, is_db_connection_error
from app.models.harvest_lists import HarvestList
from app.models.memberships import Membership
from app.services.applications import TURKEY_TZ, format_datetime_tr

logger = logging.getLogger(__name__)

STATUS_DRAFT = "draft"
STATUS_PUBLISHED = "published"

DEADLINE_REQUIRED_MESSAGE = "Son sipariş tarihi ve saati zorunludur."
DEADLINE_INVALID_MESSAGE = "Geçerli bir tarih ve saat girin."
DEADLINE_NOT_FUTURE_MESSAGE = "Son sipariş zamanı şu andan sonra olmalıdır."
PUBLISHED_DEADLINE_CONFLICT_MESSAGE = "Yayındaki listenin son sipariş zamanı değiştirilemez."

# Value format of <input type="datetime-local">: YYYY-MM-DDTHH:MM with optional :SS.
_DATETIME_LOCAL_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$", re.ASCII)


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
