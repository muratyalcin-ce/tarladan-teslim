import pytest

from app.security import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    build_login_redirect_url,
    get_safe_next_url,
    hash_password,
    normalize_email,
    password_policy_errors,
    resolve_next_url,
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


@pytest.mark.parametrize(
    "valid_path",
    [
        "/",
        "/groups/new",
        "/join/abc123_XYZ-9",
        "/groups/42/settings?tab=days&page=2",
        "/groups/42#basvurular",
    ],
)
def test_get_safe_next_url_accepts_internal_paths(valid_path: str):
    assert get_safe_next_url(valid_path) == valid_path
    assert resolve_next_url(valid_path) == valid_path


@pytest.mark.parametrize(
    "unsafe_target",
    [
        None,
        "",
        "   ",
        " /groups/new",
        "/groups/new ",
        "groups/new",
        "https://evil.example/groups/new",
        "http://evil.example",
        "//evil.example",
        "///evil.example/path",
        r"/\evil.example",
        r"\/evil.example",
        "javascript:alert(1)",
        "data:text/html,<h1>x</h1>",
        "/groups/new\r\nSet-Cookie: hacked=1",
        "/groups/new\nLocation: https://evil.example",
        "\t//evil.example",
        "/groups/new\x00",
    ],
)
def test_get_safe_next_url_rejects_external_and_malformed_targets(unsafe_target: str | None):
    assert get_safe_next_url(unsafe_target) is None
    assert resolve_next_url(unsafe_target) == "/"


def test_build_login_redirect_url_encodes_safe_targets_and_ignores_unsafe():
    assert build_login_redirect_url(None) == "/login"
    assert build_login_redirect_url("/") == "/login"
    assert build_login_redirect_url("https://evil.example") == "/login"
    assert build_login_redirect_url("//evil.example") == "/login"
    assert build_login_redirect_url("/groups/new") == "/login?next=/groups/new"
    assert (
        build_login_redirect_url("/groups/42?tab=days&page=2")
        == "/login?next=/groups/42%3Ftab%3Ddays%26page%3D2"
    )
