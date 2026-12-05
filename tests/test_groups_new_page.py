import re

from tests.factories import create_user


def _extract_csrf(html: str) -> str:
    match = re.search(r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


async def test_anonymous_is_redirected_to_login(async_client):
    response = await async_client.get("/groups/new", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login?next=/groups/new"


async def test_logged_in_user_sees_group_form(async_client, db_session):
    await create_user(db_session, email="uye@example.com", password="DogruParola123!")
    page = await async_client.get("/login")
    login = await async_client.post(
        "/login",
        data={
            "email": "uye@example.com",
            "password": "DogruParola123!",
            "csrf_token": _extract_csrf(page.text),
        },
        follow_redirects=False,
    )
    assert login.status_code == 303

    response = await async_client.get("/groups/new")
    html = response.text

    assert response.status_code == 200
    assert "İçeriğe geç" in html

    # Menüdeki çıkış formu da csrf_token taşıdığı için yalnızca grup formunun içine bakılır.
    form_match = re.search(r'<form[^>]*\saction="/groups/new"[^>]*>(.*?)</form>', html, re.DOTALL)
    assert form_match is not None
    html = form_match.group(1)

    names = re.findall(r'<input[^>]*\sname="([^"]+)"', html)
    assert names == [
        "csrf_token",
        "name",
        "pickup_point",
        *["pickup_days"] * 7,
        "pickup_window_days",
    ]
    for field in ["name", "pickup_point", "pickup_window_days"]:
        assert f'<label for="{field}">' in html
        assert f'id="{field}"' in html
    for value in range(1, 8):
        assert f'<label for="pickup_days_{value}">' in html
        checkbox = f'id="pickup_days_{value}" name="pickup_days" type="checkbox" value="{value}"'
        assert checkbox in html
    assert 'name="name" type="text" maxlength="120" required' in html
    assert 'name="pickup_point" type="text" maxlength="255" required' in html
    assert 'min="1"' in html
    assert 'max="7"' in html
    assert 'step="1"' in html
    assert 'value="7"' in html
    assert 'aria-describedby="pickup-days-help"' in html
    assert 'id="pickup-days-help"' in html
    assert "Haftada 2 ya da 3 gün seçin." in html
    assert '<button type="submit">' in html
