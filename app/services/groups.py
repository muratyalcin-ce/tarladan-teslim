import logging
import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.errors import UNEXPECTED_ERROR_MESSAGE, is_db_connection_error
from app.models.group_pickup_days import GroupPickupDay
from app.models.groups import Group
from app.models.memberships import Membership
from app.permissions import ROLE_CONSUMER, ROLE_MANAGER, ROLE_PRODUCER, STATUS_ACTIVE
from app.services.content_filter import CONTACT_INFO_MESSAGE, contains_contact_info

logger = logging.getLogger(__name__)

MIN_GROUP_NAME_LENGTH = 2
MAX_GROUP_NAME_LENGTH = 120
MIN_PICKUP_POINT_LENGTH = 2
MAX_PICKUP_POINT_LENGTH = 255
MIN_PICKUP_WINDOW_DAYS = 1
MAX_PICKUP_WINDOW_DAYS = 7
DEFAULT_PICKUP_WINDOW_DAYS = 7
MIN_PICKUP_DAYS = 2
MAX_PICKUP_DAYS = 3
MIN_WEEKDAY = 1
MAX_WEEKDAY = 7

# Values match GroupPickupDay.weekday (ISO: 1 = Monday ... 7 = Sunday).
WEEKDAYS: tuple[tuple[int, str], ...] = (
    (1, "Pazartesi"),
    (2, "Salı"),
    (3, "Çarşamba"),
    (4, "Perşembe"),
    (5, "Cuma"),
    (6, "Cumartesi"),
    (7, "Pazar"),
)
WEEKDAY_LABELS: dict[int, str] = dict(WEEKDAYS)

ROLE_LABELS: dict[str, str] = {
    ROLE_MANAGER: "Grup Yöneticisi",
    ROLE_PRODUCER: "Üretici",
    ROLE_CONSUMER: "Tüketici",
}

# Group.invite_code is String(64); 24 random bytes encode to 32 URL-safe chars (192 bits).
INVITE_CODE_BYTES = 24
MAX_INVITE_CODE_ATTEMPTS = 5

_ASCII_INT_RE = re.compile(r"^[+-]?\d+$", re.ASCII)


@dataclass(slots=True)
class GroupCreationResult:
    group: Group | None = None
    field_errors: dict[str, str] = field(default_factory=dict)
    error: str | None = None

    @property
    def is_success(self) -> bool:
        return self.group is not None


@dataclass(slots=True)
class GroupUpdateResult:
    group: Group | None = None
    field_errors: dict[str, str] = field(default_factory=dict)
    error: str | None = None

    @property
    def is_success(self) -> bool:
        return self.group is not None


def generate_invite_code() -> str:
    """Generate a cryptographically secure URL-safe invite code."""
    return secrets.token_urlsafe(INVITE_CODE_BYTES)


def build_invite_path(invite_code: str) -> str:
    """Build the relative invite path for a group's invite code."""
    return f"/join/{invite_code}"


def get_role_label(role: str) -> str:
    """Return the Turkish display label for a membership role."""
    return ROLE_LABELS.get(role, role)


def format_pickup_day_labels(group: Group) -> list[str]:
    """Return the group's pickup days as sorted Turkish weekday labels."""
    sorted_weekdays = sorted(day.weekday for day in group.pickup_days)
    return [WEEKDAY_LABELS[weekday] for weekday in sorted_weekdays if weekday in WEEKDAY_LABELS]


async def get_group_with_pickup_days(
    db: AsyncSession,
    *,
    group_id: int,
) -> Group | None:
    """Fetch a group together with its pickup days."""
    result = await db.execute(
        select(Group).options(selectinload(Group.pickup_days)).where(Group.id == group_id)
    )
    return result.scalar_one_or_none()


async def list_user_groups(db: AsyncSession, *, user_id: int) -> list[dict]:
    """Return the active groups of a user, with role and pickup details."""
    result = await db.execute(
        select(
            Group.id,
            Group.name,
            Group.pickup_point,
            Group.pickup_window_days,
            Membership.role,
            Membership.id.label("membership_id"),
        )
        .join(Membership, Membership.group_id == Group.id)
        .where(
            Membership.user_id == user_id,
            Membership.status == STATUS_ACTIVE,
        )
        .order_by(Group.name, Group.id)
    )
    return [
        {
            "group_id": row.id,
            "name": row.name,
            "pickup_point": row.pickup_point,
            "pickup_window_days": row.pickup_window_days,
            "membership_id": row.membership_id,
            "role": row.role,
            "role_label": get_role_label(row.role),
        }
        for row in result.all()
    ]


