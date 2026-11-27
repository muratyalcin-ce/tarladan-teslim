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
    assert re.findall(r'<input[^>]*\sname="([^"]+)"', response.text) == fields
    for field in fields:
        assert f'<label for="{field}">' in response.text
        assert f'id="{field}"' in response.text


@pytest.mark.parametrize("path", PAGES)
def test_auth_form_cannot_leak_password_into_url(client, path):
    response = client.get(path)

    assert f'method="post" action="{path}"' in response.text
    assert '<button type="button">' in response.text


@pytest.mark.parametrize("path", PAGES)
def test_home_link_is_not_marked_current(client, path):
    assert 'aria-current="page"' not in client.get(path).text


def test_home_link_is_marked_current_on_index(client):
    assert 'aria-current="page"' in client.get("/").text
