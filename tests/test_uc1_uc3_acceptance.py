import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import quote

from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.main import app
from app.models.groups import Group
from app.models.memberships import Membership
from app.models.users import User
from app.permissions import (
    ROLE_CONSUMER,
    ROLE_MANAGER,
    ROLE_PRODUCER,
    STATUS_ACTIVE,
    STATUS_PENDING,
    STATUS_REJECTED,
)
from app.services.applications import ALREADY_REJECTED_MESSAGE


@asynccontextmanager
async def _new_client() -> AsyncIterator[AsyncClient]:
    """Create an isolated HTTP client with its own session cookie jar."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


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


async def _register(
    client: AsyncClient,
    *,
    email: str,
    display_name: str = "Kabul Kullanıcısı",
    password: str = "GucluParola123!",
    next_url: str | None = None,
) -> None:
    path = "/register"
    if next_url:
        path = f"{path}?next={quote(next_url, safe='/')}"
    page = await client.get(path)
    assert page.status_code == 200

    data = {
        "display_name": display_name,
        "email": email,
        "password": password,
        "password_confirm": password,
        "kvkk_accepted": "1",
        "csrf_token": _extract_form_csrf(page.text, "/register"),
    }
    if next_url:
        data["next"] = next_url
    response = await client.post("/register", data=data, follow_redirects=False)
    assert response.status_code == 303
    if next_url:
        assert response.headers["location"] == next_url


async def _login(
    client: AsyncClient,
    *,
    email: str,
    password: str = "GucluParola123!",
) -> None:
    page = await client.get("/login")
    assert page.status_code == 200
    response = await client.post(
        "/login",
        data={
            "email": email,
            "password": password,
            "csrf_token": _extract_form_csrf(page.text, "/login"),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


async def _create_group(
    client: AsyncClient,
    *,
    name: str,
    pickup_point: str,
    days: tuple[int, ...],
    window: str = "7",
) -> int:
    page = await client.get("/groups/new")
    assert page.status_code == 200
    response = await client.post(
        "/groups/new",
        data={
            "csrf_token": _extract_form_csrf(page.text, "/groups/new"),
            "name": name,
            "pickup_point": pickup_point,
            "pickup_days": [str(day) for day in days],
            "pickup_window_days": window,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    match = re.fullmatch(r"/groups/(\d+)", response.headers["location"])
    assert match is not None
    return int(match.group(1))


async def _join(
    client: AsyncClient,
    *,
    invite_code: str,
    role: str,
):
    page = await client.get(f"/join/{invite_code}")
    assert page.status_code == 200
    return await client.post(
        f"/join/{invite_code}",
        data={
            "csrf_token": _extract_form_csrf(page.text, f"/join/{invite_code}"),
            "role": role,
        },
        follow_redirects=False,
    )


async def _session_csrf(client: AsyncClient) -> str:
    page = await client.get("/groups/new")
    assert page.status_code == 200
    return _extract_form_csrf(page.text, "/groups/new")


async def _decide(
    client: AsyncClient,
    *,
    group_id: int,
    membership_id: int,
    action: str,
):
    page = await client.get(f"/groups/{group_id}/applications")
    assert page.status_code == 200
    action_url = f"/groups/{group_id}/applications/{membership_id}/{action}"
    return await client.post(
        action_url,
        data={"csrf_token": _extract_form_csrf(page.text, action_url)},
        follow_redirects=False,
    )


async def _get_group(db_session, group_id: int) -> Group:
    result = await db_session.execute(
        select(Group)
        .options(selectinload(Group.pickup_days))
        .where(Group.id == group_id)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one()


async def _get_membership(db_session, *, email: str, group_id: int) -> Membership | None:
    result = await db_session.execute(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .where(
            User.email == email.strip().lower(),
            Membership.group_id == group_id,
        )
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def test_uc1_manager_creates_group_and_updates_settings(db_session):
    async with _new_client() as manager:
        await _register(
            manager,
            email="kabul-yonetici@example.com",
            display_name="Kabul Yöneticisi",
        )

        group_id = await _create_group(
            manager,
            name="Kabul Grubu",
            pickup_point="Kızılay Meydanı",
            days=(2, 5),
            window="5",
        )
        group = await _get_group(db_session, group_id)

        assert group.pickup_window_days == 5
        assert sorted(day.weekday for day in group.pickup_days) == [2, 5]

        membership = await _get_membership(
            db_session,
            email="kabul-yonetici@example.com",
            group_id=group_id,
        )
        assert membership is not None
        assert membership.role == ROLE_MANAGER
        assert membership.status == STATUS_ACTIVE

        detail = await manager.get(f"/groups/{group_id}")
        assert detail.status_code == 200
        assert "Kabul Grubu" in detail.text
        assert "Kızılay Meydanı" in detail.text
        assert "Salı" in detail.text
        assert "Cuma" in detail.text
        assert "5 gün" in detail.text
        assert "Grup Yöneticisi" in detail.text
        assert "Davet bağlantısı" in detail.text
        assert f"/join/{group.invite_code}" in detail.text

        settings_page = await manager.get(f"/groups/{group_id}/settings")
        assert settings_page.status_code == 200
        update = await manager.post(
            f"/groups/{group_id}/settings",
            data={
                "csrf_token": _extract_form_csrf(
                    settings_page.text,
                    f"/groups/{group_id}/settings",
                ),
                "pickup_days": ["1", "3", "7"],
                "pickup_window_days": "7",
            },
            follow_redirects=False,
        )
        assert update.status_code == 303
        assert update.headers["location"] == f"/groups/{group_id}"

        updated_group = await _get_group(db_session, group_id)
        assert updated_group.invite_code == group.invite_code
        assert updated_group.pickup_window_days == 7
        assert sorted(day.weekday for day in updated_group.pickup_days) == [1, 3, 7]

        updated_detail = await manager.get(f"/groups/{group_id}")
        assert "Pazartesi" in updated_detail.text
        assert "Çarşamba" in updated_detail.text
        days_match = re.search(
            r"<dt>Haftalık teslim günleri</dt>\s*<dd>([^<]*)</dd>", updated_detail.text
        )
        assert days_match is not None
        shown_days = {day.strip() for day in days_match.group(1).split(",")}
        assert shown_days == {"Pazartesi", "Çarşamba", "Pazar"}
        assert "7 gün" in updated_detail.text


async def test_uc1_group_access_and_validation_rules(db_session):
    async with _new_client() as manager:
        await _register(manager, email="uc1-yonetici@example.com")
        group_id = await _create_group(
            manager,
            name="Yetki Grubu",
            pickup_point="Kızılay",
            days=(1, 4),
        )
        group = await _get_group(db_session, group_id)

        form_page = await manager.get("/groups/new")
        invalid = await manager.post(
            "/groups/new",
            data={
                "csrf_token": _extract_form_csrf(form_page.text, "/groups/new"),
                "name": "A",
                "pickup_point": "X",
                "pickup_days": ["1"],
                "pickup_window_days": "8",
            },
            follow_redirects=False,
        )
        assert invalid.status_code == 422
        assert "Grup adı en az 2 karakter" in invalid.text

        groups_before = (
            await db_session.execute(select(func.count()).select_from(Group))
        ).scalar_one()
        missing_csrf = await manager.post(
            "/groups/new",
            data={
                "name": "Yeni Grup",
                "pickup_point": "Yeni Nokta",
                "pickup_days": ["1", "4"],
                "pickup_window_days": "7",
            },
            follow_redirects=False,
        )
        assert missing_csrf.status_code == 403
        assert "Güvenlik doğrulaması" in missing_csrf.text
        groups_after = (
            await db_session.execute(select(func.count()).select_from(Group))
        ).scalar_one()
        assert groups_after == groups_before

        async with _new_client() as consumer:
            await _register(
                consumer,
                email="uc1-tuketici@example.com",
                next_url=f"/join/{group.invite_code}",
            )
            join = await _join(
                consumer,
                invite_code=group.invite_code,
                role=ROLE_CONSUMER,
            )
            assert join.status_code == 303
            assert (await consumer.get(f"/groups/{group_id}")).status_code == 200
            assert (await consumer.get(f"/groups/{group_id}/settings")).status_code == 403

        async with _new_client() as outsider:
            await _register(outsider, email="uc1-grup-disi@example.com")
            assert (await outsider.get(f"/groups/{group_id}")).status_code == 403
            assert (await outsider.get(f"/groups/{group_id}/settings")).status_code == 403


async def test_uc2_consumer_registers_from_invite_and_joins(db_session):
    async with _new_client() as manager:
        await _register(manager, email="uc2-yonetici@example.com")
        group_id = await _create_group(
            manager,
            name="Davet Grubu",
            pickup_point="Moda Sahili",
            days=(2, 5),
        )
        group = await _get_group(db_session, group_id)

    async with _new_client() as consumer:
        anonymous_page = await consumer.get(f"/join/{group.invite_code}")
        assert anonymous_page.status_code == 200
        assert "Davet Grubu" in anonymous_page.text
        assert "Moda Sahili" in anonymous_page.text
        assert f'href="/login?next=/join/{group.invite_code}"' in anonymous_page.text
        assert f'href="/register?next=/join/{group.invite_code}"' in anonymous_page.text
        assert f'action="/join/{group.invite_code}"' not in anonymous_page.text

        await _register(
            consumer,
            email="uc2-tuketici@example.com",
            next_url=f"/join/{group.invite_code}",
        )
        join_page = await consumer.get(f"/join/{group.invite_code}")
        assert join_page.status_code == 200
        assert "Katılım rolünüzü seçin" in join_page.text
        role_values = set(
            re.findall(r'<input[^>]*name="role"[^>]*value="([^"]+)"', join_page.text)
        )
        assert role_values == {ROLE_PRODUCER, ROLE_CONSUMER}

        join = await _join(
            consumer,
            invite_code=group.invite_code,
            role=ROLE_CONSUMER,
        )
        assert join.status_code == 303
        assert join.headers["location"] == f"/groups/{group_id}"

        membership = await _get_membership(
            db_session,
            email="uc2-tuketici@example.com",
            group_id=group_id,
        )
        assert membership is not None
        assert membership.role == ROLE_CONSUMER
        assert membership.status == STATUS_ACTIVE

        detail = await consumer.get(f"/groups/{group_id}")
        assert detail.status_code == 200
        assert "Tüketici" in detail.text
        assert group.invite_code not in detail.text


async def test_uc2_producer_applies_and_sees_pending_status(db_session):
    async with _new_client() as manager:
        await _register(manager, email="uc2-uretici-yonetici@example.com")
        group_id = await _create_group(
            manager,
            name="Üretici Davet Grubu",
            pickup_point="Batıkent",
            days=(3, 6),
        )
        group = await _get_group(db_session, group_id)

    async with _new_client() as producer:
        await _register(
            producer,
            email="uc2-uretici@example.com",
            display_name="Kabul Üreticisi",
            next_url=f"/join/{group.invite_code}",
        )
        join = await _join(
            producer,
            invite_code=group.invite_code,
            role=ROLE_PRODUCER,
        )
        assert join.status_code == 303
        assert join.headers["location"] == f"/join/{group.invite_code}"

        pending_page = await producer.get(f"/join/{group.invite_code}")
        assert pending_page.status_code == 200
        assert "onayı bekleniyor" in pending_page.text
        assert "Üretici Davet Grubu" in pending_page.text

        membership = await _get_membership(
            db_session,
            email="uc2-uretici@example.com",
            group_id=group_id,
        )
        assert membership is not None
        assert membership.role == ROLE_PRODUCER
        assert membership.status == STATUS_PENDING
        assert (await producer.get(f"/groups/{group_id}")).status_code == 403


async def test_uc2_active_and_pending_members_cannot_join_twice(db_session):
    async with _new_client() as manager:
        await _register(manager, email="uc2-tekrar-yonetici@example.com")
        group_id = await _create_group(
            manager,
            name="Tekrar Grubu",
            pickup_point="Çayyolu",
            days=(1, 4),
        )
        group = await _get_group(db_session, group_id)

    async with _new_client() as consumer:
        await _register(
            consumer,
            email="uc2-tekrar-tuketici@example.com",
            next_url=f"/join/{group.invite_code}",
        )
        join = await _join(consumer, invite_code=group.invite_code, role=ROLE_CONSUMER)
        assert join.status_code == 303

        duplicate = await consumer.post(
            f"/join/{group.invite_code}",
            data={
                "csrf_token": await _session_csrf(consumer),
                "role": ROLE_CONSUMER,
            },
            follow_redirects=False,
        )
        assert duplicate.status_code == 409
        assert "zaten aktif üyesiniz" in duplicate.text
        consumer_membership_count = (
            await db_session.execute(
                select(func.count())
                .select_from(Membership)
                .join(User, User.id == Membership.user_id)
                .where(
                    User.email == "uc2-tekrar-tuketici@example.com",
                    Membership.group_id == group_id,
                )
            )
        ).scalar_one()
        assert consumer_membership_count == 1

    async with _new_client() as producer:
        await _register(
            producer,
            email="uc2-tekrar-uretici@example.com",
            next_url=f"/join/{group.invite_code}",
        )
        join = await _join(producer, invite_code=group.invite_code, role=ROLE_PRODUCER)
        assert join.status_code == 303

        duplicate = await producer.post(
            f"/join/{group.invite_code}",
            data={
                "csrf_token": await _session_csrf(producer),
                "role": ROLE_PRODUCER,
            },
            follow_redirects=False,
        )
        assert duplicate.status_code == 409
        assert "onay bekleyen" in duplicate.text

        membership = await _get_membership(
            db_session,
            email="uc2-tekrar-uretici@example.com",
            group_id=group_id,
        )
        assert membership is not None
        assert membership.status == STATUS_PENDING


async def test_uc2_rejected_producer_can_reapply(db_session):
    async with _new_client() as manager:
        await _register(manager, email="uc2-red-yonetici@example.com")
        group_id = await _create_group(
            manager,
            name="Yeniden Başvuru Grubu",
            pickup_point="Eryaman",
            days=(2, 5),
        )
        group = await _get_group(db_session, group_id)

    async with _new_client() as producer:
        await _register(
            producer,
            email="uc2-red-uretici@example.com",
            display_name="Reddedilen Üretici",
            next_url=f"/join/{group.invite_code}",
        )
        join = await _join(producer, invite_code=group.invite_code, role=ROLE_PRODUCER)
        assert join.status_code == 303

        membership = await _get_membership(
            db_session,
            email="uc2-red-uretici@example.com",
            group_id=group_id,
        )
        assert membership is not None
        membership_id = membership.id

    async with _new_client() as manager:
        await _login(manager, email="uc2-red-yonetici@example.com")
        reject = await _decide(
            manager,
            group_id=group_id,
            membership_id=membership_id,
            action="reject",
        )
        assert reject.status_code == 303
        assert reject.headers["location"] == f"/groups/{group_id}/applications"

    async with _new_client() as producer:
        await _login(producer, email="uc2-red-uretici@example.com")
        rejected_page = await producer.get(f"/join/{group.invite_code}")
        assert rejected_page.status_code == 200
        assert "reddedilmiştir" in rejected_page.text

        reapply = await _join(
            producer,
            invite_code=group.invite_code,
            role=ROLE_PRODUCER,
        )
        assert reapply.status_code == 303
        assert reapply.headers["location"] == f"/join/{group.invite_code}"

        membership = await _get_membership(
            db_session,
            email="uc2-red-uretici@example.com",
            group_id=group_id,
        )
        assert membership is not None
        assert membership.id == membership_id
        assert membership.status == STATUS_PENDING
        assert membership.role == ROLE_PRODUCER


async def test_uc3_manager_approves_producer_and_producer_gains_access(db_session):
    async with _new_client() as manager:
        await _register(manager, email="uc3-yonetici@example.com")
        group_id = await _create_group(
            manager,
            name="Onay Grubu",
            pickup_point="Tunalı Hilmi",
            days=(1, 4),
        )
        group = await _get_group(db_session, group_id)

    async with _new_client() as producer:
        await _register(
            producer,
            email="uc3-uretici@example.com",
            display_name="Onaylanacak Üretici",
            next_url=f"/join/{group.invite_code}",
        )
        join = await _join(producer, invite_code=group.invite_code, role=ROLE_PRODUCER)
        assert join.status_code == 303

        membership = await _get_membership(
            db_session,
            email="uc3-uretici@example.com",
            group_id=group_id,
        )
        assert membership is not None
        membership_id = membership.id
        assert membership.status == STATUS_PENDING

    async with _new_client() as manager:
        await _login(manager, email="uc3-yonetici@example.com")
        applications = await manager.get(f"/groups/{group_id}/applications")
        assert applications.status_code == 200
        assert "Onaylanacak Üretici" in applications.text
        assert "uc3-uretici@example.com" in applications.text

        approve = await _decide(
            manager,
            group_id=group_id,
            membership_id=membership_id,
            action="approve",
        )
        assert approve.status_code == 303
        assert approve.headers["location"] == f"/groups/{group_id}/applications"

        empty_page = await manager.get(f"/groups/{group_id}/applications")
        assert "Bekleyen üretici başvurusu yok." in empty_page.text

    async with _new_client() as producer:
        await _login(producer, email="uc3-uretici@example.com")
        detail = await producer.get(f"/groups/{group_id}")
        assert detail.status_code == 200
        assert "Üretici" in detail.text

        membership = await _get_membership(
            db_session,
            email="uc3-uretici@example.com",
            group_id=group_id,
        )
        assert membership is not None
        assert membership.status == STATUS_ACTIVE
        assert membership.role == ROLE_PRODUCER


async def test_uc3_reject_and_authorization_conflicts(db_session):
    async with _new_client() as manager:
        await _register(manager, email="uc3-red-yonetici@example.com")
        group_id = await _create_group(
            manager,
            name="Red Grubu",
            pickup_point="Dikmen",
            days=(3, 6),
        )
        group = await _get_group(db_session, group_id)

    async with _new_client() as producer:
        await _register(
            producer,
            email="uc3-red-uretici@example.com",
            display_name="Reddedilecek Üretici",
            next_url=f"/join/{group.invite_code}",
        )
        join = await _join(producer, invite_code=group.invite_code, role=ROLE_PRODUCER)
        assert join.status_code == 303

        membership = await _get_membership(
            db_session,
            email="uc3-red-uretici@example.com",
            group_id=group_id,
        )
        assert membership is not None
        membership_id = membership.id

    async with _new_client() as manager:
        await _login(manager, email="uc3-red-yonetici@example.com")
        reject = await _decide(
            manager,
            group_id=group_id,
            membership_id=membership_id,
            action="reject",
        )
        assert reject.status_code == 303
        assert reject.headers["location"] == f"/groups/{group_id}/applications"

        already_decided = await manager.post(
            f"/groups/{group_id}/applications/{membership_id}/approve",
            data={"csrf_token": await _session_csrf(manager)},
            follow_redirects=False,
        )
        assert already_decided.status_code == 409
        assert ALREADY_REJECTED_MESSAGE in already_decided.text

    async with _new_client() as producer:
        await _login(producer, email="uc3-red-uretici@example.com")
        assert (await producer.get(f"/groups/{group_id}")).status_code == 403
        rejected_page = await producer.get(f"/join/{group.invite_code}")
        assert "reddedilmiştir" in rejected_page.text

    async with _new_client() as outsider:
        await _register(outsider, email="uc3-grup-disi@example.com")
        assert (await outsider.get(f"/groups/{group_id}/applications")).status_code == 403

        membership = await _get_membership(
            db_session,
            email="uc3-red-uretici@example.com",
            group_id=group_id,
        )
        assert membership is not None
        assert membership.status == STATUS_REJECTED


async def test_full_uc1_uc2_uc3_lifecycle(db_session):
    async with _new_client() as manager:
        await _register(manager, email="tam-yonetici@example.com")
        group_id = await _create_group(
            manager,
            name="Tam Döngü Grubu",
            pickup_point="Kızılay Meydanı",
            days=(1, 4),
        )
        group = await _get_group(db_session, group_id)

    async with _new_client() as consumer:
        await _register(
            consumer,
            email="tam-tuketici@example.com",
            next_url=f"/join/{group.invite_code}",
        )
        consumer_join = await _join(
            consumer,
            invite_code=group.invite_code,
            role=ROLE_CONSUMER,
        )
        assert consumer_join.status_code == 303
        assert consumer_join.headers["location"] == f"/groups/{group_id}"

    async with _new_client() as producer:
        await _register(
            producer,
            email="tam-uretici@example.com",
            display_name="Tam Döngü Üreticisi",
            next_url=f"/join/{group.invite_code}",
        )
        producer_join = await _join(
            producer,
            invite_code=group.invite_code,
            role=ROLE_PRODUCER,
        )
        assert producer_join.status_code == 303

        producer_membership = await _get_membership(
            db_session,
            email="tam-uretici@example.com",
            group_id=group_id,
        )
        assert producer_membership is not None
        producer_membership_id = producer_membership.id

    async with _new_client() as manager:
        await _login(manager, email="tam-yonetici@example.com")
        approve = await _decide(
            manager,
            group_id=group_id,
            membership_id=producer_membership_id,
            action="approve",
        )
        assert approve.status_code == 303

    async with _new_client() as consumer:
        await _login(consumer, email="tam-tuketici@example.com")
        consumer_detail = await consumer.get(f"/groups/{group_id}")
        assert consumer_detail.status_code == 200
        assert "Tüketici" in consumer_detail.text
        assert group.invite_code not in consumer_detail.text

    async with _new_client() as producer:
        await _login(producer, email="tam-uretici@example.com")
        producer_detail = await producer.get(f"/groups/{group_id}")
        assert producer_detail.status_code == 200
        assert "Üretici" in producer_detail.text

    async with _new_client() as manager:
        await _login(manager, email="tam-yonetici@example.com")
        manager_detail = await manager.get(f"/groups/{group_id}")
        assert manager_detail.status_code == 200
        assert "Grup Yöneticisi" in manager_detail.text
        assert "Davet bağlantısı" in manager_detail.text
        assert f"/join/{group.invite_code}" in manager_detail.text