def parse_preserved_pickup_days(raw_pickup_days: Sequence[str] | None) -> list[int]:
    """Extract valid, deduplicated ISO weekday integers for form preservation."""
    preserved: list[int] = []
    seen: set[int] = set()
    for item in raw_pickup_days or ():
        raw = item.strip()
        if not _ASCII_INT_RE.match(raw):
            continue
        day = int(raw)
        if MIN_WEEKDAY <= day <= MAX_WEEKDAY and day not in seen:
            seen.add(day)
            preserved.append(day)
    return preserved


def _validate_schedule_input(
    *,
    pickup_days: Sequence[str] | None,
    pickup_window_days: str,
) -> tuple[list[int], int, dict[str, str]]:
    """Validate pickup days and pickup window; shared by group creation and settings."""
    field_errors: dict[str, str] = {}

    raw_window = pickup_window_days.strip()
    parsed_window_days = DEFAULT_PICKUP_WINDOW_DAYS
    if raw_window:
        if not _ASCII_INT_RE.match(raw_window):
            field_errors["pickup_window_days"] = (
                f"Alma süresi {MIN_PICKUP_WINDOW_DAYS} ile {MAX_PICKUP_WINDOW_DAYS} "
                "arasında bir tam sayı olmalıdır."
            )
        else:
            candidate_window = int(raw_window)
            if not (MIN_PICKUP_WINDOW_DAYS <= candidate_window <= MAX_PICKUP_WINDOW_DAYS):
                field_errors["pickup_window_days"] = (
                    f"Alma süresi {MIN_PICKUP_WINDOW_DAYS} ile {MAX_PICKUP_WINDOW_DAYS} "
                    "arasında bir tam sayı olmalıdır."
                )
            else:
                parsed_window_days = candidate_window

    raw_days = list(pickup_days or ())
    parsed_days: list[int] = []
    if not raw_days:
        field_errors["pickup_days"] = "Teslim günü seçimi zorunludur. Haftada 2 ya da 3 gün seçin."
    else:
        invalid_day = False
        for item in raw_days:
            raw_day = item.strip()
            if not _ASCII_INT_RE.match(raw_day):
                invalid_day = True
                break
            day = int(raw_day)
            if not (MIN_WEEKDAY <= day <= MAX_WEEKDAY):
                invalid_day = True
                break
            parsed_days.append(day)

        if invalid_day:
            field_errors["pickup_days"] = (
                "Geçersiz teslim günü seçimi. Haftada 2 ya da 3 gün seçin."
            )
        elif len(parsed_days) != len(set(parsed_days)):
            field_errors["pickup_days"] = "Aynı teslim günü birden fazla kez seçilemez."
        elif not (MIN_PICKUP_DAYS <= len(parsed_days) <= MAX_PICKUP_DAYS):
            field_errors["pickup_days"] = (
                "Haftada birbirinden farklı 2 ya da 3 teslim günü seçmelisiniz."
            )
        else:
            parsed_days.sort()

    return parsed_days, parsed_window_days, field_errors


def _validate_group_input(
    *,
    name: str,
    pickup_point: str,
    pickup_days: Sequence[str] | None,
    pickup_window_days: str,
) -> tuple[str, str, list[int], int, dict[str, str]]:
    field_errors: dict[str, str] = {}

    cleaned_name = name.strip()
    if not cleaned_name:
        field_errors["name"] = "Grup adı zorunludur."
    elif len(cleaned_name) < MIN_GROUP_NAME_LENGTH:
        field_errors["name"] = f"Grup adı en az {MIN_GROUP_NAME_LENGTH} karakter olmalıdır."
    elif len(cleaned_name) > MAX_GROUP_NAME_LENGTH:
        field_errors["name"] = f"Grup adı en fazla {MAX_GROUP_NAME_LENGTH} karakter olabilir."
    elif contains_contact_info(cleaned_name):
        field_errors["name"] = CONTACT_INFO_MESSAGE

    cleaned_pickup_point = pickup_point.strip()
    if not cleaned_pickup_point:
        field_errors["pickup_point"] = "Teslim noktası zorunludur."
    elif len(cleaned_pickup_point) < MIN_PICKUP_POINT_LENGTH:
        field_errors["pickup_point"] = (
            f"Teslim noktası en az {MIN_PICKUP_POINT_LENGTH} karakter olmalıdır."
        )
    elif len(cleaned_pickup_point) > MAX_PICKUP_POINT_LENGTH:
        field_errors["pickup_point"] = (
            f"Teslim noktası en fazla {MAX_PICKUP_POINT_LENGTH} karakter olabilir."
        )
    elif contains_contact_info(cleaned_pickup_point):
        field_errors["pickup_point"] = CONTACT_INFO_MESSAGE

    parsed_days, parsed_window_days, schedule_errors = _validate_schedule_input(
        pickup_days=pickup_days,
        pickup_window_days=pickup_window_days,
    )
    field_errors.update(schedule_errors)

    return cleaned_name, cleaned_pickup_point, parsed_days, parsed_window_days, field_errors


