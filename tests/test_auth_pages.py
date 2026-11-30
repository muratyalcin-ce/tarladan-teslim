import re

import pytest

PAGES = {
    "/register": ["display_name", "email", "password", "password_confirm"],
    "/login": ["email", "password"],
}


@pytest.mark.parametrize(("path", "fields"), PAGES.items())
def test_auth_page_renders_labelled_form(client, path, fields):
    response = client.get(path)

    assert response.status_code == 200
    assert "İçeriğe geç" in response.text
    input_names = re.findall(r'<input[^>]*\sname="([^"]+)"', response.text)
    if path == "/login":
        assert input_names == ["csrf_token", *fields]
    else:
        assert input_names == fields
    for field in fields:
        assert f'<label for="{field}">' in response.text
        assert f'id="{field}"' in response.text


@pytest.mark.parametrize("path", PAGES)
def test_auth_form_cannot_leak_password_into_url(client, path):
    response = client.get(path)

    assert f'method="post" action="{path}"' in response.text
    if path == "/login":
        assert '<button type="submit">' in response.text
        assert re.search(
            r'<input[^>]*type="hidden"[^>]*name="csrf_token"',
            response.text,
        )
    else:
        assert '<button type="button">' in response.text


@pytest.mark.parametrize(
    ("path", "label"),
    [("/login", "Giriş"), ("/register", "Kayıt")],
)
def test_auth_link_is_marked_current(client, path, label):
    text = client.get(path).text

    assert f'<a href="{path}" aria-current="page">{label}</a>' in text
    assert '<a href="/" aria-current="page">' not in text


def test_home_link_is_marked_current_on_index(client):
    assert 'aria-current="page"' in client.get("/").text


def test_anonymous_nav_shows_auth_links(client):
    text = client.get("/").text

    assert 'href="/login"' in text
    assert 'href="/register"' in text
    assert "Çıkış" not in text
    assert 'class="user-menu"' not in text
