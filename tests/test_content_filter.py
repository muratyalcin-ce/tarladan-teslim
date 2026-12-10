"""İçerik denetimi: telefon numarası, IBAN ve bağlantı (FR-4.10.12)."""

import pytest
from httpx import AsyncClient

from app.services.content_filter import contains_contact_info
from tests.factories import create_user
from tests.order_helpers import element_text
from tests.test_orders_create import _extract_form_csrf, _input_value, _login

MESSAGE = "Bu alana telefon numarası, IBAN ya da bağlantı yazılamaz."
PASSWORD = "GucluParola123!"

# İsterlerdeki örnekler: reddedilir.
REJECTED = [
    "0555 123 45 67",
    "TR12 3456 7890 1234 5678 9012 34",
    "http://ornek.com",
    "www.ornek.com",
]
# Kabul edilmesi gereken olağan metinler.
ACCEPTED = [
    "Kızılay Mah. 5. Sokak No: 12/3, 06420",
    "Ayşe Nur Yılmaz",
    "Gazi Üni. Teknoloji Fak.",
]


@pytest.mark.parametrize("text", REJECTED)
def test_rejects_requirement_examples(text):
    assert contains_contact_info(text) is True


@pytest.mark.parametrize("text", ACCEPTED)
def test_accepts_ordinary_text(text):
    assert contains_contact_info(text) is False


# /register: ad soyad -------------------------------------------------------


async def _post_register(client: AsyncClient, *, display_name: str, email: str):
    page = await client.get("/register")
    return await client.post(
        "/register",
        data={
            "display_name": display_name,
            "email": email,
            "password": PASSWORD,
            "password_confirm": PASSWORD,
            "kvkk_accepted": "1",
            "csrf_token": _extract_form_csrf(page.text, "/register"),
        },
        follow_redirects=False,
    )


@pytest.mark.parametrize("text", REJECTED)
async def test_register_rejects_contact_info_in_name(async_client, text):
    """FR-4.10.12: ad soyadda telefon/IBAN/bağlantı → 422, ileti alanın altında."""
    response = await _post_register(async_client, display_name=text, email="yeni@example.com")

    assert response.status_code == 422
    assert element_text(response.text, "display_name-error") == MESSAGE
    assert _input_value(response.text, "display_name") == text
    assert _input_value(response.text, "email") == "yeni@example.com"
    assert _input_value(response.text, "password") in (None, "")
    assert _input_value(response.text, "password_confirm") in (None, "")


@pytest.mark.parametrize("index", range(len(ACCEPTED)))
async def test_register_accepts_ordinary_name(async_client, index):
    response = await _post_register(
        async_client, display_name=ACCEPTED[index], email=f"kabul{index}@example.com"
    )

    assert response.status_code == 303


# /groups/new: grup adı ve teslim noktası ------------------------------------


async def _post_group(client: AsyncClient, *, name: str, pickup_point: str):
    page = await client.get("/groups/new")
    return await client.post(
        "/groups/new",
        data={
            "name": name,
            "pickup_point": pickup_point,
            "pickup_days": ["1", "4"],
            "pickup_window_days": "5",
            "csrf_token": _extract_form_csrf(page.text, "/groups/new"),
        },
        follow_redirects=False,
    )


@pytest.mark.parametrize("field", ["name", "pickup_point"])
@pytest.mark.parametrize("text", REJECTED)
async def test_group_rejects_contact_info(async_client, db_session, field, text):
    """FR-4.10.12: grup adı ve teslim noktasında telefon/IBAN/bağlantı → 422."""
    await create_user(db_session, email="kurucu@example.com", password=PASSWORD)
    await _login(async_client, email="kurucu@example.com")
    values = {"name": "Mahalle Grubu", "pickup_point": "Kızılay"}
    values[field] = text

    response = await _post_group(async_client, **values)

    assert response.status_code == 422
    assert element_text(response.text, f"{field}-error") == MESSAGE
    other = "pickup_point" if field == "name" else "name"
    assert element_text(response.text, f"{other}-error") is None
    assert _input_value(response.text, "name") == values["name"]
    assert _input_value(response.text, "pickup_point") == values["pickup_point"]
    assert _input_value(response.text, "pickup_window_days") == "5"


@pytest.mark.parametrize("field", ["name", "pickup_point"])
@pytest.mark.parametrize("text", ACCEPTED)
async def test_group_accepts_ordinary_text(async_client, db_session, field, text):
    await create_user(db_session, email="kurucu@example.com", password=PASSWORD)
    await _login(async_client, email="kurucu@example.com")
    values = {"name": "Mahalle Grubu", "pickup_point": "Kızılay"}
    values[field] = text

    response = await _post_group(async_client, **values)

    assert response.status_code == 303
