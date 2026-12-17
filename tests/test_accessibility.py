import re

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.permissions import ROLE_MANAGER
from tests.factories import create_group, create_membership, create_user
from tests.test_login import _extract_csrf


async def test_login_error_is_linked_to_both_fields(async_client: AsyncClient):
    page = await async_client.get("/login")
    response = await async_client.post(
        "/login",
        data={
            "email": "olmayan@example.com",
            "password": "YanlisParola123!",
            "csrf_token": _extract_csrf(page.text),
        },
    )

    assert response.status_code == 401
    assert 'id="login-error"' in response.text
    assert response.text.count('aria-describedby="login-error"') == 3
    assert response.text.count('aria-invalid="true"') == 2


def _assert_back_link_before_heading(page_html: str, heading: str) -> None:
    assert 'class="back-link"' in page_html
    assert page_html.index('class="back-link"') < page_html.index(f">{heading}</h1>")


async def test_nested_routes_keep_section_navigation_current(
    async_client: AsyncClient, db_session: AsyncSession
):
    manager = await create_user(db_session, email="manager@example.com")
    group = await create_group(db_session, creator=manager)
    await create_membership(db_session, user=manager, group=group, role=ROLE_MANAGER)

    login_page = await async_client.get("/login")
    login = await async_client.post(
        "/login",
        data={
            "email": manager.email,
            "password": "GucluParola123!",
            "csrf_token": _extract_csrf(login_page.text),
        },
        follow_redirects=False,
    )
    assert login.status_code == 303

    group_page = await async_client.get(f"/groups/{group.id}")
    assert group_page.status_code == 200
    assert re.search(
        r'<a class="user-menu__item" href="/groups" aria-current="page">',
        group_page.text,
    )

    for path, heading in [
        ("/groups", "Gruplarım"),
        ("/orders", "Siparişlerim"),
        ("/pickup", "Teslim noktası"),
        ("/notifications", "Bildirimler"),
    ]:
        response = await async_client.get(path)
        assert response.status_code == 200, path
        _assert_back_link_before_heading(response.text, heading)


def test_public_pages_have_top_back_link(client):
    for path, heading in [
        ("/guide", "Kullanım kılavuzu"),
        ("/kvkk", "KVKK Aydınlatma Metni"),
    ]:
        response = client.get(path)
        assert response.status_code == 200
        _assert_back_link_before_heading(response.text, heading)
