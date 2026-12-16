def test_healthz(client):
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_index_renders_base_layout(client):
    response = client.get("/")

    assert response.status_code == 200
    assert "Tarladan Teslim" in response.text
    assert 'class="brand"' in response.text
    assert 'alt="Tarladan Teslim"' in response.text
    assert "tarladan-logo-light.svg" in response.text
    assert "tarladan-logo-dark.svg" in response.text
    assert "İçeriğe geç" in response.text
    assert "Üreticiden tüketiciye" in response.text


def test_hello_returns_fragment(client):
    response = client.get("/hello", params={"name": "Ada"})

    assert response.status_code == 200
    assert "Merhaba, <strong>Ada</strong>" in response.text
    assert "<html" not in response.text


def test_readyz_checks_database(client):
    response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_static_css_is_served(client):
    response = client.get("/static/css/style.css")

    assert response.status_code == 200
    assert "text/css" in response.headers["content-type"]


def test_logo_assets_are_served(client):
    for name in ("tarladan-logo-light.svg", "tarladan-logo-dark.svg"):
        response = client.get(f"/static/img/{name}")

        assert response.status_code == 200
        assert "image/svg+xml" in response.headers["content-type"]


def test_ui_script_is_served(client):
    response = client.get("/static/js/ui.js")

    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]
    assert "data-copy-target" in response.text
