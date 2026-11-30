from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.users import User
from app.security import hash_password, normalize_email, verify_password

INVALID_CREDENTIALS_MESSAGE = "E-posta veya parola hatalı."
DUPLICATE_EMAIL_MESSAGE = "Bu e-posta adresiyle zaten bir hesap kayıtlı."
MAX_FAILED_LOGIN_ATTEMPTS = 5
LOCKOUT_DURATION = timedelta(minutes=15)

MIN_DISPLAY_NAME_LENGTH = 2
MAX_DISPLAY_NAME_LENGTH = 120
MAX_EMAIL_LENGTH = 320
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128

# Computed once so non-existent, inactive, or locked accounts still spend password-hash time.
_DUMMY_PASSWORD_HASH = hash_password("tarladan-teslim-dummy-password")


@dataclass(slots=True)
class RegistrationResult:
    user: User | None = None
    field_errors: dict[str, str] = field(default_factory=dict)
    duplicate_email: bool = False

    @property
    def is_success(self) -> bool:
        return self.user is not None


async def register_user(
    db: AsyncSession,
    *,
    display_name: str,
    email: str,
    password: str,
    password_confirm: str,
    kvkk_accepted: bool,
) -> RegistrationResult:
    """Validate registration input, enforce email uniqueness, and create an active user."""
    field_errors: dict[str, str] = {}

    cleaned_name = " ".join(display_name.split())
    if not cleaned_name:
        field_errors["display_name"] = "Ad soyad zorunludur."
    elif len(cleaned_name) < MIN_DISPLAY_NAME_LENGTH:
        field_errors["display_name"] = (
            f"Ad soyad en az {MIN_DISPLAY_NAME_LENGTH} karakter olmalıdır."
        )
    elif len(cleaned_name) > MAX_DISPLAY_NAME_LENGTH:
        field_errors["display_name"] = (
            f"Ad soyad en fazla {MAX_DISPLAY_NAME_LENGTH} karakter olabilir."
        )

    raw_email = email.strip()
    normalized_email = ""
    if not raw_email:
        field_errors["email"] = "E-posta adresi zorunludur."
    else:
        try:
            email_info = validate_email(
                raw_email,
                check_deliverability=False,
                test_environment=True,
            )
            normalized_email = normalize_email(email_info.normalized)
        except EmailNotValidError:
            field_errors["email"] = "Geçerli bir e-posta adresi girin."
        else:
            if len(normalized_email) > MAX_EMAIL_LENGTH:
                field_errors["email"] = "Geçerli bir e-posta adresi girin."

    if not password:
        field_errors["password"] = "Parola zorunludur."
    elif len(password) < MIN_PASSWORD_LENGTH:
        field_errors["password"] = f"Parola en az {MIN_PASSWORD_LENGTH} karakter olmalıdır."
    elif len(password) > MAX_PASSWORD_LENGTH:
        field_errors["password"] = f"Parola en fazla {MAX_PASSWORD_LENGTH} karakter olabilir."

    if not password_confirm:
        field_errors["password_confirm"] = "Parola tekrarı zorunludur."
    elif password != password_confirm:
        field_errors["password_confirm"] = "Parolalar eşleşmiyor."

    if not kvkk_accepted:
        field_errors["kvkk_accepted"] = (
            "Devam etmek için KVKK aydınlatma metnini onaylamanız gerekir."
        )

    if field_errors:
        return RegistrationResult(field_errors=field_errors)

    existing = await db.execute(select(User.id).where(User.email == normalized_email))
    if existing.scalar_one_or_none() is not None:
        return RegistrationResult(
            field_errors={"email": DUPLICATE_EMAIL_MESSAGE},
            duplicate_email=True,
        )

    user = User(
        email=normalized_email,
        display_name=cleaned_name,
        password_hash=hash_password(password),
        is_active=True,
        kvkk_accepted_at=datetime.now(UTC),
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return RegistrationResult(
            field_errors={"email": DUPLICATE_EMAIL_MESSAGE},
            duplicate_email=True,
        )

    await db.refresh(user)
    return RegistrationResult(user=user)


async def authenticate_user(db: AsyncSession, email: str, password: str) -> User | None:
    """Authenticate an active, unlocked user by email and password, updating lockout state."""
    normalized = normalize_email(email)
    if not normalized:
        verify_password(password, _DUMMY_PASSWORD_HASH)
        return None

    result = await db.execute(select(User).where(User.email == normalized))
    user = result.scalar_one_or_none()
    now = datetime.now(UTC)

    if user is None or not user.is_active:
        verify_password(password, _DUMMY_PASSWORD_HASH)
        return None

    if user.locked_until is not None and user.locked_until > now:
        verify_password(password, _DUMMY_PASSWORD_HASH)
        return None

    if not verify_password(password, user.password_hash):
        if user.locked_until is not None and user.locked_until <= now:
            user.failed_login_count = 1
            user.locked_until = None
        else:
            user.failed_login_count += 1

        if user.failed_login_count >= MAX_FAILED_LOGIN_ATTEMPTS:
            user.locked_until = now + LOCKOUT_DURATION

        await db.commit()
        return None

    if user.failed_login_count != 0 or user.locked_until is not None:
        user.failed_login_count = 0
        user.locked_until = None
        await db.commit()

    return user
