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