def _is_invite_code_collision(exc: IntegrityError) -> bool:
    orig = exc.orig
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if isinstance(constraint_name, str):
        return "invite_code" in constraint_name
    return "invite_code" in str(orig).lower()


async def create_group(
    db: AsyncSession,
    *,
    creator_user_id: int,
    name: str,
    pickup_point: str,
    pickup_days: Sequence[str] | None,
    pickup_window_days: str,
) -> GroupCreationResult:
    """Validate input and create a group, its pickup days, and manager membership atomically."""
    (
        cleaned_name,
        cleaned_pickup_point,
        parsed_days,
        parsed_window_days,
        field_errors,
    ) = _validate_group_input(
        name=name,
        pickup_point=pickup_point,
        pickup_days=pickup_days,
        pickup_window_days=pickup_window_days,
    )
    if field_errors:
        return GroupCreationResult(field_errors=field_errors)

    for _ in range(MAX_INVITE_CODE_ATTEMPTS):
        group = Group(
            name=cleaned_name,
            pickup_point=cleaned_pickup_point,
            pickup_window_days=parsed_window_days,
            invite_code=generate_invite_code(),
            created_by_user_id=creator_user_id,
        )
        group.pickup_days = [GroupPickupDay(weekday=day) for day in parsed_days]

        try:
            db.add(group)
            await db.flush()

            membership = Membership(
                user_id=creator_user_id,
                group_id=group.id,
                role=ROLE_MANAGER,
                status=STATUS_ACTIVE,
            )
            db.add(membership)
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            if _is_invite_code_collision(exc):
                continue
            logger.warning("Group creation integrity error: %s", type(exc).__name__)
            return GroupCreationResult(error=UNEXPECTED_ERROR_MESSAGE)
        except SQLAlchemyError as exc:
            await db.rollback()
            if is_db_connection_error(exc):
                # The handler turns this into 503 (FR-4.10.22).
                raise
            logger.warning("Group creation database error: %s", type(exc).__name__)
            return GroupCreationResult(error=UNEXPECTED_ERROR_MESSAGE)

        return GroupCreationResult(group=group)

    logger.warning("Group creation exhausted invite code retry attempts")
    return GroupCreationResult(error=UNEXPECTED_ERROR_MESSAGE)


async def update_group_settings(
    db: AsyncSession,
    *,
    group: Group,
    pickup_days: Sequence[str] | None,
    pickup_window_days: str,
) -> GroupUpdateResult:
    """Validate and update only pickup days and pickup window atomically (FR-4.2.21, FR-4.2.23).

    Group name and pickup point are not editable from settings.
    """
    parsed_days, parsed_window_days, field_errors = _validate_schedule_input(
        pickup_days=pickup_days,
        pickup_window_days=pickup_window_days,
    )
    if field_errors:
        return GroupUpdateResult(field_errors=field_errors)

    group.pickup_window_days = parsed_window_days

    target_days = set(parsed_days)
    existing_by_day = {day.weekday: day for day in group.pickup_days}

    for existing_day in list(group.pickup_days):
        if existing_day.weekday not in target_days:
            group.pickup_days.remove(existing_day)

    for weekday in parsed_days:
        if weekday not in existing_by_day:
            group.pickup_days.append(GroupPickupDay(weekday=weekday))

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        logger.warning("Group update integrity error: %s", type(exc).__name__)
        return GroupUpdateResult(error=UNEXPECTED_ERROR_MESSAGE)
    except SQLAlchemyError as exc:
        await db.rollback()
        if is_db_connection_error(exc):
            # The handler turns this into 503 (FR-4.10.22).
            raise
        logger.warning("Group update database error: %s", type(exc).__name__)
        return GroupUpdateResult(error=UNEXPECTED_ERROR_MESSAGE)

    return GroupUpdateResult(group=group)
