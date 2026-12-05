import logging
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.errors import UNEXPECTED_ERROR_MESSAGE, is_db_connection_error
from app.models.groups import Group
from app.models.memberships import Membership
from app.permissions import (
    ROLE_CONSUMER,
    ROLE_PRODUCER,
    STATUS_ACTIVE,
    STATUS_PENDING,
    STATUS_REJECTED,
)

logger = logging.getLogger(__name__)

JOINABLE_ROLES: tuple[str, ...] = (ROLE_CONSUMER, ROLE_PRODUCER)

JOIN_ROLE_OPTIONS: tuple[tuple[str, str, str], ...] = (
    (ROLE_CONSUMER, "Tüketici", "Gruba doğrudan katılabilirsiniz."),
    (ROLE_PRODUCER, "Üretici", "Başvurunuz Grup Yöneticisinin onayından sonra etkinleşir."),
)

INVALID_INVITE_MESSAGE = "Davet bağlantısı geçersiz veya bulunamadı."
ROLE_REQUIRED_MESSAGE = "Katılım rolü seçimi zorunludur."
ROLE_INVALID_MESSAGE = (
    "Geçersiz rol seçimi. Yalnızca Tüketici veya Üretici olarak katılabilirsiniz."
)
ALREADY_ACTIVE_MESSAGE = "Bu gruba zaten aktif üyesiniz."
ALREADY_PENDING_MESSAGE = "Bu grup için zaten onay bekleyen bir üretici başvurunuz var."


@dataclass(slots=True)
class JoinGroupResult:
    membership: Membership | None = None
    existing_membership: Membership | None = None
    field_errors: dict[str, str] = field(default_factory=dict)
    conflict_message: str | None = None
    error: str | None = None

    @property
    def is_success(self) -> bool:
        return self.membership is not None

    @property
    def is_conflict(self) -> bool:
        return self.conflict_message is not None


def conflict_message_for_status(status: str) -> str:
    """Return the Turkish conflict message corresponding to an existing membership status."""
    if status == STATUS_PENDING:
        return ALREADY_PENDING_MESSAGE
    return ALREADY_ACTIVE_MESSAGE


async def get_group_by_invite_code(
    db: AsyncSession,
    *,
    invite_code: str,
) -> Group | None:
    """Fetch a group and its pickup days by exact invite code."""
    cleaned = invite_code.strip()
    if not cleaned:
        return None
    result = await db.execute(
        select(Group).options(selectinload(Group.pickup_days)).where(Group.invite_code == cleaned)
    )
    return result.scalar_one_or_none()


async def get_membership_for_user(
    db: AsyncSession,
    *,
    user_id: int,
    group_id: int,
) -> Membership | None:
    """Return any membership (active, pending, or rejected) for a user in a group."""
    result = await db.execute(
        select(Membership).where(
            Membership.user_id == user_id,
            Membership.group_id == group_id,
        )
    )
    return result.scalar_one_or_none()


def _is_membership_unique_violation(exc: IntegrityError) -> bool:
    orig = exc.orig
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if isinstance(constraint_name, str):
        return constraint_name == "uq_memberships_user_group"
    return "uq_memberships_user_group" in str(orig).lower()


async def join_group_by_invite(
    db: AsyncSession,
    *,
    user_id: int,
    group_id: int,
    role: str,
) -> JoinGroupResult:
    """Validate join role and create a consumer (active) or producer (pending) membership."""
    cleaned_role = role.strip()
    if not cleaned_role:
        return JoinGroupResult(field_errors={"role": ROLE_REQUIRED_MESSAGE})
    if cleaned_role not in JOINABLE_ROLES:
        return JoinGroupResult(field_errors={"role": ROLE_INVALID_MESSAGE})

    # K-006: consumers join immediately as active; producers start as pending manager approval.
    initial_status = STATUS_ACTIVE if cleaned_role == ROLE_CONSUMER else STATUS_PENDING

    existing = await get_membership_for_user(db, user_id=user_id, group_id=group_id)
    if existing is not None and existing.status == STATUS_REJECTED:
        # FR-4.3.14/17: a rejected membership is updated in place (rejected -> active/pending).
        existing.role = cleaned_role
        existing.status = initial_status
        try:
            await db.commit()
        except SQLAlchemyError as exc:
            await db.rollback()
            if is_db_connection_error(exc):
                # The handler turns this into 503 (FR-4.10.22).
                raise
            logger.warning("Group rejoin database error: %s", type(exc).__name__)
            return JoinGroupResult(error=UNEXPECTED_ERROR_MESSAGE)
        return JoinGroupResult(membership=existing)
    if existing is not None:
        return JoinGroupResult(
            existing_membership=existing,
            conflict_message=conflict_message_for_status(existing.status),
        )

    membership = Membership(
        user_id=user_id,
        group_id=group_id,
        role=cleaned_role,
        status=initial_status,
    )

    try:
        db.add(membership)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if _is_membership_unique_violation(exc):
            existing = await get_membership_for_user(db, user_id=user_id, group_id=group_id)
            conflict_msg = (
                conflict_message_for_status(existing.status)
                if existing is not None
                else ALREADY_ACTIVE_MESSAGE
            )
            return JoinGroupResult(
                existing_membership=existing,
                conflict_message=conflict_msg,
            )
        logger.warning("Group join integrity error: %s", type(exc).__name__)
        return JoinGroupResult(error=UNEXPECTED_ERROR_MESSAGE)
    except SQLAlchemyError as exc:
        await db.rollback()
        if is_db_connection_error(exc):
            # The handler turns this into 503 (FR-4.10.22).
            raise
        logger.warning("Group join database error: %s", type(exc).__name__)
        return JoinGroupResult(error=UNEXPECTED_ERROR_MESSAGE)

    return JoinGroupResult(membership=membership)
