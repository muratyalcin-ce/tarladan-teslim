from app.security import hash_password, normalize_email, verify_password


def test_hash_password_is_not_plaintext_and_verifies():
    password = "CokGizliParola!42"
    hashed = hash_password(password)

    assert hashed != password
    assert password not in hashed
    assert hashed.startswith("$argon2")
    assert verify_password(password, hashed) is True
    assert verify_password("YanlisParola!42", hashed) is False


def test_normalize_email_strips_and_lowercases():
    assert normalize_email("  Uretici.Ornek@Tarladan.TEST \n") == "uretici.ornek@tarladan.test"
