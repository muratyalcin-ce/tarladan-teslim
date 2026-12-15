def test_guide_page_is_public_and_lists_roles(client):
    response = client.get("/guide")

    assert response.status_code == 200
    for heading in ("Tüketici", "Üretici", "Grup Yöneticisi", "Teslim noktası"):
        assert heading in response.text
    assert 'href="/guide"' in response.text


def test_guide_link_is_in_footer(client):
    response = client.get("/")

    assert response.status_code == 200
    assert '<a href="/guide">Kullanım kılavuzu</a>' in response.text
