from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.users import User
from app.security import hash_password, normalize_email


async def create_user(
    session: AsyncSession,
    *,
    email: str = "ornek@tarladan.test",
    display_name: str = "Örnek Kullanıcı",
    password: str = "GucluParola123!",
    is_active: bool = True,
    failed_login_count: int = 0,
    locked_until: datetime | None = None,
    kvkk_accepted_at: datetime | None = None,
) -> User:
    """Create and persist a test user with an Argon2-hashed password."""
    user = User(
        email=normalize_email(email),
        display_name=display_name,
        password_hash=hash_password(password),
        is_active=is_active,
        failed_login_count=failed_login_count,
        locked_until=locked_until,
        kvkk_accepted_at=kvkk_accepted_at or datetime.now(UTC),
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user
