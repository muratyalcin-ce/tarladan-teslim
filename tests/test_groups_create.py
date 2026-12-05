import re

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

import app.routers.groups as groups_router_module
import app.services.groups as groups_service_module
from app.errors import CSRF_ERROR_MESSAGE, UNEXPECTED_ERROR_MESSAGE
from app.models.group_pickup_days import GroupPickupDay
from app.models.groups import Group
from app.models.memberships import Membership
from app.permissions import ROLE_CONSUMER, ROLE_MANAGER, STATUS_ACTIVE
from app.services.groups import (
    MAX_GROUP_NAME_LENGTH,
    MAX_INVITE_CODE_ATTEMPTS,
    MAX_PICKUP_POINT_LENGTH,
    build_invite_path,
    generate_invite_code,
)
from tests.factories import create_group, create_membership, create_user


def _extract_form_csrf(html: str, action: str) -> str:
    form_match = re.search(
        rf'<form[^>]*\saction="{re.escape(action)}"[^>]*>(.*?)</form>', html, re.DOTALL
    )
    assert form_match is not None, f"Form with action={action!r} not found"
    token_match = re.search(
        r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"',
        form_match.group(1),
    )
    assert token_match is not None, f"CSRF token not found in form action={action!r}"
    return token_match.group(1)


async def _login_and_get_group_csrf(async_client, *, email: str, password: str) -> str:
    login_page = await async_client.get("/login")
    assert login_page.status_code == 200
    login_resp = await async_client.post(
        "/login",
        data={
            "email": email,
            "password": password,
            "csrf_token": _extract_form_csrf(login_page.text, "/login"),
        },
        follow_redirects=False,
    )
    assert login_resp.status_code == 303

    form_page = await async_client.get("/groups/new")
    assert form_page.status_code == 200
    return _extract_form_csrf(form_page.text, "/groups/new")


async def _table_counts(db_session: AsyncSession) -> tuple[int, int, int]:
    groups_count = await db_session.scalar(select(func.count()).select_from(Group))
    days_count = await db_session.scalar(select(func.count()).select_from(GroupPickupDay))
    memberships_count = await db_session.scalar(select(func.count()).select_from(Membership))
    return int(groups_count or 0), int(days_count or 0), int(memberships_count or 0)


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


