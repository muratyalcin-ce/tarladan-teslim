import json
import re
from base64 import b64decode
from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from httpx import ASGITransport, AsyncClient
from itsdangerous import TimestampSigner

from app.config import get_settings
from app.main import BASE_DIR
from app.routers import auth_router
from app.services.auth import INVALID_CREDENTIALS_MESSAGE, MAX_FAILED_LOGIN_ATTEMPTS
from app.session import SESSION_COOKIE_NAME, SESSION_MAX_AGE_SECONDS, configure_session_middleware
from tests.factories import create_user


def _extract_csrf(html: str) -> str:
    match = re.search(r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"', html)
    assert match is not None, "CSRF token input not found in HTML"
    return match.group(1)


def _decode_session_cookie(cookie_value: str, secret: str) -> dict:
    raw_payload = TimestampSigner(secret).unsign(cookie_value)
    return json.loads(b64decode(raw_payload))


async def test_get_login_contains_csrf_and_submit_button(async_client):
    response = await async_client.get("/login")

    assert response.status_code == 200
    assert _extract_csrf(response.text)
    assert '<button type="submit">' in response.text


async def test_login_success_sets_session_cookie_and_redirects(async_client, db_session):
    user = await create_user(
        db_session,
        email="Tuketici@Tarladan.test",
        password="DogruParola123!",
    )

    get_resp = await async_client.get("/login")
    csrf = _extract_csrf(get_resp.text)

    post_resp = await async_client.post(
        "/login",
        data={
            "email": "  tuketici@tarladan.test ",
            "password": "DogruParola123!",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )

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

    session_data = _decode_session_cookie(morsel.value, get_settings().session_secret)
    assert session_data == {"user_id": user.id}

    # Authenticated user visiting GET /login is redirected to /
    already_logged_in = await async_client.get("/login", follow_redirects=False)
    assert already_logged_in.status_code == 303
    assert already_logged_in.headers["location"] == "/"


async def test_login_rotates_previous_session_on_success(async_client, db_session):
    user = await create_user(db_session, email="rotasyon@tarladan.test", password="Parola123!")

    get_resp = await async_client.get("/login")
    old_csrf = _extract_csrf(get_resp.text)

    post_resp = await async_client.post(
        "/login",
        data={
            "email": "rotasyon@tarladan.test",
            "password": "Parola123!",
            "csrf_token": old_csrf,
        },
        follow_redirects=False,
    )

    assert post_resp.status_code == 303
    session_data = _decode_session_cookie(
        post_resp.cookies[SESSION_COOKIE_NAME],
        get_settings().session_secret,
    )
    assert session_data == {"user_id": user.id}

    # Reusing the pre-login CSRF token must fail because the old session was cleared.
    logout_with_old_csrf = await async_client.post(
        "/logout",
        data={"csrf_token": old_csrf},
        follow_redirects=False,
    )
    assert logout_with_old_csrf.status_code == 403


async def test_login_wrong_password_returns_401_and_preserves_only_email(
    async_client,
    db_session,
):
    await create_user(db_session, email="ali@tarladan.test", password="DogruParola123!")
    csrf = _extract_csrf((await async_client.get("/login")).text)

    response = await async_client.post(
        "/login",
        data={
            "email": "ali@tarladan.test",
            "password": "YanlisParola999!",
            "csrf_token": csrf,
        },
    )

    assert response.status_code == 401
    assert INVALID_CREDENTIALS_MESSAGE in response.text
    assert 'value="ali@tarladan.test"' in response.text
    assert "YanlisParola999!" not in response.text


async def test_login_unknown_email_returns_same_generic_401_message(async_client):
    csrf = _extract_csrf((await async_client.get("/login")).text)

    response = await async_client.post(
        "/login",
        data={
            "email": "yok@tarladan.test",
            "password": "HerhangiBirParola123!",
            "csrf_token": csrf,
        },
    )

    assert response.status_code == 401
    assert INVALID_CREDENTIALS_MESSAGE in response.text
    assert 'value="yok@tarladan.test"' in response.text


async def test_login_inactive_user_returns_same_generic_401_message(
    async_client,
    db_session,
):
    await create_user(
        db_session,
        email="pasif@tarladan.test",
        password="DogruParola123!",
        is_active=False,
    )
    csrf = _extract_csrf((await async_client.get("/login")).text)

    response = await async_client.post(
        "/login",
        data={
            "email": "pasif@tarladan.test",
            "password": "DogruParola123!",
            "csrf_token": csrf,
        },
    )

    assert response.status_code == 401
    assert INVALID_CREDENTIALS_MESSAGE in response.text
    assert SESSION_COOKIE_NAME not in response.cookies


async def test_login_and_logout_reject_missing_or_invalid_csrf(async_client, db_session):
    await create_user(db_session, email="csrf@tarladan.test", password="DogruParola123!")
    await async_client.get("/login")

    missing_csrf_login = await async_client.post(
        "/login",
        data={"email": "csrf@tarladan.test", "password": "DogruParola123!"},
    )
    assert missing_csrf_login.status_code == 403

    invalid_csrf_login = await async_client.post(
        "/login",
        data={
            "email": "csrf@tarladan.test",
            "password": "DogruParola123!",
            "csrf_token": "gecersiz-token",
        },
    )
    assert invalid_csrf_login.status_code == 403

    missing_csrf_logout = await async_client.post("/logout")
    assert missing_csrf_logout.status_code == 403

    invalid_csrf_logout = await async_client.post(
        "/logout",
        data={"csrf_token": "gecersiz-token"},
    )
    assert invalid_csrf_logout.status_code == 403


async def test_logout_clears_session_and_redirects_home(async_client, db_session):
    await create_user(db_session, email="cikis@tarladan.test", password="DogruParola123!")

    login_csrf = _extract_csrf((await async_client.get("/login")).text)
    login_resp = await async_client.post(
        "/login",
        data={
            "email": "cikis@tarladan.test",
            "password": "DogruParola123!",
            "csrf_token": login_csrf,
        },
        follow_redirects=False,
    )
    assert login_resp.status_code == 303

    # Fetch a page in the new session and extract the fresh session CSRF token.
    home_resp = await async_client.get("/")
    assert home_resp.status_code == 200
    session_data = _decode_session_cookie(
        async_client.cookies[SESSION_COOKIE_NAME],
        get_settings().session_secret,
    )
    post_login_csrf = session_data["_csrf_token"]

    logout_resp = await async_client.post(
        "/logout",
        data={"csrf_token": post_login_csrf},
        follow_redirects=False,
    )
    assert logout_resp.status_code == 303
    assert logout_resp.headers["location"] == "/"

    # After logout, GET /login should render the login form again instead of redirecting.
    login_again = await async_client.get("/login", follow_redirects=False)
    assert login_again.status_code == 200


async def test_account_locks_for_15_minutes_after_5_failed_logins(async_client, db_session):
    user = await create_user(db_session, email="kilit@tarladan.test", password="DogruParola123!")
    csrf = _extract_csrf((await async_client.get("/login")).text)

    for attempt in range(1, MAX_FAILED_LOGIN_ATTEMPTS + 1):
        resp = await async_client.post(
            "/login",
            data={
                "email": "kilit@tarladan.test",
                "password": f"Yanlis{attempt}",
                "csrf_token": csrf,
            },
        )
        assert resp.status_code == 401
        assert INVALID_CREDENTIALS_MESSAGE in resp.text

    await db_session.refresh(user)
    assert user.failed_login_count == MAX_FAILED_LOGIN_ATTEMPTS
    assert user.locked_until is not None
    remaining = user.locked_until - datetime.now(UTC)
    assert timedelta(minutes=14) < remaining <= timedelta(minutes=15)

    # Even the right password is rejected while locked.
    locked_resp = await async_client.post(
        "/login",
        data={
            "email": "kilit@tarladan.test",
            "password": "DogruParola123!",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )
    assert locked_resp.status_code == 401
    assert INVALID_CREDENTIALS_MESSAGE in locked_resp.text


async def test_successful_login_resets_failed_count_and_expired_lock(
    async_client,
    db_session,
):
    expired_lock = datetime.now(UTC) - timedelta(minutes=1)
    user = await create_user(
        db_session,
        email="sifirla@tarladan.test",
        password="DogruParola123!",
        failed_login_count=4,
        locked_until=expired_lock,
    )
    csrf = _extract_csrf((await async_client.get("/login")).text)

    resp = await async_client.post(
        "/login",
        data={
            "email": "sifirla@tarladan.test",
            "password": "DogruParola123!",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )

    assert resp.status_code == 303
    assert resp.headers["location"] == "/"

    await db_session.refresh(user)
    assert user.failed_login_count == 0
    assert user.locked_until is None


async def test_wrong_password_after_expired_lock_resets_counter_and_unlocks(
    async_client,
    db_session,
):
    expired_lock = datetime.now(UTC) - timedelta(minutes=1)
    user = await create_user(
        db_session,
        email="suresi-dolmus@tarladan.test",
        password="DogruParola123!",
        failed_login_count=MAX_FAILED_LOGIN_ATTEMPTS,
        locked_until=expired_lock,
    )
    csrf = _extract_csrf((await async_client.get("/login")).text)

    response = await async_client.post(
        "/login",
        data={
            "email": "suresi-dolmus@tarladan.test",
            "password": "YanlisParola123!",
            "csrf_token": csrf,
        },
    )

    assert response.status_code == 401
    assert INVALID_CREDENTIALS_MESSAGE in response.text

    await db_session.refresh(user)
    assert user.failed_login_count == 1
    assert user.locked_until is None


async def test_login_page_and_failed_login_are_not_cached(async_client, db_session):
    page = await async_client.get("/login")

    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"

    await create_user(db_session, email="cache@tarladan.test", password="DogruParola123!")
    csrf = _extract_csrf(page.text)
    failed = await async_client.post(
        "/login",
        data={
            "email": "cache@tarladan.test",
            "password": "YanlisParola123!",
            "csrf_token": csrf,
        },
    )

    assert failed.status_code == 401
    assert failed.headers["cache-control"] == "no-store"


async def test_authenticated_nav_opens_user_menu_and_logout_works(async_client, db_session):
    await create_user(db_session)

    login_csrf = _extract_csrf((await async_client.get("/login")).text)
    login_response = await async_client.post(
        "/login",
        data={
            "email": "ornek@tarladan.test",
            "password": "GucluParola123!",
            "csrf_token": login_csrf,
        },
        follow_redirects=False,
    )
    assert login_response.status_code == 303

    home = await async_client.get("/")
    assert home.status_code == 200
    assert 'class="user-menu"' in home.text
    assert "Örnek Kullanıcı" in home.text
    assert '<span class="avatar" aria-hidden="true">ÖK</span>' in home.text
    assert "Profilim" in home.text
    assert "Siparişlerim" in home.text
    assert "Bildirimler" in home.text
    assert 'aria-disabled="true"' in home.text
    assert 'action="/logout"' in home.text
    assert 'href="/login"' not in home.text
    assert 'href="/register"' not in home.text

    logout_csrf = _extract_csrf(home.text)
    logout_response = await async_client.post(
        "/logout",
        data={"csrf_token": logout_csrf},
        follow_redirects=False,
    )
    assert logout_response.status_code == 303

    anonymous_home = await async_client.get("/")
    assert 'href="/login"' in anonymous_home.text
    assert 'href="/register"' in anonymous_home.text
    assert "Çıkış" not in anonymous_home.text


async def test_session_cookie_marks_secure_when_enabled(monkeypatch, db_session):
    await create_user(db_session, email="prod@tarladan.test", password="DogruParola123!")

    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    get_settings.cache_clear()
    try:
        prod_app = FastAPI()
        configure_session_middleware(prod_app)
        prod_app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
        prod_app.include_router(auth_router)

        transport = ASGITransport(app=prod_app)
        async with AsyncClient(transport=transport, base_url="https://testserver") as client:
            csrf = _extract_csrf((await client.get("/login")).text)
            resp = await client.post(
                "/login",
                data={
                    "email": "prod@tarladan.test",
                    "password": "DogruParola123!",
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
