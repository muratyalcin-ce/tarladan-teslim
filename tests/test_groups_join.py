import html as html_lib
import re
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

import app.routers.memberships as memberships_router_module
from app.errors import UNEXPECTED_ERROR_MESSAGE
from app.models.memberships import Membership
from app.permissions import (
    ROLE_CONSUMER,
    ROLE_MANAGER,
    ROLE_PRODUCER,
    STATUS_ACTIVE,
    STATUS_PENDING,
    STATUS_REJECTED,
    is_active_member,
    is_group_manager,
)
from app.services.memberships import (
    ALREADY_ACTIVE_MESSAGE,
    ALREADY_PENDING_MESSAGE,
    INVALID_INVITE_MESSAGE,
    ROLE_INVALID_MESSAGE,
    ROLE_REQUIRED_MESSAGE,
)
from tests.factories import create_group, create_membership, create_user


def _extract_form_csrf(html: str, action: str) -> str:
    form_match = re.search(
        rf'<form[^>]*\saction="{re.escape(action)}"[^>]*>(.*?)</form>',
        html,
        re.DOTALL,
    )
    assert form_match is not None, f"Form with action={action!r} not found"
    token_match = re.search(
        r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"',
        form_match.group(1),
    )
    assert token_match is not None, f"CSRF token not found in form action={action!r}"
    return token_match.group(1)


def _auth_hrefs(page_html: str) -> set[str]:
    """Collect every distinct link on the page that points to /login or /register."""
    hrefs = re.findall(r'href="(/(?:login|register)(?:\?[^"]*)?)"', page_html)
    return {html_lib.unescape(href) for href in hrefs}


def _hidden_next(page_html: str) -> dict[str, str]:
    """Return the hidden next field as form data, or an empty dict when it is absent."""
    match = re.search(r'<input[^>]*name="next"[^>]*value="([^"]*)"', page_html)
    return {"next": html_lib.unescape(match.group(1))} if match else {}


async def _open_only_auth_link(async_client, *, invite_path: str, path: str):
    """Open the invite page and follow its link to path; all such links must be identical."""
    invite_page = await async_client.get(invite_path)
    assert invite_page.status_code == 200
    hrefs = {href for href in _auth_hrefs(invite_page.text) if href.split("?")[0] == path}
    assert len(hrefs) == 1, f"Links to {path} differ: {sorted(hrefs)}"
    page = await async_client.get(hrefs.pop())
    assert page.status_code == 200
    return page


