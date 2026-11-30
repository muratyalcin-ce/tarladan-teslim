from app.security import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    hash_password,
    normalize_email,
    password_policy_errors,
    verify_password,
)


def test_hash_password_is_not_plaintext_and_verifies():
    password = "CokGizliParola!42"
    hashed = hash_password(password)

    assert hashed != password
    assert password not in hashed
    assert hashed.startswith("$argon2")
    assert verify_password(password, hashed) is True
    assert verify_password("YanlisParola!42", hashed) is False


def test_normalize_email_strips_and_lowercases():
    assert normalize_email("  Uretici.Ornek@Tarladan.Example \n") == (
        "uretici.ornek@tarladan.example"
    )


def test_password_policy_accepts_strong_password():
    assert password_policy_errors("GucluParola123!") == []


def test_password_policy_rejects_empty_password():
    assert password_policy_errors("") == ["Parola zorunludur."]


def test_password_policy_requires_minimum_length():
    short = "Aa1!" * 2  # 8 characters
    assert f"Parola en az {MIN_PASSWORD_LENGTH} karakter olmalıdır." in password_policy_errors(
        short
    )


def test_password_policy_rejects_too_long_password():
    too_long = "Aa1!" * (MAX_PASSWORD_LENGTH // 4 + 1)
    assert f"Parola en fazla {MAX_PASSWORD_LENGTH} karakter olabilir." in password_policy_errors(
        too_long
    )


def test_password_policy_requires_lowercase():
    assert "Parola en az bir küçük harf içermelidir." in password_policy_errors("GUCLU123!")


def test_password_policy_requires_uppercase():
    assert "Parola en az bir büyük harf içermelidir." in password_policy_errors("guclu123!")


def test_password_policy_requires_digit():
    assert "Parola en az bir rakam içermelidir." in password_policy_errors("GucluParola!")


def test_password_policy_requires_symbol():
    assert "Parola en az bir özel karakter içermelidir." in password_policy_errors("GucluParola123")
