def test_healthz(client):
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_index_renders_base_layout(client):
    response = client.get("/")

    assert response.status_code == 200
    assert "Tarladan Teslim" in response.text
    assert "İçeriğe geç" in response.text
    assert "htmx denemesi" in response.text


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
