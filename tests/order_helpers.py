"""Sipariş testlerinin ortak yardımcıları (ödeme, Siparişlerim, okuma anında iptal).

Yardımcılar ORM nesnesi değil kimlik ya da düz değer döndürür: uygulama commit
atınca test oturumundaki nesneler bayatlayabilir.
"""

import html
import re
from datetime import datetime
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.order_items import OrderItem
from app.models.orders import Order

PAID_STATUSES = ("paid", "ready_for_pickup", "picked_up")

PAYMENT_SIMULATION = "Bu ödeme adımı bir simülasyondur. Kart bilgisi istenmez."
ALREADY_PAID = "Bu siparişin ödemesi zaten yapıldı."
CANCELLED = "Bu sipariş iptal edildi."
NO_ORDERS = "Henüz siparişiniz yok."


async def insert_order(
    db_session: AsyncSession,
    *,
    list_id: int,
    membership_id: int,
    lines: list[tuple[int, str, str, int, Decimal]],
    status: str = "pending_payment",
    created_at: datetime | None = None,
    pickup_deadline: datetime | None = None,
) -> int:
    """Siparişi doğrudan veritabanına yazar; stok değiştirilmez.

    lines: (harvest_list_item_id, ürün adı, birim, miktar, birim fiyat).
    """
    total = sum((price * quantity for _, _, _, quantity, price in lines), Decimal("0.00"))
    values: dict = {
        "harvest_list_id": list_id,
        "consumer_membership_id": membership_id,
        "status": status,
        "payment_status": "paid" if status in PAID_STATUSES else "unpaid",
        "total_amount": total,
        "pickup_deadline": pickup_deadline,
    }
    if created_at is not None:
        values["created_at"] = created_at
    order = Order(**values)
    db_session.add(order)
    await db_session.commit()
    order_id = order.id
    for item_id, name, unit, quantity, price in lines:
        db_session.add(
            OrderItem(
                order_id=order_id,
                harvest_list_item_id=item_id,
                product_name=name,
                unit=unit,
                quantity=quantity,
                unit_price=price,
                line_total=price * quantity,
            )
        )
    await db_session.commit()
    return order_id


async def order_state(db_session: AsyncSession, order_id: int) -> tuple[str, str]:
    """(status, payment_status); test oturumunun önbelleği atlanır."""
    db_session.expire_all()
    row = (
        await db_session.execute(
            select(Order.status, Order.payment_status).where(Order.id == order_id)
        )
    ).one()
    return row.status, row.payment_status


async def order_item_rows(db_session: AsyncSession, order_id: int) -> dict[int, str]:
    """Sipariş kalemlerinin beklenen satır metni: {order_item_id: "Ad: miktar birim"}."""
    rows = (
        await db_session.execute(
            select(OrderItem.id, OrderItem.product_name, OrderItem.quantity, OrderItem.unit)
            .where(OrderItem.order_id == order_id)
            .order_by(OrderItem.id)
        )
    ).all()
    return {row.id: f"{row.product_name}: {row.quantity} {row.unit}" for row in rows}


async def latest_order_id(db_session: AsyncSession) -> int:
    db_session.expire_all()
    return await db_session.scalar(select(Order.id).order_by(Order.id.desc()).limit(1))


def element_text(page_html: str, element_id: str) -> str | None:
    """id'si verilen öğenin düz metni (iç içe aynı etiket yoksa); öğe yoksa None."""
    match = re.search(
        rf'<(\w+)[^>]*\sid="{re.escape(element_id)}"[^>]*>(.*?)</\1>', page_html, re.DOTALL
    )
    if match is None:
        return None
    text = html.unescape(re.sub(r"<[^>]+>", "", match.group(2)))
    return " ".join(text.split())


def has_id(page_html: str, element_id: str) -> bool:
    return re.search(rf'\sid="{re.escape(element_id)}"', page_html) is not None


def payment_item_rows(page_html: str) -> dict[int, str]:
    """Ödeme sayfasındaki kalemler: {order_item_id: satır metni}."""
    return {
        int(item_id): " ".join(html.unescape(text).split())
        for item_id, text in re.findall(
            r'<li id="payment-item-(\d+)">(.*?)</li>', page_html, re.DOTALL
        )
    }


def form_field_names(page_html: str, action: str) -> set[str]:
    """Verilen action'lı formdaki bütün alan adları (input, select, textarea)."""
    match = re.search(
        rf'<form[^>]*\saction="{re.escape(action)}"[^>]*>(.*?)</form>', page_html, re.DOTALL
    )
    assert match is not None, f"Form with action={action!r} not found"
    return set(re.findall(r'<(?:input|select|textarea)[^>]*\sname="([^"]+)"', match.group(1)))


def has_form(page_html: str, action: str) -> bool:
    return re.search(rf'<form[^>]*\saction="{re.escape(action)}"', page_html) is not None


def listed_order_ids(page_html: str) -> list[int]:
    """Siparişlerim listesindeki sipariş id'leri, sayfadaki sırayla."""
    return [int(value) for value in re.findall(r'<li id="order-(\d+)">', page_html)]


def order_lines(page_html: str, order_id: int) -> list[str]:
    """Siparişlerim'de bir siparişin kalem satırları."""
    match = re.search(rf'<li id="order-{order_id}">\s*<ul>(.*?)</ul>', page_html, re.DOTALL)
    assert match is not None, f"order {order_id} not found"
    return [
        " ".join(html.unescape(text).split())
        for text in re.findall(r"<li>(.*?)</li>", match.group(1), re.DOTALL)
    ]


def pay_link_ids(page_html: str) -> set[int]:
    return {int(value) for value in re.findall(r'\sid="order-(\d+)-pay"', page_html)}


async def post_payment(client: AsyncClient, order_id: int, *, csrf: str | None, extra=None):
    data: dict[str, str] = {}
    if csrf is not None:
        data["csrf_token"] = csrf
    data.update(extra or {})
    return await client.post(f"/orders/{order_id}/payment", data=data, follow_redirects=False)