async def _login(async_client, *, email: str, password: str) -> None:
    login_page = await async_client.get("/login")
    assert login_page.status_code == 200
    response = await async_client.post(
        "/login",
        data={
            "email": email,
            "password": password,
            "csrf_token": _extract_form_csrf(login_page.text, "/login"),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


async def _get_join_csrf(async_client, *, invite_code: str) -> str:
    page = await async_client.get(f"/join/{invite_code}")
    assert page.status_code == 200
    return _extract_form_csrf(page.text, f"/join/{invite_code}")


async def _membership_count(db_session: AsyncSession) -> int:
    count = await db_session.scalar(select(func.count()).select_from(Membership))
    return int(count or 0)


async def _get_membership(
    db_session: AsyncSession,
    *,
    user_id: int,
    group_id: int,
) -> Membership | None:
    result = await db_session.execute(
        select(Membership)
        .where(
            Membership.user_id == user_id,
            Membership.group_id == group_id,
        )
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


def _capture_render_context(monkeypatch) -> list[dict]:
    captured: list[dict] = []
    original_render = memberships_router_module.render

    def _spy_render(request, name, context=None, status_code=200, headers=None):
        captured.append(dict(context or {}))
        return original_render(
            request,
            name,
            context=context,
            status_code=status_code,
            headers=headers,
        )

    monkeypatch.setattr(memberships_router_module, "render", _spy_render)
    return captured


async def test_join_get_anonymous_shows_group_and_login_register_links_without_form(
    async_client,
    db_session,
):
    creator = await create_user(db_session, email="kurucu@example.com")
    group = await create_group(
        db_session,
        creator=creator,
        name="Kadıköy Grubu",
        pickup_point="Moda Sahili",
        invite_code="gecerli-kod-123",
    )

    response = await async_client.get(f"/join/{group.invite_code}", follow_redirects=False)
    html = response.text

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "Kadıköy Grubu" in html
    assert "Moda Sahili" in html
    assert f'href="/login?next=/join/{group.invite_code}"' in html
    assert f'href="/register?next=/join/{group.invite_code}"' in html
    assert 'action="/join/' not in html
    assert 'name="role"' not in html


@pytest.mark.parametrize("logged_in", [False, True])
async def test_join_get_unknown_code_returns_404_without_group_info(
    async_client,
    db_session,
    logged_in: bool,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    await create_group(
        db_session,
        creator=creator,
        name="Gizli Kalmalı Grubu",
        pickup_point="Gizli Teslim Noktası",
    )
    if logged_in:
        user = await create_user(db_session, email="uye@example.com", password=password)
        await _login(async_client, email=user.email, password=password)

    response = await async_client.get("/join/olmayan-kod-999", follow_redirects=False)

    assert response.status_code == 404
    assert INVALID_INVITE_MESSAGE in response.text
    assert "Gizli Kalmalı Grubu" not in response.text
    assert "Gizli Teslim Noktası" not in response.text


async def test_join_anonymous_login_flow_returns_to_join_page(async_client, db_session):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    joiner = await create_user(db_session, email="katilimci@example.com", password=password)
    group = await create_group(
        db_session,
        creator=creator,
        name="Çankaya Grubu",
        pickup_point="Kızılay Meydanı",
        weekdays=(1, 4),
    )

    invite_page = await async_client.get(f"/join/{group.invite_code}", follow_redirects=False)
    assert invite_page.status_code == 200
    login_url = f"/login?next=/join/{group.invite_code}"
    assert f'href="{login_url}"' in invite_page.text

    login_page = await async_client.get(login_url)
    assert login_page.status_code == 200
    login_resp = await async_client.post(
        "/login",
        data={
            "email": joiner.email,
            "password": password,
            "next": f"/join/{group.invite_code}",
            "csrf_token": _extract_form_csrf(login_page.text, "/login"),
        },
        follow_redirects=False,
    )
    assert login_resp.status_code == 303
    assert login_resp.headers["location"] == f"/join/{group.invite_code}"

    join_page = await async_client.get(login_resp.headers["location"])
    assert join_page.status_code == 200
    assert "Çankaya Grubu" in join_page.text


async def test_join_anonymous_register_flow_returns_to_join_page(async_client, db_session):
    creator = await create_user(db_session, email="kurucu@example.com")
    group = await create_group(db_session, creator=creator, name="Etimesgut Grubu")
    invite_path = f"/join/{group.invite_code}"

    invite_page = await async_client.get(invite_path, follow_redirects=False)
    assert invite_page.status_code == 200
    register_url = f"/register?next={invite_path}"
    assert f'href="{register_url}"' in invite_page.text

    register_page = await async_client.get(register_url)
    assert register_page.status_code == 200
    assert f'<input type="hidden" name="next" value="{invite_path}">' in register_page.text
    assert f'href="/login?next={invite_path}"' in register_page.text

    register_resp = await async_client.post(
        "/register",
        data={
            "display_name": "Yeni Katılımcı",
            "email": "yeni-katilimci@example.com",
            "password": "GucluParola123!",
            "password_confirm": "GucluParola123!",
            "kvkk_accepted": "1",
            "next": invite_path,
            "csrf_token": _extract_form_csrf(register_page.text, "/register"),
        },
        follow_redirects=False,
    )
    assert register_resp.status_code == 303
    assert register_resp.headers["location"] == invite_path

    join_page = await async_client.get(invite_path)
    assert join_page.status_code == 200
    assert "Etimesgut Grubu" in join_page.text
    assert f'action="{invite_path}"' in join_page.text


async def test_join_page_auth_links_all_carry_invite_path(async_client, db_session):
    """FR-4.3.6: davet sayfasındaki tüm giriş ve kayıt bağlantıları davet adresini taşır."""
    creator = await create_user(db_session, email="kurucu@example.com")
    group = await create_group(db_session, creator=creator)
    invite_path = f"/join/{group.invite_code}"

    page = await async_client.get(invite_path)

    assert page.status_code == 200
    assert _auth_hrefs(page.text) == {
        f"/login?next={invite_path}",
        f"/register?next={invite_path}",
    }


@pytest.mark.parametrize("path", ["/login", "/register"])
async def test_auth_page_links_keep_existing_next(async_client, path: str):
    """FR-4.3.6, FR-4.1.25: giriş ve kayıt sayfaları arasında geçişte next korunur."""
    page = await async_client.get(f"{path}?next=/join/davet-kodu-123")

    assert page.status_code == 200
    assert _auth_hrefs(page.text) == {
        "/login?next=/join/davet-kodu-123",
        "/register?next=/join/davet-kodu-123",
    }


@pytest.mark.parametrize("path", ["/login", "/register"])
@pytest.mark.parametrize("unsafe_next", [None, "https://evil.example/phish", "//evil.example"])
async def test_auth_page_links_stay_plain_without_safe_next(
    async_client,
    path: str,
    unsafe_next: str | None,
):
    """FR-4.1.26: next yoksa ya da güvensizse hiçbir bağlantı next taşımaz."""
    query = f"?next={quote(unsafe_next, safe='')}" if unsafe_next else ""

    page = await async_client.get(f"{path}{query}")

    assert page.status_code == 200
    assert _auth_hrefs(page.text) == {"/login", "/register"}


async def test_join_register_returns_to_invite_after_422(async_client, db_session):
    """FR-4.3.6, FR-4.1.25: kayıt formu hata verse de kullanıcı davet sayfasına döner."""
    creator = await create_user(db_session, email="kurucu@example.com")
    group = await create_group(db_session, creator=creator)
    invite_path = f"/join/{group.invite_code}"
    form = {
        "display_name": "Yeni Katılımcı",
        "email": "yeni-katilimci@example.com",
        "kvkk_accepted": "1",
    }

    register_page = await _open_only_auth_link(
        async_client,
        invite_path=invite_path,
        path="/register",
    )
    invalid = await async_client.post(
        "/register",
        data={
            **form,
            "password": "kisa",
            "password_confirm": "kisa",
            **_hidden_next(register_page.text),
            "csrf_token": _extract_form_csrf(register_page.text, "/register"),
        },
        follow_redirects=False,
    )
    assert invalid.status_code == 422

    corrected = await async_client.post(
        "/register",
        data={
            **form,
            "password": "GucluParola123!",
            "password_confirm": "GucluParola123!",
            **_hidden_next(invalid.text),
            "csrf_token": _extract_form_csrf(invalid.text, "/register"),
        },
        follow_redirects=False,
    )
    assert corrected.status_code == 303
    assert corrected.headers["location"] == invite_path


async def test_join_login_returns_to_invite_after_401(async_client, db_session):
    """FR-4.3.6, FR-4.1.25: hatalı girişten sonra doğru giriş davet sayfasına döner."""
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    joiner = await create_user(db_session, email="katilimci@example.com", password=password)
    group = await create_group(db_session, creator=creator)
    invite_path = f"/join/{group.invite_code}"
    joiner_email = joiner.email

    login_page = await _open_only_auth_link(
        async_client,
        invite_path=invite_path,
        path="/login",
    )
    failed = await async_client.post(
        "/login",
        data={
            "email": joiner_email,
            "password": "YanlisParola123!",
            **_hidden_next(login_page.text),
            "csrf_token": _extract_form_csrf(login_page.text, "/login"),
        },
        follow_redirects=False,
    )
    assert failed.status_code == 401

    success = await async_client.post(
        "/login",
        data={
            "email": joiner_email,
            "password": password,
            **_hidden_next(failed.text),
            "csrf_token": _extract_form_csrf(failed.text, "/login"),
        },
        follow_redirects=False,
    )
    assert success.status_code == 303
    assert success.headers["location"] == invite_path


@pytest.mark.parametrize("unsafe_next", ["https://evil.example/phish", "//evil.example"])
async def test_register_ignores_unsafe_next_and_redirects_home(
    async_client,
    db_session,
    unsafe_next: str,
):
    """FR-4.1.26: kayıtta dış adres forma yazılmaz, elle gönderilse de yok sayılır."""
    register_page = await async_client.get(f"/register?next={quote(unsafe_next, safe='')}")
    assert register_page.status_code == 200
    assert _hidden_next(register_page.text) == {}

    response = await async_client.post(
        "/register",
        data={
            "display_name": "Yeni Kullanıcı",
            "email": "yeni-kullanici@example.com",
            "password": "GucluParola123!",
            "password_confirm": "GucluParola123!",
            "kvkk_accepted": "1",
            "next": unsafe_next,
            "csrf_token": _extract_form_csrf(register_page.text, "/register"),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/"


async def test_join_post_anonymous_redirects_to_login_without_creating_membership(
    async_client,
    db_session,
):
    creator = await create_user(db_session, email="kurucu@example.com")
    group = await create_group(db_session, creator=creator)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_CONSUMER, "csrf_token": "herhangi-bir-token"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    assert await _membership_count(db_session) == 0


async def test_join_get_and_post_return_404_for_unknown_invite_code(async_client, db_session):
    password = "GucluParola123!"
    user = await create_user(db_session, email="uye@example.com", password=password)
    await _login(async_client, email=user.email, password=password)

    get_resp = await async_client.get("/join/gecersiz-davet-kodu")
    assert get_resp.status_code == 404
    assert get_resp.headers["cache-control"] == "no-store"
    assert INVALID_INVITE_MESSAGE in get_resp.text

    # Obtain a valid session CSRF token from an existing page before POSTing to unknown code.
    form_page = await async_client.get("/groups/new")
    csrf = _extract_form_csrf(form_page.text, "/groups/new")
    post_resp = await async_client.post(
        "/join/gecersiz-davet-kodu",
        data={"role": ROLE_CONSUMER, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert post_resp.status_code == 404
    assert post_resp.headers["cache-control"] == "no-store"
    assert INVALID_INVITE_MESSAGE in post_resp.text
    assert await _membership_count(db_session) == 0


async def test_join_get_shows_group_summary_and_only_consumer_producer_roles(
    async_client,
    db_session,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    user = await create_user(db_session, email="yeni-uye@example.com", password=password)
    group = await create_group(
        db_session,
        creator=creator,
        name="Bahçelievler Grubu",
        pickup_point="7. Cadde Girişi",
        pickup_window_days=5,
        weekdays=(2, 5),
    )

    await _login(async_client, email=user.email, password=password)
    response = await async_client.get(f"/join/{group.invite_code}")
    html = response.text

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "Bahçelievler Grubu" in html
    assert "7. Cadde Girişi" in html
    assert f'action="/join/{group.invite_code}"' in html
    assert 'value="consumer"' in html
    assert 'value="producer"' in html
    assert 'value="manager"' not in html


async def test_join_post_rejects_missing_or_invalid_csrf_and_preserves_role(
    async_client,
    db_session,
    monkeypatch,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    user = await create_user(db_session, email="uye@example.com", password=password)
    group = await create_group(db_session, creator=creator)

    await _login(async_client, email=user.email, password=password)
    captured = _capture_render_context(monkeypatch)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_PRODUCER, "csrf_token": "hatali-csrf"},
        follow_redirects=False,
    )

    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert captured[-1]["selected_role"] == ROLE_PRODUCER
    assert "Güvenlik doğrulaması" in response.text
    assert await _membership_count(db_session) == 0


@pytest.mark.parametrize(
    ("raw_role", "expected_message"),
    [
        ("", ROLE_REQUIRED_MESSAGE),
        ("   ", ROLE_REQUIRED_MESSAGE),
        (ROLE_MANAGER, ROLE_INVALID_MESSAGE),
        ("admin", ROLE_INVALID_MESSAGE),
        ("uretici", ROLE_INVALID_MESSAGE),
    ],
)
async def test_join_post_rejects_invalid_or_manager_role_with_422(
    async_client,
    db_session,
    monkeypatch,
    raw_role: str,
    expected_message: str,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    user = await create_user(db_session, email="uye@example.com", password=password)
    group = await create_group(db_session, creator=creator)

    await _login(async_client, email=user.email, password=password)
    csrf = await _get_join_csrf(async_client, invite_code=group.invite_code)
    captured = _capture_render_context(monkeypatch)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": raw_role, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert captured[-1]["field_errors"]["role"] == expected_message
    assert expected_message in response.text
    assert await _membership_count(db_session) == 0


async def test_join_post_role_error_is_shown_once(
    async_client,
    db_session,
    monkeypatch,
):
    """FR-4.3.15: the role error appears only under the role field, not repeated at the top."""
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    user = await create_user(db_session, email="uye@example.com", password=password)
    group = await create_group(db_session, creator=creator)

    await _login(async_client, email=user.email, password=password)
    csrf = await _get_join_csrf(async_client, invite_code=group.invite_code)
    captured = _capture_render_context(monkeypatch)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": "", "csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 422
    ctx = captured[-1]
    assert ctx["error"] == ctx["field_errors"]["role"] == ROLE_REQUIRED_MESSAGE
    assert response.text.count(ROLE_REQUIRED_MESSAGE) == 1


async def test_join_post_consumer_joins_directly_as_active_member_k006(async_client, db_session):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    consumer = await create_user(db_session, email="tuketici@example.com", password=password)
    group = await create_group(db_session, creator=creator)

    await _login(async_client, email=consumer.email, password=password)
    csrf = await _get_join_csrf(async_client, invite_code=group.invite_code)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_CONSUMER, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/groups/{group.id}"

    membership = await _get_membership(db_session, user_id=consumer.id, group_id=group.id)
    assert membership is not None
    assert membership.role == ROLE_CONSUMER
    assert membership.status == STATUS_ACTIVE
    assert await is_active_member(db_session, user_id=consumer.id, group_id=group.id) is True
    assert await is_group_manager(db_session, user_id=consumer.id, group_id=group.id) is False


async def test_join_post_producer_starts_pending_and_shows_waiting_status_k006(
    async_client,
    db_session,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    producer = await create_user(db_session, email="uretici@example.com", password=password)
    group = await create_group(db_session, creator=creator, name="Eryaman Grubu")

    await _login(async_client, email=producer.email, password=password)
    csrf = await _get_join_csrf(async_client, invite_code=group.invite_code)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_PRODUCER, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/join/{group.invite_code}"

    membership = await _get_membership(db_session, user_id=producer.id, group_id=group.id)
    assert membership is not None
    assert membership.role == ROLE_PRODUCER
    assert membership.status == STATUS_PENDING
    assert await is_active_member(db_session, user_id=producer.id, group_id=group.id) is False

    follow_up = await async_client.get(f"/join/{group.invite_code}")
    assert follow_up.status_code == 200
    assert "onayı bekleniyor" in follow_up.text
    assert f'action="/join/{group.invite_code}"' not in follow_up.text


@pytest.mark.parametrize("existing_role", [ROLE_MANAGER, ROLE_PRODUCER, ROLE_CONSUMER])
async def test_join_existing_active_member_redirects_on_get_and_conflicts_on_post(
    async_client,
    db_session,
    existing_role: str,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    member = await create_user(
        db_session,
        email=f"aktif-{existing_role}@example.com",
        password=password,
    )
    group = await create_group(db_session, creator=creator)
    await create_membership(
        db_session,
        user=member,
        group=group,
        role=existing_role,
        status=STATUS_ACTIVE,
    )

    await _login(async_client, email=member.email, password=password)

    get_resp = await async_client.get(f"/join/{group.invite_code}", follow_redirects=False)
    assert get_resp.status_code == 303
    assert get_resp.headers["location"] == f"/groups/{group.id}"

    form_page = await async_client.get("/groups/new")
    csrf = _extract_form_csrf(form_page.text, "/groups/new")
    post_resp = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_CONSUMER, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert post_resp.status_code == 409
    assert ALREADY_ACTIVE_MESSAGE in post_resp.text

    membership = await _get_membership(db_session, user_id=member.id, group_id=group.id)
    assert membership is not None
    assert membership.role == existing_role
    assert membership.status == STATUS_ACTIVE
    assert await _membership_count(db_session) == 1


async def test_join_post_ignores_client_supplied_status_for_producer(
    async_client,
    db_session,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    producer = await create_user(db_session, email="uretici@example.com", password=password)
    group = await create_group(db_session, creator=creator)

    await _login(async_client, email=producer.email, password=password)
    csrf = await _get_join_csrf(async_client, invite_code=group.invite_code)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_PRODUCER, "status": STATUS_ACTIVE, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/join/{group.invite_code}"
    membership = await _get_membership(db_session, user_id=producer.id, group_id=group.id)
    assert membership is not None
    assert membership.status == STATUS_PENDING


@pytest.mark.parametrize(
    ("role", "expected_status", "expected_location"),
    [
        (ROLE_CONSUMER, STATUS_ACTIVE, "/groups/{group_id}"),
        (ROLE_PRODUCER, STATUS_PENDING, "/join/{invite_code}"),
    ],
)
async def test_join_rejected_member_rejoins_by_updating_existing_membership(
    async_client,
    db_session,
    role: str,
    expected_status: str,
    expected_location: str,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    applicant = await create_user(
        db_session,
        email=f"reddedilen-{role}@example.com",
        password=password,
    )
    group = await create_group(db_session, creator=creator)
    await create_membership(
        db_session,
        user=applicant,
        group=group,
        role=role,
        status=STATUS_REJECTED,
    )
    count_before = await _membership_count(db_session)

    await _login(async_client, email=applicant.email, password=password)

    get_resp = await async_client.get(f"/join/{group.invite_code}")
    assert get_resp.status_code == 200
    assert "reddedilmiştir" in get_resp.text
    assert f'action="/join/{group.invite_code}"' in get_resp.text
    csrf = _extract_form_csrf(get_resp.text, f"/join/{group.invite_code}")

    post_resp = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": role, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert post_resp.status_code == 303
    assert post_resp.headers["location"] == expected_location.format(
        group_id=group.id,
        invite_code=group.invite_code,
    )
    membership = await _get_membership(db_session, user_id=applicant.id, group_id=group.id)
    assert membership is not None
    assert membership.role == role
    assert membership.status == expected_status
    assert await _membership_count(db_session) == count_before
    user_rows = await db_session.scalar(
        select(func.count())
        .select_from(Membership)
        .where(Membership.user_id == applicant.id, Membership.group_id == group.id)
    )
    assert user_rows == 1


async def test_join_existing_pending_member_cannot_reapply(
    async_client,
    db_session,
):
    existing_status = STATUS_PENDING
    expected_conflict_message = ALREADY_PENDING_MESSAGE
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    applicant = await create_user(
        db_session,
        email=f"basvuru-{existing_status}@example.com",
        password=password,
    )
    group = await create_group(db_session, creator=creator)
    await create_membership(
        db_session,
        user=applicant,
        group=group,
        role=ROLE_PRODUCER,
        status=existing_status,
    )

    await _login(async_client, email=applicant.email, password=password)

    get_resp = await async_client.get(f"/join/{group.invite_code}")
    assert get_resp.status_code == 200
    assert "onayı bekleniyor" in get_resp.text
    assert f'action="/join/{group.invite_code}"' not in get_resp.text

    form_page = await async_client.get("/groups/new")
    csrf = _extract_form_csrf(form_page.text, "/groups/new")
    post_resp = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_CONSUMER, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert post_resp.status_code == 409
    assert expected_conflict_message in post_resp.text

    membership = await _get_membership(db_session, user_id=applicant.id, group_id=group.id)
    assert membership is not None
    assert membership.role == ROLE_PRODUCER
    assert membership.status == existing_status
    assert await _membership_count(db_session) == 1


async def test_join_post_handles_concurrent_unique_violation_as_409(
    async_client,
    db_session,
    monkeypatch,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    user = await create_user(db_session, email="yarisan@example.com", password=password)
    group = await create_group(db_session, creator=creator)

    await _login(async_client, email=user.email, password=password)
    csrf = await _get_join_csrf(async_client, invite_code=group.invite_code)

    async def _simulate_unique_violation(self):
        orig = SimpleNamespace(diag=SimpleNamespace(constraint_name="uq_memberships_user_group"))
        raise IntegrityError("INSERT INTO memberships", {}, orig)

    monkeypatch.setattr(AsyncSession, "commit", _simulate_unique_violation)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_CONSUMER, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 409
    assert response.headers["cache-control"] == "no-store"
    assert ALREADY_ACTIVE_MESSAGE in response.text

    monkeypatch.undo()
    assert await _membership_count(db_session) == 0


async def test_join_post_rolls_back_on_database_error_and_returns_500(
    async_client,
    db_session,
    monkeypatch,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    user = await create_user(db_session, email="hata@example.com", password=password)
    group = await create_group(db_session, creator=creator)

    await _login(async_client, email=user.email, password=password)
    csrf = await _get_join_csrf(async_client, invite_code=group.invite_code)

    async def _fail_commit(self):
        raise OperationalError("COMMIT", {}, Exception("simulated db failure"))

    monkeypatch.setattr(AsyncSession, "commit", _fail_commit)

    response = await async_client.post(
        f"/join/{group.invite_code}",
        data={"role": ROLE_PRODUCER, "csrf_token": csrf},
        follow_redirects=False,
    )

    assert response.status_code == 500
    assert response.headers["cache-control"] == "no-store"
    assert UNEXPECTED_ERROR_MESSAGE in response.text

    monkeypatch.undo()
    assert await _membership_count(db_session) == 0
