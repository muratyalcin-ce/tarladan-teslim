from urllib.parse import quote, urlsplit

from pwdlib import PasswordHash

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128

_password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    """Hash a plain-text password using the recommended Argon2 configuration."""
    return _password_hash.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plain-text password against a stored Argon2 hash."""
    return _password_hash.verify(password, password_hash)


def normalize_email(email: str) -> str:
    """Normalize an email address by stripping whitespace and lowercasing."""
    return email.strip().lower()


def password_policy_errors(password: str) -> list[str]:
    """Return human-readable password policy failures for registration."""
    if not password:
        return ["Parola zorunludur."]

    errors: list[str] = []
    if len(password) < MIN_PASSWORD_LENGTH:
        errors.append(f"Parola en az {MIN_PASSWORD_LENGTH} karakter olmalıdır.")
    if len(password) > MAX_PASSWORD_LENGTH:
        errors.append(f"Parola en fazla {MAX_PASSWORD_LENGTH} karakter olabilir.")
    if not any(char.islower() for char in password):
        errors.append("Parola en az bir küçük harf içermelidir.")
    if not any(char.isupper() for char in password):
        errors.append("Parola en az bir büyük harf içermelidir.")
    if not any(char.isdigit() for char in password):
        errors.append("Parola en az bir rakam içermelidir.")
    if not any(not char.isalnum() for char in password):
        errors.append("Parola en az bir özel karakter içermelidir.")
    return errors


def get_safe_next_url(next_url: str | None) -> str | None:
    """Return a validated internal path starting with a single '/', or None if unsafe."""
    if not next_url:
        return None
    if next_url != next_url.strip():
        return None
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in next_url):
        return None
    if "\\" in next_url:
        return None
    if not next_url.startswith("/") or next_url.startswith("//"):
        return None

    parsed = urlsplit(next_url)
    if parsed.scheme or parsed.netloc:
        return None
    if not parsed.path.startswith("/") or parsed.path.startswith("//"):
        return None

    return next_url


def resolve_next_url(next_url: str | None, *, default: str = "/") -> str:
    """Return a validated internal redirect target, falling back to default."""
    return get_safe_next_url(next_url) or default


def build_login_redirect_url(next_url: str | None = None) -> str:
    """Build /login or /login?next=... when given a safe non-root internal target."""
    safe_next = get_safe_next_url(next_url)
    if not safe_next or safe_next == "/":
        return "/login"
    return f"/login?next={quote(safe_next, safe='/')}"
