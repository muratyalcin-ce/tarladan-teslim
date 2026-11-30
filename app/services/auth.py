from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.users import User
from app.security import hash_password, normalize_email, verify_password

INVALID_CREDENTIALS_MESSAGE = "E-posta veya parola hatalı."
MAX_FAILED_LOGIN_ATTEMPTS = 5
LOCKOUT_DURATION = timedelta(minutes=15)

# Computed once so non-existent, inactive, or locked accounts still spend password-hash time.
_DUMMY_PASSWORD_HASH = hash_password("tarladan-teslim-dummy-password")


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
