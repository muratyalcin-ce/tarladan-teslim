import re

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

import app.routers.groups as groups_router_module
from app.errors import NOT_FOUND_MESSAGE, UNEXPECTED_ERROR_MESSAGE, VALIDATION_ERROR_MESSAGE
from app.models.groups import Group
from app.permissions import (
    ROLE_CONSUMER,
    ROLE_MANAGER,
    ROLE_PRODUCER,
    STATUS_ACTIVE,
    STATUS_PENDING,
    STATUS_REJECTED,
)
from app.services.groups import (
    DEFAULT_PICKUP_WINDOW_DAYS,
    build_invite_path,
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


async def _get_settings_csrf(async_client, *, group_id: int) -> str:
    settings_page = await async_client.get(f"/groups/{group_id}/settings")
    assert settings_page.status_code == 200
    return _extract_form_csrf(settings_page.text, f"/groups/{group_id}/settings")


async def _load_group(db_session: AsyncSession, group_id: int) -> Group:
    db_session.expire_all()
    result = await db_session.execute(
        select(Group).options(selectinload(Group.pickup_days)).where(Group.id == group_id)
    )
    return result.scalar_one()


def _capture_render_context(monkeypatch) -> list[dict]:
    captured: list[dict] = []
    original_render = groups_router_module.render

    def _spy_render(request, name, context=None, status_code=200, headers=None):
        captured.append(dict(context or {}))
        return original_render(
            request,
            name,
            context=context,
            status_code=status_code,
            headers=headers,
        )

    monkeypatch.setattr(groups_router_module, "render", _spy_render)
    return captured


async def test_group_detail_anonymous_redirects_to_login_with_next(async_client, db_session):
    creator = await create_user(db_session, email="kurucu@example.com")
    group = await create_group(db_session, creator=creator)

    response = await async_client.get(f"/groups/{group.id}", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == f"/login?next=/groups/{group.id}"


async def test_group_detail_shows_manager_info_invite_and_settings_link(async_client, db_session):
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    group = await create_group(
        db_session,
        creator=manager,
        name="Çankaya Üretici Grubu",
        pickup_point="Kızılay Teslim Noktası",
        pickup_window_days=5,
        weekdays=(2, 5),
    )
    await create_membership(
        db_session,
        user=manager,
        group=group,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )

    await _login(async_client, email=manager.email, password=password)
    response = await async_client.get(f"/groups/{group.id}")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "Çankaya Üretici Grubu" in response.text
    assert "Kızılay Teslim Noktası" in response.text
    assert "Salı, Cuma" in response.text
    assert "5 gün" in response.text
    assert "Grup Yöneticisi" in response.text
    assert "Davet bağlantısı" in response.text
    assert f"http://testserver/join/{group.invite_code}" in response.text
    assert 'id="invite-url"' in response.text
    assert 'data-copy-target="invite-url"' in response.text
    assert f'href="/groups/{group.id}/applications"' in response.text
    assert "Alınmayan Siparişler" in response.text
    assert f'href="/groups/{group.id}/settings"' in response.text


@pytest.mark.parametrize(
    ("role", "expected_label"),
    [
        (ROLE_PRODUCER, "Üretici"),
        (ROLE_CONSUMER, "Tüketici"),
    ],
)
async def test_group_detail_hides_manager_links_from_non_manager_members(
    async_client,
    db_session,
    role: str,
    expected_label: str,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    member = await create_user(db_session, email=f"{role}@example.com", password=password)
    group = await create_group(
        db_session,
        creator=creator,
        name="Bahçelievler Grubu",
        pickup_point="7. Cadde",
        pickup_window_days=4,
        weekdays=(1, 4),
    )
    await create_membership(
        db_session,
        user=member,
        group=group,
        role=role,
        status=STATUS_ACTIVE,
    )

    await _login(async_client, email=member.email, password=password)
    response = await async_client.get(f"/groups/{group.id}")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "Bahçelievler Grubu" in response.text
    assert "Pazartesi, Perşembe" in response.text
    assert expected_label in response.text
    assert f'href="/groups/{group.id}/applications"' not in response.text
    assert f'href="/groups/{group.id}/settings"' not in response.text
    assert build_invite_path(group.invite_code) not in response.text
    assert group.invite_code not in response.text
    assert "Davet bağlantısı" not in response.text
    assert 'data-copy-target="invite-url"' not in response.text


@pytest.mark.parametrize("role", [ROLE_PRODUCER, ROLE_CONSUMER])
async def test_group_detail_context_has_no_invite_code_for_non_managers(
    async_client,
    db_session,
    monkeypatch,
    role: str,
):
    """FR-4.2.17: invite_code must not reach the template context of non-managers."""
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    member = await create_user(db_session, email=f"{role}@example.com", password=password)
    group = await create_group(db_session, creator=creator)
    await create_membership(
        db_session,
        user=member,
        group=group,
        role=role,
        status=STATUS_ACTIVE,
    )
    invite_code = group.invite_code

    await _login(async_client, email=member.email, password=password)
    captured = _capture_render_context(monkeypatch)
    response = await async_client.get(f"/groups/{group.id}")

    assert response.status_code == 200
    ctx = captured[-1]
    assert "group" not in ctx
    assert "membership" not in ctx
    assert ctx["invite_url"] is None
    for key, value in ctx.items():
        assert not isinstance(value, Group), key
        assert invite_code not in str(value), key
        assert invite_code not in repr(value), key
    assert invite_code not in response.text


@pytest.mark.parametrize(
    ("role", "membership_status"),
    [
        (ROLE_PRODUCER, STATUS_PENDING),
        (ROLE_PRODUCER, STATUS_REJECTED),
        (ROLE_CONSUMER, STATUS_PENDING),
        (ROLE_MANAGER, STATUS_PENDING),
    ],
)
async def test_group_detail_forbids_inactive_members(
    async_client,
    db_session,
    role: str,
    membership_status: str,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    actor = await create_user(
        db_session,
        email=f"{role}-{membership_status}@example.com",
        password=password,
    )
    group = await create_group(db_session, creator=creator)
    await create_membership(
        db_session,
        user=actor,
        group=group,
        role=role,
        status=membership_status,
    )

    await _login(async_client, email=actor.email, password=password)
    response = await async_client.get(f"/groups/{group.id}", follow_redirects=False)

    assert response.status_code == 403


async def test_group_detail_forbids_other_manager_and_404s_missing_group(
    async_client,
    db_session,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    other_manager = await create_user(
        db_session,
        email="baska-yonetici@example.com",
        password=password,
    )
    group_a = await create_group(db_session, creator=creator, name="Grup A")
    group_b = await create_group(db_session, creator=other_manager, name="Grup B")
    await create_membership(
        db_session,
        user=other_manager,
        group=group_b,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )

    await _login(async_client, email=other_manager.email, password=password)

    assert (await async_client.get(f"/groups/{group_a.id}")).status_code == 403
    missing = await async_client.get("/groups/999999")
    assert missing.status_code == 404
    assert NOT_FOUND_MESSAGE in missing.text


async def test_group_settings_get_anonymous_redirects_to_login_with_next(async_client, db_session):
    creator = await create_user(db_session, email="kurucu@example.com")
    group = await create_group(db_session, creator=creator)

    response = await async_client.get(f"/groups/{group.id}/settings", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == f"/login?next=/groups/{group.id}/settings"


async def test_group_settings_get_prefills_values_for_manager(async_client, db_session):
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    group = await create_group(
        db_session,
        creator=manager,
        name="Eryaman Grubu",
        pickup_point="Eryaman 1. Etap",
        pickup_window_days=3,
        weekdays=(1, 3, 6),
    )
    await create_membership(
        db_session,
        user=manager,
        group=group,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )

    await _login(async_client, email=manager.email, password=password)
    response = await async_client.get(f"/groups/{group.id}/settings")
    html = response.text

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert f'action="/groups/{group.id}/settings"' in html
    assert f'<a href="/groups/{group.id}">Gruba dön</a>' in html
    assert "‹ Grup" not in html
    assert 'name="name"' not in html
    assert 'name="pickup_point"' not in html
    assert 'value="Eryaman Grubu"' not in html
    assert 'value="Eryaman 1. Etap"' not in html
    assert re.search(r'id="pickup_window_days"[^>]*value="3"', html, re.DOTALL)
    for day in (1, 3, 6):
        assert re.search(
            rf'id="pickup_days_{day}"[^>]*checked',
            html,
            re.DOTALL,
        )
    for day in (2, 4, 5, 7):
        assert not re.search(
            rf'id="pickup_days_{day}"[^>]*checked',
            html,
            re.DOTALL,
        )


@pytest.mark.parametrize(
    ("role", "membership_status"),
    [
        (ROLE_PRODUCER, STATUS_ACTIVE),
        (ROLE_CONSUMER, STATUS_ACTIVE),
        (ROLE_MANAGER, STATUS_PENDING),
        (ROLE_MANAGER, STATUS_REJECTED),
    ],
)
async def test_group_settings_get_and_post_forbid_non_managers(
    async_client,
    db_session,
    role: str,
    membership_status: str,
):
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    actor = await create_user(
        db_session,
        email=f"{role}-{membership_status}@example.com",
        password=password,
    )
    group = await create_group(
        db_session,
        creator=creator,
        name="Eski Ad",
        pickup_point="Eski Nokta",
        pickup_window_days=7,
        weekdays=(1, 4),
    )
    await create_membership(
        db_session,
        user=actor,
        group=group,
        role=role,
        status=membership_status,
    )

    await _login(async_client, email=actor.email, password=password)

    get_resp = await async_client.get(f"/groups/{group.id}/settings", follow_redirects=False)
    post_resp = await async_client.post(
        f"/groups/{group.id}/settings",
        data={
            "pickup_days": ["2", "5"],
            "pickup_window_days": "4",
            "csrf_token": "herhangi-bir-token",
        },
        follow_redirects=False,
    )

    assert get_resp.status_code == 403
    assert post_resp.status_code == 403

    reloaded = await _load_group(db_session, group.id)
    assert reloaded.pickup_window_days == 7
    assert [day.weekday for day in reloaded.pickup_days] == [1, 4]


@pytest.mark.parametrize("actor_kind", ["outsider", "other_group_manager"])
async def test_group_settings_get_and_post_forbid_outsider_and_other_group_manager(
    async_client,
    db_session,
    actor_kind: str,
):
    """FR-4.2.22: non-members and managers of another group get 403 on GET and POST."""
    password = "GucluParola123!"
    creator = await create_user(db_session, email="kurucu@example.com")
    actor = await create_user(db_session, email=f"{actor_kind}@example.com", password=password)
    group = await create_group(
        db_session,
        creator=creator,
        name="Hedef Grup",
        pickup_window_days=6,
        weekdays=(1, 4),
    )
    if actor_kind == "other_group_manager":
        other_group = await create_group(db_session, creator=actor, name="Başka Grup")
        await create_membership(
            db_session,
            user=actor,
            group=other_group,
            role=ROLE_MANAGER,
            status=STATUS_ACTIVE,
        )

    await _login(async_client, email=actor.email, password=password)

    get_resp = await async_client.get(f"/groups/{group.id}/settings", follow_redirects=False)
    post_resp = await async_client.post(
        f"/groups/{group.id}/settings",
        data={
            "pickup_days": ["2", "5"],
            "pickup_window_days": "3",
            "csrf_token": "herhangi-bir-token",
        },
        follow_redirects=False,
    )

    assert get_resp.status_code == 403
    assert post_resp.status_code == 403

    reloaded = await _load_group(db_session, group.id)
    assert reloaded.pickup_window_days == 6
    assert [day.weekday for day in reloaded.pickup_days] == [1, 4]


async def test_group_settings_post_anonymous_redirects_to_login_without_updating(
    async_client,
    db_session,
):
    creator = await create_user(db_session, email="kurucu@example.com")
    group = await create_group(
        db_session,
        creator=creator,
        name="Eski Ad",
        pickup_point="Eski Nokta",
        pickup_window_days=6,
        weekdays=(1, 4),
    )

    response = await async_client.post(
        f"/groups/{group.id}/settings",
        data={
            "pickup_days": ["2", "5"],
            "pickup_window_days": "3",
            "csrf_token": "token",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/login"

    reloaded = await _load_group(db_session, group.id)
    assert reloaded.pickup_window_days == 6
    assert [day.weekday for day in reloaded.pickup_days] == [1, 4]


async def test_group_settings_post_rejects_missing_or_invalid_csrf_and_preserves_values(
    async_client,
    db_session,
    monkeypatch,
):
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    group = await create_group(
        db_session,
        creator=manager,
        name="İlk Ad",
        pickup_point="İlk Nokta",
        pickup_window_days=7,
        weekdays=(1, 4),
    )
    await create_membership(
        db_session,
        user=manager,
        group=group,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )

    await _login(async_client, email=manager.email, password=password)
    captured = _capture_render_context(monkeypatch)

    response = await async_client.post(
        f"/groups/{group.id}/settings",
        data={
            "pickup_days": ["2", "6"],
            "pickup_window_days": "4",
            "csrf_token": "hatali-csrf",
        },
        follow_redirects=False,
    )

    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert captured[-1]["pickup_days_value"] == [2, 6]
    assert captured[-1]["pickup_window_days_value"] == "4"
    assert "name_value" not in captured[-1]
    assert "pickup_point_value" not in captured[-1]
    assert "Güvenlik doğrulaması" in response.text

    reloaded = await _load_group(db_session, group.id)
    assert reloaded.pickup_window_days == 7
    assert [day.weekday for day in reloaded.pickup_days] == [1, 4]


@pytest.mark.parametrize(
    ("overrides", "expected_field"),
    [
        ({"pickup_days": []}, "pickup_days"),
        ({"pickup_days": ["1"]}, "pickup_days"),
        ({"pickup_days": ["1", "2", "3", "4"]}, "pickup_days"),
        ({"pickup_days": ["2", "2"]}, "pickup_days"),
        ({"pickup_days": ["0", "3"]}, "pickup_days"),
        ({"pickup_days": ["8", "3"]}, "pickup_days"),
        ({"pickup_days": ["pazartesi", "3"]}, "pickup_days"),
        ({"pickup_window_days": "0"}, "pickup_window_days"),
        ({"pickup_window_days": "8"}, "pickup_window_days"),
        ({"pickup_window_days": "3,5"}, "pickup_window_days"),
        ({"pickup_window_days": "uc"}, "pickup_window_days"),
    ],
)
async def test_group_settings_post_validation_errors_return_422_and_preserve_values(
    async_client,
    db_session,
    monkeypatch,
    overrides: dict,
    expected_field: str,
):
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    group = await create_group(
        db_session,
        creator=manager,
        name="Başlangıç Grubu",
        pickup_point="Başlangıç Noktası",
        pickup_window_days=5,
        weekdays=(1, 4),
    )
    await create_membership(
        db_session,
        user=manager,
        group=group,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )

    await _login(async_client, email=manager.email, password=password)
    csrf = await _get_settings_csrf(async_client, group_id=group.id)
    captured = _capture_render_context(monkeypatch)

    payload = {
        "pickup_days": ["2", "5"],
        "pickup_window_days": "4",
        "csrf_token": csrf,
        **overrides,
    }
    response = await async_client.post(
        f"/groups/{group.id}/settings",
        data=payload,
        follow_redirects=False,
    )

    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    ctx = captured[-1]
    assert expected_field in ctx["field_errors"]
    assert ctx["field_errors"][expected_field] in response.text
    assert ctx["pickup_window_days_value"] == payload["pickup_window_days"].strip()

    reloaded = await _load_group(db_session, group.id)
    assert reloaded.name == "Başlangıç Grubu"
    assert reloaded.pickup_point == "Başlangıç Noktası"
    assert reloaded.pickup_window_days == 5
    assert [day.weekday for day in reloaded.pickup_days] == [1, 4]


async def _post_settings_as_manager(
    async_client,
    db_session,
    monkeypatch,
    *,
    pickup_days: list[str],
    pickup_window_days: str,
):
    """Log in as the group's manager, post settings, and return (response, render context)."""
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    group = await create_group(
        db_session,
        creator=manager,
        pickup_window_days=5,
        weekdays=(1, 4),
    )
    await create_membership(
        db_session,
        user=manager,
        group=group,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )

    await _login(async_client, email=manager.email, password=password)
    csrf = await _get_settings_csrf(async_client, group_id=group.id)
    captured = _capture_render_context(monkeypatch)

    response = await async_client.post(
        f"/groups/{group.id}/settings",
        data={
            "pickup_days": pickup_days,
            "pickup_window_days": pickup_window_days,
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )
    return response, captured[-1]


def _is_day_checked(html: str, day: int) -> bool:
    return re.search(rf'id="pickup_days_{day}"[^>]*checked', html, re.DOTALL) is not None


async def test_group_settings_post_invalid_window_shows_field_error_and_keeps_days(
    async_client,
    db_session,
    monkeypatch,
):
    """FR-4.10.8/9/10: 422, message under the window field, selected days kept."""
    response, ctx = await _post_settings_as_manager(
        async_client,
        db_session,
        monkeypatch,
        pickup_days=["2", "5"],
        pickup_window_days="8",
    )
    html = response.text

    assert response.status_code == 422
    message = ctx["field_errors"]["pickup_window_days"]
    assert f'<p id="pickup_window_days-error" class="auth-form__error">{message}</p>' in html
    assert re.search(r'id="pickup_window_days"[^>]*aria-invalid="true"', html, re.DOTALL)
    assert re.search(r'id="pickup_window_days"[^>]*value="8"', html, re.DOTALL)
    for day in (2, 5):
        assert _is_day_checked(html, day)
    for day in (1, 3, 4, 6, 7):
        assert not _is_day_checked(html, day)


async def test_group_settings_post_single_day_shows_field_error_and_keeps_window(
    async_client,
    db_session,
    monkeypatch,
):
    """FR-4.2.10 + FR-4.10.9/10: one pickup day → 422, message under days, window kept."""
    response, ctx = await _post_settings_as_manager(
        async_client,
        db_session,
        monkeypatch,
        pickup_days=["1"],
        pickup_window_days="4",
    )
    html = response.text

    assert response.status_code == 422
    message = ctx["field_errors"]["pickup_days"]
    assert f'<p id="pickup_days-error" class="auth-form__error">{message}</p>' in html
    assert re.search(r'id="pickup_window_days"[^>]*value="4"', html, re.DOTALL)
    assert _is_day_checked(html, 1)


async def test_group_settings_post_single_field_error_is_shown_once(
    async_client,
    db_session,
    monkeypatch,
):
    """A single field error appears only under its field, not repeated at the top."""
    response, ctx = await _post_settings_as_manager(
        async_client,
        db_session,
        monkeypatch,
        pickup_days=["2", "5"],
        pickup_window_days="8",
    )

    assert response.status_code == 422
    message = ctx["field_errors"]["pickup_window_days"]
    assert ctx["error"] == message
    assert response.text.count(message) == 1
    assert "flash--error" not in response.text


async def test_group_settings_post_multiple_errors_show_summary_and_field_errors(
    async_client,
    db_session,
    monkeypatch,
):
    """Two invalid fields: summary at the top, each field message under its own field."""
    response, ctx = await _post_settings_as_manager(
        async_client,
        db_session,
        monkeypatch,
        pickup_days=["1"],
        pickup_window_days="0",
    )
    html = response.text

    assert response.status_code == 422
    assert set(ctx["field_errors"]) == {"pickup_days", "pickup_window_days"}
    assert re.search(
        rf'class="flash flash--error"[^>]*>\s*{re.escape(VALIDATION_ERROR_MESSAGE)}\s*</p>',
        html,
    )
    days_message = ctx["field_errors"]["pickup_days"]
    window_message = ctx["field_errors"]["pickup_window_days"]
    assert f'<p id="pickup_days-error" class="auth-form__error">{days_message}</p>' in html
    assert f'<p id="pickup_window_days-error" class="auth-form__error">{window_message}</p>' in html


@pytest.mark.parametrize(
    ("initial_days", "new_days", "expected_sorted_days", "expected_labels"),
    [
        ((1, 4), ["5", "1", "7"], [1, 5, 7], "Pazartesi, Cuma, Pazar"),
        ((1, 4), ["6", "2"], [2, 6], "Salı, Cumartesi"),
    ],
)
async def test_group_settings_post_updates_atomically_and_preserves_invite_code(
    async_client,
    db_session,
    initial_days: tuple[int, ...],
    new_days: list[str],
    expected_sorted_days: list[int],
    expected_labels: str,
):
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    group = await create_group(
        db_session,
        creator=manager,
        name="Eski Grup",
        pickup_point="Eski Nokta",
        pickup_window_days=7,
        weekdays=initial_days,
    )
    original_invite_code = group.invite_code
    await create_membership(
        db_session,
        user=manager,
        group=group,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )

    await _login(async_client, email=manager.email, password=password)
    csrf = await _get_settings_csrf(async_client, group_id=group.id)

    response = await async_client.post(
        f"/groups/{group.id}/settings",
        data={
            "pickup_days": new_days,
            "pickup_window_days": "3",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/groups/{group.id}"

    reloaded = await _load_group(db_session, group.id)
    assert reloaded.name == "Eski Grup"
    assert reloaded.pickup_point == "Eski Nokta"
    assert reloaded.pickup_window_days == 3
    assert reloaded.invite_code == original_invite_code
    assert [day.weekday for day in reloaded.pickup_days] == expected_sorted_days

    detail_resp = await async_client.get(f"/groups/{group.id}")
    assert detail_resp.status_code == 200
    assert "Eski Grup" in detail_resp.text
    assert "Eski Nokta" in detail_resp.text
    assert expected_labels in detail_resp.text
    assert "3 gün" in detail_resp.text


async def test_group_settings_post_ignores_injected_name_and_pickup_point(
    async_client,
    db_session,
):
    """FR-4.2.21: settings change only pickup days/window, even with posted name/pickup_point."""
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    group = await create_group(
        db_session,
        creator=manager,
        name="Sabit Ad",
        pickup_point="Sabit Nokta",
        pickup_window_days=7,
        weekdays=(1, 4),
    )
    await create_membership(
        db_session,
        user=manager,
        group=group,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )

    await _login(async_client, email=manager.email, password=password)
    csrf = await _get_settings_csrf(async_client, group_id=group.id)

    response = await async_client.post(
        f"/groups/{group.id}/settings",
        data={
            "name": "Enjekte Ad",
            "pickup_point": "Enjekte Nokta",
            "pickup_days": ["2", "5"],
            "pickup_window_days": "4",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303

    reloaded = await _load_group(db_session, group.id)
    assert reloaded.name == "Sabit Ad"
    assert reloaded.pickup_point == "Sabit Nokta"
    assert reloaded.pickup_window_days == 4
    assert [day.weekday for day in reloaded.pickup_days] == [2, 5]


async def test_group_settings_post_empty_window_saves_default_7(async_client, db_session):
    """FR-4.2.23 + FR-4.2.9: empty pickup window in settings is saved as 7 days."""
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    group = await create_group(
        db_session,
        creator=manager,
        pickup_window_days=3,
        weekdays=(1, 4),
    )
    await create_membership(
        db_session,
        user=manager,
        group=group,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )

    await _login(async_client, email=manager.email, password=password)
    csrf = await _get_settings_csrf(async_client, group_id=group.id)

    response = await async_client.post(
        f"/groups/{group.id}/settings",
        data={
            "pickup_days": ["1", "4"],
            "pickup_window_days": "",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303

    reloaded = await _load_group(db_session, group.id)
    assert reloaded.pickup_window_days == DEFAULT_PICKUP_WINDOW_DAYS == 7


async def test_group_settings_post_rolls_back_on_database_error(
    async_client,
    db_session,
    monkeypatch,
):
    password = "GucluParola123!"
    manager = await create_user(db_session, email="yonetici@example.com", password=password)
    group = await create_group(
        db_session,
        creator=manager,
        name="Kararlı Grup",
        pickup_point="Kararlı Nokta",
        pickup_window_days=6,
        weekdays=(1, 4),
    )
    await create_membership(
        db_session,
        user=manager,
        group=group,
        role=ROLE_MANAGER,
        status=STATUS_ACTIVE,
    )

    await _login(async_client, email=manager.email, password=password)
    csrf = await _get_settings_csrf(async_client, group_id=group.id)

    async def _fail_commit(self):
        raise OperationalError("COMMIT", {}, Exception("simulated db error"))

    monkeypatch.setattr(AsyncSession, "commit", _fail_commit)

    response = await async_client.post(
        f"/groups/{group.id}/settings",
        data={
            "pickup_days": ["2", "5"],
            "pickup_window_days": "2",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )

    assert response.status_code == 500
    assert response.headers["cache-control"] == "no-store"
    assert UNEXPECTED_ERROR_MESSAGE in response.text
    assert re.search(r'id="pickup_window_days"[^>]*value="2"', response.text, re.DOTALL)

    monkeypatch.undo()
    reloaded = await _load_group(db_session, group.id)
    assert reloaded.name == "Kararlı Grup"
    assert reloaded.pickup_point == "Kararlı Nokta"
    assert reloaded.pickup_window_days == 6
    assert [day.weekday for day in reloaded.pickup_days] == [1, 4]


async def test_create_group_redirects_to_working_group_detail_page(async_client, db_session):
    password = "GucluParola123!"
    user = await create_user(db_session, email="yeni-yonetici@example.com", password=password)
    await _login(async_client, email=user.email, password=password)

    new_page = await async_client.get("/groups/new")
    assert new_page.status_code == 200
    csrf = _extract_form_csrf(new_page.text, "/groups/new")

    create_resp = await async_client.post(
        "/groups/new",
        data={
            "name": "Dikmen Grubu",
            "pickup_point": "Dikmen Vadisi Girişi",
            "pickup_days": ["3", "6"],
            "pickup_window_days": "4",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )

    assert create_resp.status_code == 303
    location = create_resp.headers["location"]
    assert re.fullmatch(r"/groups/\d+", location)

    detail_resp = await async_client.get(location)
    assert detail_resp.status_code == 200
    assert "Dikmen Grubu" in detail_resp.text
    assert "Dikmen Vadisi Girişi" in detail_resp.text
    assert "Çarşamba, Cumartesi" in detail_resp.text
    assert "4 gün" in detail_resp.text
    assert "Grup Yöneticisi" in detail_resp.text
    assert f'href="{location}/settings"' in detail_resp.text