async def test_post_groups_new_anonymous_redirects_to_login_without_creating_records(
    async_client,
    db_session,
):
    response = await async_client.post(
        "/groups/new",
        data={
            "name": "Çankaya Grubu",
            "pickup_point": "Kızılay Meydanı",
            "pickup_days": ["1", "4"],
            "pickup_window_days": "7",
            "csrf_token": "herhangi-bir-token",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    assert await _table_counts(db_session) == (0, 0, 0)


async def test_post_groups_new_rejects_missing_or_invalid_csrf(
    async_client,
    db_session,
    monkeypatch,
):
    await create_user(db_session, email="uye@example.com", password="DogruParola123!")
    await _login_and_get_group_csrf(
        async_client,
        email="uye@example.com",
        password="DogruParola123!",
    )
    captured = _capture_render_context(monkeypatch)

    missing_csrf = await async_client.post(
        "/groups/new",
        data={
            "name": "  Bahçelievler Grubu  ",
            "pickup_point": "  7. Cadde Girişi  ",
            "pickup_days": ["2", "5"],
            "pickup_window_days": "5",
        },
        follow_redirects=False,
    )
    assert missing_csrf.status_code == 403
    assert missing_csrf.headers["cache-control"] == "no-store"
    assert captured[-1]["error"] == CSRF_ERROR_MESSAGE
    assert captured[-1]["name_value"] == "Bahçelievler Grubu"
    assert captured[-1]["pickup_point_value"] == "7. Cadde Girişi"
    assert captured[-1]["pickup_days_value"] == [2, 5]
    assert captured[-1]["pickup_window_days_value"] == "5"
    assert "messages" not in captured[-1]

    invalid_csrf = await async_client.post(
        "/groups/new",
        data={
            "name": "Bahçelievler Grubu",
            "pickup_point": "7. Cadde Girişi",
            "pickup_days": ["2", "5"],
            "pickup_window_days": "5",
            "csrf_token": "gecersiz-token",
        },
        follow_redirects=False,
    )
    assert invalid_csrf.status_code == 403
    assert invalid_csrf.headers["cache-control"] == "no-store"
    assert await _table_counts(db_session) == (0, 0, 0)


async def test_create_group_success_persists_group_days_and_manager_membership(
    async_client,
    db_session,
):
    other_creator = await create_user(db_session, email="diger@example.com")
    existing_group = await create_group(db_session, creator=other_creator, name="Mevcut Grup")
    user = await create_user(db_session, email="kurucu@example.com", password="DogruParola123!")
    await create_membership(
        db_session,
        user=user,
        group=existing_group,
        role=ROLE_CONSUMER,
        status=STATUS_ACTIVE,
    )

    csrf = await _login_and_get_group_csrf(
        async_client,
        email="kurucu@example.com",
        password="DogruParola123!",
    )

    response = await async_client.post(
        "/groups/new",
        data={
            "csrf_token": csrf,
            "name": "  Ayrancı Yerel Gıda  ",
            "pickup_point": "  Ayrancı Pazarı Kuzey Kapısı  ",
            "pickup_days": ["5", "2"],
            "pickup_window_days": "5",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303

    created_group = (
        await db_session.execute(
            select(Group)
            .options(selectinload(Group.pickup_days))
            .where(Group.created_by_user_id == user.id)
        )
    ).scalar_one()

    assert response.headers["location"] == f"/groups/{created_group.id}"
    assert created_group.name == "Ayrancı Yerel Gıda"
    assert created_group.pickup_point == "Ayrancı Pazarı Kuzey Kapısı"
    assert created_group.pickup_window_days == 5
    assert 1 <= len(created_group.invite_code) <= 64
    assert re.fullmatch(r"[A-Za-z0-9_-]+", created_group.invite_code) is not None
    assert build_invite_path(created_group.invite_code) == f"/join/{created_group.invite_code}"
    assert [day.weekday for day in created_group.pickup_days] == [2, 5]

    membership = (
        await db_session.execute(
            select(Membership).where(
                Membership.user_id == user.id,
                Membership.group_id == created_group.id,
            )
        )
    ).scalar_one()
    assert membership.role == ROLE_MANAGER
    assert membership.status == STATUS_ACTIVE


@pytest.mark.parametrize(
    ("name", "pickup_point", "pickup_days", "pickup_window_days", "expected_window"),
    [
        ("AB", "XY", ["1", "4"], "", 7),
        ("A" * MAX_GROUP_NAME_LENGTH, "P" * MAX_PICKUP_POINT_LENGTH, ["1", "3", "7"], "1", 1),
        ("Üç Günlük Grup", "Dikmen Vadisi Girişi", ["2", "4", "6"], "7", 7),
    ],
)
async def test_create_group_accepts_boundary_values_and_defaults_window_to_7(
    async_client,
    db_session,
    name: str,
    pickup_point: str,
    pickup_days: list[str],
    pickup_window_days: str,
    expected_window: int,
):
    user = await create_user(db_session, email="sinir@example.com", password="DogruParola123!")
    csrf = await _login_and_get_group_csrf(
        async_client,
        email="sinir@example.com",
        password="DogruParola123!",
    )

    response = await async_client.post(
        "/groups/new",
        data={
            "csrf_token": csrf,
            "name": name,
            "pickup_point": pickup_point,
            "pickup_window_days": pickup_window_days,
            "pickup_days": pickup_days,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    group = (
        await db_session.execute(
            select(Group)
            .options(selectinload(Group.pickup_days))
            .where(Group.created_by_user_id == user.id)
        )
    ).scalar_one()
    assert response.headers["location"] == f"/groups/{group.id}"
    assert group.name == name
    assert group.pickup_point == pickup_point
    assert group.pickup_window_days == expected_window
    assert [day.weekday for day in group.pickup_days] == sorted(int(d) for d in pickup_days)


@pytest.mark.parametrize(
    ("overrides", "error_field", "expected_fragment"),
    [
        ({"name": ""}, "name", "zorunludur"),
        ({"name": "   "}, "name", "zorunludur"),
        ({"name": "A"}, "name", "en az 2 karakter"),
        ({"name": "A" * (MAX_GROUP_NAME_LENGTH + 1)}, "name", "en fazla 120 karakter"),
        ({"pickup_point": ""}, "pickup_point", "zorunludur"),
        ({"pickup_point": "   "}, "pickup_point", "zorunludur"),
        ({"pickup_point": "X"}, "pickup_point", "en az 2 karakter"),
        (
            {"pickup_point": "X" * (MAX_PICKUP_POINT_LENGTH + 1)},
            "pickup_point",
            "en fazla 255 karakter",
        ),
        ({"pickup_window_days": "0"}, "pickup_window_days", "1 ile 7 arasında"),
        ({"pickup_window_days": "-1"}, "pickup_window_days", "1 ile 7 arasında"),
        ({"pickup_window_days": "8"}, "pickup_window_days", "1 ile 7 arasında"),
        ({"pickup_window_days": "3.5"}, "pickup_window_days", "1 ile 7 arasında"),
        ({"pickup_window_days": "3,5"}, "pickup_window_days", "1 ile 7 arasında"),
        ({"pickup_window_days": "abc"}, "pickup_window_days", "1 ile 7 arasında"),
        ({"pickup_days": []}, "pickup_days", "zorunludur"),
        ({"pickup_days": ["1"]}, "pickup_days", "2 ya da 3"),
        ({"pickup_days": ["1", "2", "3", "4"]}, "pickup_days", "2 ya da 3"),
        ({"pickup_days": ["1", "1"]}, "pickup_days", "birden fazla kez"),
        ({"pickup_days": ["1", "1", "4"]}, "pickup_days", "birden fazla kez"),
        ({"pickup_days": ["0", "2"]}, "pickup_days", "Geçersiz teslim günü"),
        ({"pickup_days": ["2", "8"]}, "pickup_days", "Geçersiz teslim günü"),
        ({"pickup_days": ["1", "pzt"]}, "pickup_days", "Geçersiz teslim günü"),
    ],
)
async def test_create_group_validation_errors_return_422_without_messages(
    async_client,
    db_session,
    monkeypatch,
    overrides: dict,
    error_field: str,
    expected_fragment: str,
):
    await create_user(db_session, email="dogrulama@example.com", password="DogruParola123!")
    csrf = await _login_and_get_group_csrf(
        async_client,
        email="dogrulama@example.com",
        password="DogruParola123!",
    )
    captured = _capture_render_context(monkeypatch)

    payload: dict[str, object] = {
        "csrf_token": csrf,
        "name": "Geçerli Grup",
        "pickup_point": "Geçerli Teslim Noktası",
        "pickup_days": ["1", "4"],
        "pickup_window_days": "7",
        **overrides,
    }
    if not payload["pickup_days"]:
        payload.pop("pickup_days")

    response = await async_client.post("/groups/new", data=payload, follow_redirects=False)

    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert await _table_counts(db_session) == (0, 0, 0)

    context = captured[-1]
    assert "messages" not in context
    assert error_field in context["field_errors"]
    assert expected_fragment in context["field_errors"][error_field]
    assert context["error"] == context["field_errors"][error_field]


async def test_create_group_multiple_errors_preserves_values_and_uses_summary_error(
    async_client,
    db_session,
    monkeypatch,
):
    await create_user(db_session, email="coklu@example.com", password="DogruParola123!")
    csrf = await _login_and_get_group_csrf(
        async_client,
        email="coklu@example.com",
        password="DogruParola123!",
    )
    captured = _capture_render_context(monkeypatch)

    response = await async_client.post(
        "/groups/new",
        data={
            "csrf_token": csrf,
            "name": "  A  ",
            "pickup_point": "  Kızılay Meydanı  ",
            "pickup_days": ["3"],
            "pickup_window_days": "9",
        },
        follow_redirects=False,
    )

    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert await _table_counts(db_session) == (0, 0, 0)

    context = captured[-1]
    assert "messages" not in context
    assert set(context["field_errors"]) == {"name", "pickup_days", "pickup_window_days"}
    assert context["error"] == "Lütfen formdaki hatalı alanları kontrol edip tekrar deneyin."
    assert context["name_value"] == "A"
    assert context["pickup_point_value"] == "Kızılay Meydanı"
    assert context["pickup_days_value"] == [3]
    assert context["pickup_window_days_value"] == "9"
    assert context["weekdays"] == groups_router_module.WEEKDAYS


async def test_create_group_422_renders_field_error_and_preserves_values(
    async_client,
    db_session,
):
    await create_user(db_session, email="sablon@example.com", password="DogruParola123!")
    csrf = await _login_and_get_group_csrf(
        async_client,
        email="sablon@example.com",
        password="DogruParola123!",
    )

    response = await async_client.post(
        "/groups/new",
        data={
            "csrf_token": csrf,
            "name": "A",
            "pickup_point": "Kızılay Meydanı",
            "pickup_days": ["2", "5"],
            "pickup_window_days": "5",
        },
        follow_redirects=False,
    )

    assert response.status_code == 422
    html = response.text
    assert (
        '<p id="name-error" class="auth-form__error">Grup adı en az 2 karakter olmalıdır.</p>'
        in html
    )
    # Tek alan hatasında aynı ileti üstte tekrar gösterilmez.
    assert "flash--error" not in html
    assert 'value="Kızılay Meydanı"' in html
    window_input = re.search(r'<input[^>]*id="pickup_window_days"[^>]*>', html, re.DOTALL)
    assert window_input is not None
    assert 'value="5"' in window_input.group(0)
    for value in range(1, 8):
        checkbox = re.search(rf'<input id="pickup_days_{value}"[^>]*>', html)
        assert checkbox is not None
        assert ("checked" in checkbox.group(0)) == (value in (2, 5))


async def test_create_group_rolls_back_all_records_when_membership_step_fails(
    async_client,
    db_session,
    monkeypatch,
):
    await create_user(db_session, email="atomik@example.com", password="DogruParola123!")
    csrf = await _login_and_get_group_csrf(
        async_client,
        email="atomik@example.com",
        password="DogruParola123!",
    )

    original_add = AsyncSession.add

    def _fail_on_membership_add(self, instance, _warn=True):
        if isinstance(instance, Membership):
            raise OperationalError(
                "INSERT INTO memberships ...",
                {},
                Exception("simulated membership failure"),
            )
        return original_add(self, instance, _warn=_warn)

    monkeypatch.setattr(AsyncSession, "add", _fail_on_membership_add)

    response = await async_client.post(
        "/groups/new",
        data={
            "csrf_token": csrf,
            "name": "Yarım Kalmayacak Grup",
            "pickup_point": "Tunalı Hilmi Caddesi",
            "pickup_days": ["1", "4"],
            "pickup_window_days": "6",
        },
        follow_redirects=False,
    )

    assert response.status_code == 500
    assert response.headers["cache-control"] == "no-store"
    assert UNEXPECTED_ERROR_MESSAGE in response.text
    assert "simulated membership failure" not in response.text
    assert "INSERT INTO" not in response.text
    assert await _table_counts(db_session) == (0, 0, 0)


async def test_create_group_rolls_back_all_records_when_commit_fails(
    async_client,
    db_session,
    monkeypatch,
):
    await create_user(db_session, email="commit-hata@example.com", password="DogruParola123!")
    csrf = await _login_and_get_group_csrf(
        async_client,
        email="commit-hata@example.com",
        password="DogruParola123!",
    )

    async def _fail_commit(self):
        raise OperationalError("COMMIT", {}, Exception("simulated commit failure"))

    monkeypatch.setattr(AsyncSession, "commit", _fail_commit)

    response = await async_client.post(
        "/groups/new",
        data={
            "csrf_token": csrf,
            "name": "Commit Hatası Grubu",
            "pickup_point": "Çayyolu Meydanı",
            "pickup_days": ["2", "5"],
            "pickup_window_days": "4",
        },
        follow_redirects=False,
    )

    assert response.status_code == 500
    assert response.headers["cache-control"] == "no-store"
    assert UNEXPECTED_ERROR_MESSAGE in response.text
    assert "simulated commit failure" not in response.text
    assert await _table_counts(db_session) == (0, 0, 0)


async def test_generate_invite_code_format_and_uniqueness():
    codes = [generate_invite_code() for _ in range(20)]

    assert len(set(codes)) == 20
    for code in codes:
        assert len(code) == 32
        assert re.fullmatch(r"[A-Za-z0-9_-]+", code) is not None


async def test_create_group_retries_on_invite_code_collision(
    async_client,
    db_session,
    monkeypatch,
):
    first_owner = await create_user(db_session, email="ilk@example.com")
    existing = await create_group(
        db_session,
        creator=first_owner,
        name="İlk Grup",
        invite_code="cakisan-davet-kodu",
    )

    second_owner = await create_user(
        db_session,
        email="ikinci@example.com",
        password="DogruParola123!",
    )
    csrf = await _login_and_get_group_csrf(
        async_client,
        email="ikinci@example.com",
        password="DogruParola123!",
    )

    codes = iter(["cakisan-davet-kodu", "yeni-benzersiz-kod-1234567890"])
    monkeypatch.setattr(groups_service_module.secrets, "token_urlsafe", lambda _n: next(codes))

    response = await async_client.post(
        "/groups/new",
        data={
            "csrf_token": csrf,
            "name": "Çakışma Sonrası Grup",
            "pickup_point": "Batıkent Meydanı",
            "pickup_days": ["3", "6"],
            "pickup_window_days": "7",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303

    created_group = (
        await db_session.execute(
            select(Group)
            .options(selectinload(Group.pickup_days))
            .where(Group.created_by_user_id == second_owner.id)
        )
    ).scalar_one()
    assert response.headers["location"] == f"/groups/{created_group.id}"
    assert created_group.invite_code == "yeni-benzersiz-kod-1234567890"
    assert created_group.invite_code != existing.invite_code
    assert [day.weekday for day in created_group.pickup_days] == [3, 6]

    membership = (
        await db_session.execute(
            select(Membership).where(
                Membership.user_id == second_owner.id,
                Membership.group_id == created_group.id,
            )
        )
    ).scalar_one()
    assert membership.role == ROLE_MANAGER
    assert membership.status == STATUS_ACTIVE


async def test_create_group_returns_500_when_invite_code_retries_are_exhausted(
    async_client,
    db_session,
    monkeypatch,
):
    first_owner = await create_user(db_session, email="ilk-tukenme@example.com")
    await create_group(
        db_session,
        creator=first_owner,
        name="İlk Grup",
        invite_code="hep-cakisan-davet-kodu",
    )

    await create_user(
        db_session,
        email="ikinci-tukenme@example.com",
        password="DogruParola123!",
    )
    csrf = await _login_and_get_group_csrf(
        async_client,
        email="ikinci-tukenme@example.com",
        password="DogruParola123!",
    )

    attempts = 0

    def _always_colliding_code(_n: int) -> str:
        nonlocal attempts
        attempts += 1
        return "hep-cakisan-davet-kodu"

    before_counts = await _table_counts(db_session)
    monkeypatch.setattr(groups_service_module.secrets, "token_urlsafe", _always_colliding_code)

    response = await async_client.post(
        "/groups/new",
        data={
            "csrf_token": csrf,
            "name": "Deneme Tükenen Grup",
            "pickup_point": "Eryaman Meydanı",
            "pickup_days": ["2", "5"],
            "pickup_window_days": "7",
        },
        follow_redirects=False,
    )

    assert response.status_code == 500
    assert response.headers["cache-control"] == "no-store"
    assert UNEXPECTED_ERROR_MESSAGE in response.text
    assert attempts == MAX_INVITE_CODE_ATTEMPTS
    assert await _table_counts(db_session) == before_counts
