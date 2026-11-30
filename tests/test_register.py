import json
import re
from base64 import b64decode
from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from httpx import ASGITransport, AsyncClient
from itsdangerous import TimestampSigner
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.main import BASE_DIR
from app.models.users import User
from app.routers import auth_router
from app.security import MAX_PASSWORD_LENGTH, verify_password
from app.services.auth import (
    DUPLICATE_EMAIL_MESSAGE,
    MAX_DISPLAY_NAME_LENGTH,
    register_user,
)
from app.session import SESSION_COOKIE_NAME, SESSION_MAX_AGE_SECONDS, configure_session_middleware
from tests.factories import create_user


def _extract_csrf(html: str) -> str:
    match = re.search(r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"', html)
    assert match is not None, "CSRF token input not found in HTML"
    return match.group(1)


def _decode_session_cookie(cookie_value: str, secret: str) -> dict:
    raw_payload = TimestampSigner(secret).unsign(cookie_value)
    return json.loads(b64decode(raw_payload))


async def _count_users(db_session: AsyncSession) -> int:
    result = await db_session.execute(select(func.count()).select_from(User))
    return result.scalar_one()


async def test_get_register_contains_csrf_kvkk_and_submit_button(async_client):
    response = await async_client.get("/register")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert _extract_csrf(response.text)
    assert '<button type="submit">' in response.text
    assert 'name="kvkk_accepted"' in response.text
    assert 'href="/kvkk"' in response.text
    assert 'minlength="12"' in response.text
    assert "büyük/küçük harf, rakam ve özel karakter" in response.text


async def test_footer_links_to_kvkk(async_client):
    response = await async_client.get("/")

    assert '<a href="/kvkk"' in response.text
    assert "KVKK Aydınlatma Metni" in response.text


async def test_get_kvkk_page_renders_disclosure(async_client):
    response = await async_client.get("/kvkk")

    assert response.status_code == 200
    assert "KVKK Aydınlatma Metni" in response.text
    assert "6698" in response.text
    assert "30 gün" in response.text
    assert "Veri Sorumlusu" in response.text


async def test_register_success_creates_user_sets_session_and_redirects(
    async_client,
    db_session,
):
    get_resp = await async_client.get("/register")
    csrf = _extract_csrf(get_resp.text)

    before = datetime.now(UTC)
    post_resp = await async_client.post(
        "/register",
        data={
            "display_name": "  Ayşe   Yılmaz  ",
            "email": "  Ayse.Yilmaz@Example.com ",
            "password": "GucluParola123!",
            "password_confirm": "GucluParola123!",
            "kvkk_accepted": "1",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )
    after = datetime.now(UTC)

    assert post_resp.status_code == 303
    assert post_resp.headers["location"] == "/"

    cookie_header = post_resp.headers.get("set-cookie", "")
    assert f"{SESSION_COOKIE_NAME}=" in cookie_header
    parsed = SimpleCookie()
    parsed.load(cookie_header)
    morsel = parsed[SESSION_COOKIE_NAME]
    assert morsel["httponly"] is True
    assert morsel["samesite"].lower() == "lax"
    assert int(morsel["max-age"]) == SESSION_MAX_AGE_SECONDS

    result = await db_session.execute(select(User).where(User.email == "ayse.yilmaz@example.com"))
    user = result.scalar_one()
    assert user.display_name == "Ayşe Yılmaz"
    assert user.is_active is True
    assert user.password_hash.startswith("$argon2")
    assert "GucluParola123!" not in user.password_hash
    assert verify_password("GucluParola123!", user.password_hash) is True
    assert before - timedelta(seconds=1) <= user.kvkk_accepted_at <= after + timedelta(seconds=1)
    assert user.failed_login_count == 0
    assert user.locked_until is None

    session_data = _decode_session_cookie(morsel.value, get_settings().session_secret)
    assert session_data == {"user_id": user.id}

    already_logged_in_register = await async_client.get("/register", follow_redirects=False)
    assert already_logged_in_register.status_code == 303
    assert already_logged_in_register.headers["location"] == "/"

    already_logged_in_login = await async_client.get("/login", follow_redirects=False)
    assert already_logged_in_login.status_code == 303
    assert already_logged_in_login.headers["location"] == "/"


async def test_register_end_to_end_nav_logout_and_relogin(async_client):
    register_csrf = _extract_csrf((await async_client.get("/register")).text)
    register_resp = await async_client.post(
        "/register",
        data={
            "display_name": "Ayşe Yılmaz",
            "email": "ayse@example.com",
            "password": "GucluParola123!",
            "password_confirm": "GucluParola123!",
            "kvkk_accepted": "1",
            "csrf_token": register_csrf,
        },
        follow_redirects=False,
    )
    assert register_resp.status_code == 303

    home = await async_client.get("/")
    assert home.status_code == 200
    assert 'class="user-menu"' in home.text
    assert "Ayşe Yılmaz" in home.text
    assert "ayse@example.com" in home.text
    assert '<span class="avatar" aria-hidden="true">AY</span>' in home.text
    assert 'href="/login"' not in home.text
    assert 'href="/register"' not in home.text

    logout_csrf = _extract_csrf(home.text)
    logout_resp = await async_client.post(
        "/logout",
        data={"csrf_token": logout_csrf},
        follow_redirects=False,
    )
    assert logout_resp.status_code == 303

    login_csrf = _extract_csrf((await async_client.get("/login")).text)
    login_resp = await async_client.post(
        "/login",
        data={
            "email": "ayse@example.com",
            "password": "GucluParola123!",
            "csrf_token": login_csrf,
        },
        follow_redirects=False,
    )
    assert login_resp.status_code == 303
    assert login_resp.headers["location"] == "/"

    home_again = await async_client.get("/")
    assert 'class="user-menu"' in home_again.text
    assert "Ayşe Yılmaz" in home_again.text


async def test_register_rotates_previous_session_on_success(async_client):
    old_csrf = _extract_csrf((await async_client.get("/register")).text)

    post_resp = await async_client.post(
        "/register",
        data={
            "display_name": "Deniz Kaya",
            "email": "deniz@example.com",
            "password": "GucluParola123!",
            "password_confirm": "GucluParola123!",
            "kvkk_accepted": "1",
            "csrf_token": old_csrf,
        },
        follow_redirects=False,
    )
    assert post_resp.status_code == 303

    logout_with_old_csrf = await async_client.post(
        "/logout",
        data={"csrf_token": old_csrf},
        follow_redirects=False,
    )
    assert logout_with_old_csrf.status_code == 403


async def test_register_rejects_missing_or_invalid_csrf(async_client, db_session):
    await async_client.get("/register")

    missing_csrf = await async_client.post(
        "/register",
        data={
            "display_name": "CSRF Kullanıcısı",
            "email": "csrf@example.com",
            "password": "GizliParola123!",
            "password_confirm": "GizliParola123!",
            "kvkk_accepted": "1",
        },
    )
    assert missing_csrf.status_code == 403
    assert missing_csrf.headers["cache-control"] == "no-store"
    assert 'value="CSRF Kullanıcısı"' in missing_csrf.text
    assert 'value="csrf@example.com"' in missing_csrf.text
    assert "GizliParola123!" not in missing_csrf.text

    invalid_csrf = await async_client.post(
        "/register",
        data={
            "display_name": "CSRF Kullanıcısı",
            "email": "csrf@example.com",
            "password": "GizliParola123!",
            "password_confirm": "GizliParola123!",
            "kvkk_accepted": "1",
            "csrf_token": "gecersiz-token",
        },
    )
    assert invalid_csrf.status_code == 403
    assert invalid_csrf.headers["cache-control"] == "no-store"
    assert await _count_users(db_session) == 0


async def test_register_duplicate_email_returns_409_case_insensitively(
    async_client,
    db_session,
):
    await create_user(db_session, email="ali@example.com")
    csrf = _extract_csrf((await async_client.get("/register")).text)

    response = await async_client.post(
        "/register",
        data={
            "display_name": "Yeni Ali",
            "email": "  ALI@Example.com ",
            "password": "YeniParola123!",
            "password_confirm": "YeniParola123!",
            "kvkk_accepted": "1",
            "csrf_token": csrf,
        },
    )

    assert response.status_code == 409
    assert response.headers["cache-control"] == "no-store"
    assert DUPLICATE_EMAIL_MESSAGE in response.text
    assert 'value="Yeni Ali"' in response.text
    assert 'value="ALI@Example.com"' in response.text
    assert "YeniParola123!" not in response.text
    assert await _count_users(db_session) == 1

    session_data = _decode_session_cookie(
        async_client.cookies[SESSION_COOKIE_NAME],
        get_settings().session_secret,
    )
    assert "user_id" not in session_data


async def test_register_handles_unique_constraint_race_condition(monkeypatch, db_session):
    async def _raise_integrity_error(self):
        raise IntegrityError("INSERT INTO users ...", {}, Exception("duplicate key"))

    monkeypatch.setattr(AsyncSession, "commit", _raise_integrity_error)

    result = await register_user(
        db_session,
        display_name="Eşzamanlı Kullanıcı",
        email="race@example.com",
        password="GucluParola123!",
        password_confirm="GucluParola123!",
        kvkk_accepted=True,
    )

    assert result.is_success is False
    assert result.duplicate_email is True
    assert result.field_errors == {"email": DUPLICATE_EMAIL_MESSAGE}


@pytest.mark.parametrize(
    ("overrides", "expected_message"),
    [
        ({"display_name": "   "}, "Ad soyad zorunludur."),
        ({"display_name": "A"}, "Ad soyad en az 2 karakter olmalıdır."),
        (
            {"display_name": "A" * (MAX_DISPLAY_NAME_LENGTH + 1)},
            f"Ad soyad en fazla {MAX_DISPLAY_NAME_LENGTH} karakter olabilir.",
        ),
        ({"email": "   "}, "E-posta adresi zorunludur."),
        ({"email": "gecersiz-eposta"}, "Geçerli bir e-posta adresi girin."),
        ({"password": "", "password_confirm": ""}, "Parola zorunludur."),
        ({"password": "Kisa123", "password_confirm": "Kisa123"}, "Parola en az 12 karakter"),
        (
            {"password": "gucluparola123!", "password_confirm": "gucluparola123!"},
            "Parola en az bir büyük harf içermelidir.",
        ),
        (
            {"password": "GUCLUPAROLA123!", "password_confirm": "GUCLUPAROLA123!"},
            "Parola en az bir küçük harf içermelidir.",
        ),
        (
            {"password": "GucluParola!", "password_confirm": "GucluParola!"},
            "Parola en az bir rakam içermelidir.",
        ),
        (
            {"password": "GucluParola123", "password_confirm": "GucluParola123"},
            "Parola en az bir özel karakter içermelidir.",
        ),
        (
            {
                "password": "P" * (MAX_PASSWORD_LENGTH + 1),
                "password_confirm": "P" * (MAX_PASSWORD_LENGTH + 1),
            },
            f"Parola en fazla {MAX_PASSWORD_LENGTH} karakter olabilir.",
        ),
        ({"password_confirm": ""}, "Parola tekrarı zorunludur."),
        ({"password_confirm": "FarkliParola123!"}, "Parolalar eşleşmiyor."),
        ({"kvkk_accepted": ""}, "KVKK aydınlatma metnini onaylamanız gerekir."),
        ({"kvkk_accepted": "hayir"}, "KVKK aydınlatma metnini onaylamanız gerekir."),
    ],
)
async def test_register_validation_errors_return_422_without_creating_user(
    async_client,
    db_session,
    overrides,
    expected_message,
):
    csrf = _extract_csrf((await async_client.get("/register")).text)
    payload = {
        "display_name": "Geçerli İsim",
        "email": "gecerli@example.com",
        "password": "GucluParola123!",
        "password_confirm": "GucluParola123!",
        "kvkk_accepted": "1",
        "csrf_token": csrf,
        **overrides,
    }

    response = await async_client.post("/register", data=payload)

    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert expected_message in response.text
    assert 'aria-invalid="true"' in response.text
    if payload["password"]:
        assert payload["password"] not in response.text
    if payload["password_confirm"]:
        assert payload["password_confirm"] not in response.text
    assert await _count_users(db_session) == 0


async def test_register_preserves_safe_fields_and_never_echoes_passwords_on_error(async_client):
    csrf = _extract_csrf((await async_client.get("/register")).text)

    response = await async_client.post(
        "/register",
        data={
            "display_name": "Zeynep Demir",
            "email": "zeynep@example.com",
            "password": "BirinciParola123!",
            "password_confirm": "IkinciParola456!",
            "kvkk_accepted": "1",
            "csrf_token": csrf,
        },
    )

    assert response.status_code == 422
    assert 'value="Zeynep Demir"' in response.text
    assert 'value="zeynep@example.com"' in response.text
    assert "checked" in response.text
    assert "BirinciParola123!" not in response.text
    assert "IkinciParola456!" not in response.text


async def test_register_session_cookie_marks_secure_when_enabled(monkeypatch):
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    get_settings.cache_clear()
    try:
        prod_app = FastAPI()
        configure_session_middleware(prod_app)
        prod_app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
        prod_app.include_router(auth_router)

        transport = ASGITransport(app=prod_app)
        async with AsyncClient(transport=transport, base_url="https://testserver") as client:
            csrf = _extract_csrf((await client.get("/register")).text)
            resp = await client.post(
                "/register",
                data={
                    "display_name": "Canlı Kullanıcı",
                    "email": "prod-kayit@example.com",
                    "password": "DogruParola123!",
                    "password_confirm": "DogruParola123!",
                    "kvkk_accepted": "1",
                    "csrf_token": csrf,
                },
                follow_redirects=False,
            )

        assert resp.status_code == 303
        parsed = SimpleCookie()
        parsed.load(resp.headers["set-cookie"])
        morsel = parsed[SESSION_COOKIE_NAME]
        assert morsel["secure"] is True
        assert morsel["httponly"] is True
        assert morsel["samesite"].lower() == "lax"
        assert int(morsel["max-age"]) == SESSION_MAX_AGE_SECONDS
    finally:
        get_settings.cache_clear()
