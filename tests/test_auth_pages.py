import re

import pytest

PAGES = {
    "/register": ["display_name", "email", "password", "password_confirm", "kvkk_accepted"],
    "/login": ["email", "password"],
}


@pytest.mark.parametrize(("path", "fields"), PAGES.items())
def test_auth_page_renders_labelled_form(client, path, fields):
    response = client.get(path)

    assert response.status_code == 200
    assert "İçeriğe geç" in response.text
    input_names = re.findall(r'<input[^>]*\sname="([^"]+)"', response.text)
    assert input_names == ["csrf_token", *fields]
    for field in fields:
        assert f'<label for="{field}">' in response.text
        assert f'id="{field}"' in response.text


@pytest.mark.parametrize("path", PAGES)
def test_auth_form_cannot_leak_password_into_url(client, path):
    response = client.get(path)

    assert f'method="post" action="{path}"' in response.text
    assert '<button type="submit">' in response.text
    assert re.search(
        r'<input[^>]*type="hidden"[^>]*name="csrf_token"',
        response.text,
    )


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


@pytest.mark.parametrize(
    ("path", "toggle_count"),
    [("/login", 1), ("/register", 2)],
)
def test_password_fields_have_accessible_show_toggle(client, path, toggle_count):
    text = client.get(path).text

    assert text.count("data-password-toggle") == toggle_count
    assert text.count('aria-pressed="false"') == toggle_count
    assert text.count('aria-label="Parolayı göster"') == toggle_count
    assert text.count("password-toggle__icon--show") == toggle_count
    assert text.count("password-toggle__icon--hide") == toggle_count
    assert ">Göster</button>" not in text


def test_password_toggle_script_is_served(client):
    response = client.get("/static/js/password-toggle.js")

    assert response.status_code == 200
    assert "aria-pressed" in response.text
