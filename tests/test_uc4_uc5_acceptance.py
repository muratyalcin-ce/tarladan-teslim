from datetime import datetime, timedelta
from decimal import Decimal

from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog_products import CatalogProduct
from app.models.harvest_list_items import HarvestListItem
from app.models.orders import Order
from app.services.applications import TURKEY_TZ
from tests.factories import create_group, create_membership, create_user
from tests.order_helpers import element_text, order_lines, order_state
from tests.test_uc1_uc3_acceptance import _extract_form_csrf, _login, _new_client


async def _submit_form(client: AsyncClient, action: str, page_html: str, **fields: str) -> Response:
    return await client.post(
        action,
        data={**fields, "csrf_token": _extract_form_csrf(page_html, action)},
        follow_redirects=False,
    )


async def test_uc4_uc5_publish_harvest_and_pay_for_order(db_session: AsyncSession):
    manager = await create_user(db_session, email="manager@example.com")
    producer = await create_user(db_session, email="producer@example.com")
    consumer = await create_user(db_session, email="consumer@example.com")
    group = await create_group(db_session, creator=manager)
    await create_membership(db_session, user=manager, group=group, role="manager")
    await create_membership(db_session, user=producer, group=group, role="producer")
    membership = await create_membership(db_session, user=consumer, group=group, role="consumer")
    product = CatalogProduct(name="Domates", unit="kg")
    db_session.add(product)
    await db_session.commit()
    await db_session.refresh(product)

    async with _new_client() as producer_client, _new_client() as consumer_client:
        # UC4: Üretici 10 kg domates içeren listeyi oluşturur ve yayınlar.
        await _login(producer_client, email=producer.email)
        group_lists_path = f"/groups/{group.id}/harvest-lists"
        create_path = f"{group_lists_path}/new"
        create_page = await producer_client.get(create_path)
        assert create_page.status_code == 200

        deadline = (datetime.now(TURKEY_TZ) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        created = await _submit_form(
            producer_client, create_path, create_page.text, order_deadline=deadline
        )
        assert created.status_code == 303
        list_path = created.headers["location"]
        list_id = int(list_path.rsplit("/", 1)[-1])

        draft = await producer_client.get(list_path)
        assert draft.status_code == 200
        item_path = f"{list_path}/items"
        added = await _submit_form(
            producer_client,
            item_path,
            draft.text,
            product_id=str(product.id),
            price="25",
            quantity="10",
        )
        assert added.status_code == 303

        draft = await producer_client.get(list_path)
        assert draft.status_code == 200
        published = await _submit_form(producer_client, f"{list_path}/publish", draft.text)
        assert published.status_code == 303

        item_id = await db_session.scalar(
            select(HarvestListItem.id).where(HarvestListItem.harvest_list_id == list_id)
        )
        assert item_id is not None

        # UC5: Tüketici yayındaki listeyi görür, 2 kg sipariş verir ve öder.
        await _login(consumer_client, email=consumer.email)
        visible_lists = await consumer_client.get(group_lists_path)
        assert visible_lists.status_code == 200
        assert f'id="harvest-list-{list_id}"' in visible_lists.text

        order_path = f"{list_path}/order"
        order_page = await consumer_client.get(order_path)
        assert order_page.status_code == 200
        ordered = await _submit_form(
            consumer_client,
            order_path,
            order_page.text,
            withdrawal_ack="1",
            **{f"quantity_{item_id}": "2"},
        )
        assert ordered.status_code == 303

        order_id, total = (
            await db_session.execute(
                select(Order.id, Order.total_amount).where(
                    Order.harvest_list_id == list_id,
                    Order.consumer_membership_id == membership.id,
                )
            )
        ).one()
        assert total == Decimal("50.00")

        payment_path = f"/orders/{order_id}/payment"
        assert ordered.headers["location"] == payment_path
        payment_page = await consumer_client.get(payment_path)
        assert payment_page.status_code == 200
        paid = await _submit_form(consumer_client, payment_path, payment_page.text)
        assert paid.status_code == 303
        assert paid.headers["location"] == "/orders"

        orders_page = await consumer_client.get("/orders")
        assert orders_page.status_code == 200
        assert element_text(orders_page.text, f"order-{order_id}-status") == "Ödendi"
        assert order_lines(orders_page.text, order_id) == ["Domates: 2 kg"]

    assert await order_state(db_session, order_id) == ("paid", "paid")
    remaining = await db_session.scalar(
        select(HarvestListItem.quantity_available).where(HarvestListItem.id == item_id)
    )
    assert remaining == 8
