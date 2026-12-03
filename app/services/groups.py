import logging
import re
import secrets
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.group_pickup_days import GroupPickupDay
from app.models.groups import Group
from app.models.memberships import Membership
from app.permissions import ROLE_MANAGER, STATUS_ACTIVE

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

# Group.invite_code is String(64); 24 random bytes encode to 32 URL-safe chars (192 bits).
INVITE_CODE_BYTES = 24
MAX_INVITE_CODE_ATTEMPTS = 5

UNEXPECTED_ERROR_MESSAGE = "Beklenmeyen bir hata oluştu. Daha sonra yeniden deneyin."

_ASCII_INT_RE = re.compile(r"^[+-]?\d+$", re.ASCII)


@dataclass(slots=True)
class GroupCreationResult:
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
    invite_code_generator: Callable[[], str] = generate_invite_code,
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
            invite_code=invite_code_generator(),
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
            logger.warning("Group creation database error: %s", type(exc).__name__)
            return GroupCreationResult(error=UNEXPECTED_ERROR_MESSAGE)

        result = await db.execute(
            select(Group).options(selectinload(Group.pickup_days)).where(Group.id == group.id)
        )
        return GroupCreationResult(group=result.scalar_one())

    logger.warning("Group creation exhausted invite code retry attempts")
    return GroupCreationResult(error=UNEXPECTED_ERROR_MESSAGE)
