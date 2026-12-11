import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.errors import NOT_FOUND_MESSAGE, UNEXPECTED_ERROR_MESSAGE, is_db_connection_error
from app.models.groups import Group
from app.models.memberships import Membership
from app.models.users import User
from app.permissions import ROLE_PRODUCER, STATUS_ACTIVE, STATUS_PENDING, STATUS_REJECTED

logger = logging.getLogger(__name__)

# K-034: display timestamps in UTC+03:00 using gg.aa.yyyy ss:dd format.
TURKEY_TZ = timezone(timedelta(hours=3))

ALREADY_APPROVED_MESSAGE = "Bu başvuru zaten onaylanmıştır."
ALREADY_REJECTED_MESSAGE = "Bu başvuru zaten reddedilmiştir."


@dataclass(slots=True)
class ApplicationItem:
    membership_id: int
    group_id: int
    applicant_name: str
    applicant_email: str
    status: str
    applied_at_label: str


@dataclass(slots=True)
class ApplicationDecisionResult:
    item: ApplicationItem | None = None
    not_found: bool = False
    conflict: bool = False
    error: str | None = None

    @property
    def is_success(self) -> bool:
        return (
            self.item is not None
            and not self.not_found
            and not self.conflict
            and self.error is None
        )


def format_datetime_tr(value: datetime) -> str:
    """Format a UTC/aware datetime as gg.aa.yyyy ss:dd in UTC+03:00 (K-034)."""
    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return aware.astimezone(TURKEY_TZ).strftime("%d.%m.%Y %H:%M")


def _to_item(membership: Membership, user: User) -> ApplicationItem:
    return ApplicationItem(
        membership_id=membership.id,
        group_id=membership.group_id,
        applicant_name=user.display_name,
        applicant_email=user.email,
        status=membership.status,
        applied_at_label=format_datetime_tr(membership.updated_at),
    )


async def get_producer_application(
    db: AsyncSession,
    *,
    group_id: int,
    membership_id: int,
) -> ApplicationItem | None:
    """Read one producer application of the group without locking, or None."""
    result = await db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(
            Membership.id == membership_id,
            Membership.group_id == group_id,
            Membership.role == ROLE_PRODUCER,
        )
    )
    row = result.one_or_none()
    if row is None:
        return None
    membership, user = row
    return _to_item(membership, user)


async def get_group_name(db: AsyncSession, *, group_id: int) -> str | None:
    """Fetch a group's name by ID, or None if the group does not exist."""
    result = await db.execute(select(Group.name).where(Group.id == group_id))
    return result.scalar_one_or_none()


async def list_pending_producer_applications(
    db: AsyncSession,
    *,
    group_id: int,
) -> list[ApplicationItem]:
    """Return pending producer applications for a single group ordered oldest first."""
    result = await db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(
            Membership.group_id == group_id,
            Membership.role == ROLE_PRODUCER,
            Membership.status == STATUS_PENDING,
        )
        # FR-4.4.3: a rejected producer re-applies by updating the row in place, so the
        # application time of a pending row is updated_at, not created_at.
        .order_by(Membership.updated_at.asc(), Membership.id.asc())
    )
    rows = result.all()
    return [_to_item(membership, user) for membership, user in rows]


async def decide_producer_application(
    db: AsyncSession,
    *,
    group_id: int,
    membership_id: int,
    approve: bool,
) -> ApplicationDecisionResult:
    """Approve or reject a pending producer application atomically within its group."""
    result = await db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(
            Membership.id == membership_id,
            Membership.group_id == group_id,
            Membership.role == ROLE_PRODUCER,
        )
        .with_for_update(of=Membership)
    )
    row = result.one_or_none()
    if row is None:
        return ApplicationDecisionResult(
            not_found=True,
            error=NOT_FOUND_MESSAGE,
        )

    membership, user = row
    snapshot = _to_item(membership, user)

    if membership.status != STATUS_PENDING:
        conflict_msg = (
            ALREADY_APPROVED_MESSAGE
            if membership.status == STATUS_ACTIVE
            else ALREADY_REJECTED_MESSAGE
        )
        return ApplicationDecisionResult(
            item=snapshot,
            conflict=True,
            error=conflict_msg,
        )

    target_status = STATUS_ACTIVE if approve else STATUS_REJECTED
    membership.status = target_status
    # FR-4.4.3: updated_at is the application time, so a decision must not move it. Marking
    # it as modified writes the old value back and keeps the column's onupdate from firing.
    flag_modified(membership, "updated_at")

    try:
        await db.commit()
    except SQLAlchemyError as exc:
        await db.rollback()
        if is_db_connection_error(exc):
            # The handler turns this into 503 (FR-4.10.22).
            raise
        logger.warning("Producer application decision database error: %s", type(exc).__name__)
        return ApplicationDecisionResult(
            item=snapshot,
            error=UNEXPECTED_ERROR_MESSAGE,
        )

    updated = ApplicationItem(
        membership_id=snapshot.membership_id,
        group_id=snapshot.group_id,
        applicant_name=snapshot.applicant_name,
        applicant_email=snapshot.applicant_email,
        status=target_status,
        applied_at_label=snapshot.applied_at_label,
    )
    return ApplicationDecisionResult(item=updated)
