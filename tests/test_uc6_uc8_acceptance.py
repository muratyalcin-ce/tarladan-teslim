from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog_products import CatalogProduct
from app.models.harvest_list_items import HarvestListItem
from app.models.notifications import Notification
from app.models.orders import Order
from app.services.applications import TURKEY_TZ
from tests.factories import create_group, create_membership, create_user
from tests.order_helpers import element_text, order_lines, order_state
from tests.test_collection import collection_totals
from tests.test_uc1_uc3_acceptance import _login, _new_client
from tests.test_uc4_uc5_acceptance import _submit_form


async def test_uc6_uc8_collect_deliver_and_pick_up_order(db_session: AsyncSession):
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

    async with (
        _new_client() as producer_client,
        _new_client() as consumer_client,
        _new_client() as manager_client,
    ):
        # UC4: Üretici listeyi oluşturur, kalem ekler ve yayınlar.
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
        added = await _submit_form(
            producer_client,
            f"{list_path}/items",
            draft.text,
            product_id=str(product.id),
            price="25",
            quantity="10",
        )
        assert added.status_code == 303

        draft = await producer_client.get(list_path)
        published = await _submit_form(producer_client, f"{list_path}/publish", draft.text)
        assert published.status_code == 303

        item_id = await db_session.scalar(
            select(HarvestListItem.id).where(HarvestListItem.harvest_list_id == list_id)
        )
        assert item_id is not None

        # UC5: Tüketici sipariş verir ve simüle ödemeyi tamamlar.
        await _login(consumer_client, email=consumer.email)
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

        order_id = await db_session.scalar(
            select(Order.id).where(
                Order.harvest_list_id == list_id,
                Order.consumer_membership_id == membership.id,
            )
        )
        assert order_id is not None

        payment_path = f"/orders/{order_id}/payment"
        payment_page = await consumer_client.get(payment_path)
        assert payment_page.status_code == 200
        paid = await _submit_form(consumer_client, payment_path, payment_page.text)
        assert paid.status_code == 303
        assert paid.headers["location"] == "/orders"

        # UC6: Toplama listesi, sipariş miktarıyla birebir aynı toplamı gösterir.
        collection_page = await producer_client.get(f"/harvest-lists/{list_id}/collection")
        assert collection_page.status_code == 200
        assert collection_totals(collection_page.text) == {item_id: 2}
        assert "Domates" in collection_page.text

        # UC7: Teslim listesinde siparişi teslimata hazır işaretler.
        delivery_path = f"/harvest-lists/{list_id}/delivery"
        delivery_page = await producer_client.get(delivery_path)
        assert delivery_page.status_code == 200
        assert f'id="delivery-order-{order_id}"' in delivery_page.text
        ready_path = f"/orders/{order_id}/ready"
        marked = await _submit_form(producer_client, ready_path, delivery_page.text)
        assert marked.status_code == 303
        assert marked.headers["location"] == delivery_path

        delivery_page = await producer_client.get(delivery_path)
        assert element_text(delivery_page.text, f"delivery-order-{order_id}-status") == (
            "Teslimata hazır"
        )

        notification_id = await db_session.scalar(
            select(Notification.id).where(
                Notification.order_id == order_id,
                Notification.user_id == consumer.id,
            )
        )
        assert notification_id is not None

        # Teslim kodu yalnızca tüketicinin bildiriminde görünür.
        consumer_notifications = await consumer_client.get("/notifications")
        assert consumer_notifications.status_code == 200
        code = element_text(consumer_notifications.text, f"notification-{notification_id}-code")
        assert code is not None and len(code) == 6 and code.isdigit()
        assert code not in delivery_page.text
        assert code not in (await consumer_client.get("/pickup")).text

        await _login(manager_client, email=manager.email)
        assert code not in (await manager_client.get(f"/groups/{group.id}")).text

        # UC8: Tüketici kodu teslim noktası ekranına girer.
        pickup_path = "/pickup"
        pickup_page = await consumer_client.get(pickup_path)
        assert pickup_page.status_code == 200
        pickup_result = await _submit_form(
            consumer_client, "/pickup/verify", pickup_page.text, code=code
        )
        assert pickup_result.status_code == 200
        assert element_text(pickup_result.text, "pickup-result") == "Bölme açıldı."

        orders_page = await consumer_client.get("/orders")
        assert orders_page.status_code == 200
        assert element_text(orders_page.text, f"order-{order_id}-status") == "Teslim edildi"
        assert order_lines(orders_page.text, order_id) == ["Domates: 2 kg"]

    assert await order_state(db_session, order_id) == ("picked_up", "paid")
    db_session.expire_all()
    remaining_code = await db_session.scalar(
        select(Notification.delivery_code).where(Notification.id == notification_id)
    )
    assert remaining_code is None
    remaining = await db_session.scalar(
        select(HarvestListItem.quantity_available).where(HarvestListItem.id == item_id)
    )
    assert remaining == 8
