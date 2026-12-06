from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.models.catalog_products import CatalogProduct
from app.models.harvest_list_items import HarvestListItem
from app.models.harvest_lists import HarvestList
from app.models.order_items import OrderItem
from app.models.orders import Order
from app.permissions import ROLE_CONSUMER, ROLE_PRODUCER, STATUS_ACTIVE
from tests.factories import create_group, create_membership, create_user

SEED_SQL_PATH = Path(__file__).resolve().parents[1] / "scripts" / "seed_catalog.sql"


async def _create_product(
    db_session,
    *,
    name: str = "Domates",
    unit: str = "kg",
) -> CatalogProduct:
    product = CatalogProduct(name=name, unit=unit)
    db_session.add(product)
    await db_session.commit()
    await db_session.refresh(product)
    return product


async def _setup_group_and_producer(db_session):
    manager = await create_user(db_session, email="model-yonetici@example.com")
    producer = await create_user(db_session, email="model-uretici@example.com")
    group = await create_group(db_session, creator=manager)

    producer_membership = await create_membership(
        db_session,
        user=producer,
        group=group,
        role=ROLE_PRODUCER,
        status=STATUS_ACTIVE,
    )
    return group, producer_membership


async def _create_harvest_list(
    db_session,
    *,
    group,
    producer_membership,
    status: str | None = None,
    order_deadline: datetime | None = None,
) -> HarvestList:
    extra = {"status": status} if status is not None else {}
    harvest_list = HarvestList(
        group_id=group.id,
        producer_membership_id=producer_membership.id,
        order_deadline=order_deadline or datetime.now(UTC) + timedelta(days=1),
        **extra,
    )
    db_session.add(harvest_list)
    await db_session.commit()
    await db_session.refresh(harvest_list)
    return harvest_list


async def _create_harvest_item(
    db_session,
    *,
    harvest_list: HarvestList,
    product: CatalogProduct,
    quantity: int = 10,
    price: Decimal = Decimal("12.50"),
) -> HarvestListItem:
    item = HarvestListItem(
        harvest_list_id=harvest_list.id,
        product_id=product.id,
        unit=product.unit,
        price=price,
        quantity_available=quantity,
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)
    return item


async def _setup_consumer_membership(db_session, *, group):
    consumer = await create_user(db_session, email="model-tuketici@example.com")
    return await create_membership(
        db_session,
        user=consumer,
        group=group,
        role=ROLE_CONSUMER,
        status=STATUS_ACTIVE,
    )


async def _create_order(
    db_session,
    *,
    harvest_list: HarvestList,
    consumer_membership,
    status: str | None = None,
    payment_status: str | None = None,
    total_amount: Decimal = Decimal("25.00"),
) -> Order:
    extra = {}
    if status is not None:
        extra["status"] = status
    if payment_status is not None:
        extra["payment_status"] = payment_status
    order = Order(
        harvest_list_id=harvest_list.id,
        consumer_membership_id=consumer_membership.id,
        total_amount=total_amount,
        **extra,
    )
    db_session.add(order)
    await db_session.commit()
    await db_session.refresh(order)
    return order


async def _create_order_item(
    db_session,
    *,
    order: Order,
    harvest_item: HarvestListItem,
    product_name: str = "Domates",
    quantity: int = 2,
) -> OrderItem:
    order_item = OrderItem(
        order_id=order.id,
        harvest_list_item_id=harvest_item.id,
        product_name=product_name,
        unit=harvest_item.unit,
        quantity=quantity,
        unit_price=harvest_item.price,
        line_total=harvest_item.price * quantity,
    )
    db_session.add(order_item)
    await db_session.commit()
    await db_session.refresh(order_item)
    return order_item


async def test_catalog_product_defaults_and_unique_name(db_session):
    product = await _create_product(db_session)

    assert product.name == "Domates"
    assert product.unit == "kg"
    assert product.is_active is True

    db_session.add(CatalogProduct(name="Domates", unit="adet"))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_seed_catalog_sql_is_idempotent(db_session):
    seed_sql = SEED_SQL_PATH.read_text(encoding="utf-8")

    await db_session.execute(text(seed_sql))
    await db_session.commit()
    await db_session.execute(text(seed_sql))
    await db_session.commit()

    result = await db_session.execute(select(CatalogProduct))
    products = {product.name: product.unit for product in result.scalars().all()}

    assert products == {
        "Domates": "kg",
        "Salatalık": "kg",
        "Marul": "adet",
    }


async def test_harvest_list_defaults_to_draft_and_allows_published(db_session):
    group, producer_membership = await _setup_group_and_producer(db_session)

    draft = await _create_harvest_list(
        db_session,
        group=group,
        producer_membership=producer_membership,
    )
    published = await _create_harvest_list(
        db_session,
        group=group,
        producer_membership=producer_membership,
        status="published",
    )

    assert draft.status == "draft"
    assert draft.created_at is not None
    assert published.status == "published"


async def test_harvest_list_rejects_invalid_status(db_session):
    group, producer_membership = await _setup_group_and_producer(db_session)

    harvest_list = HarvestList(
        group_id=group.id,
        producer_membership_id=producer_membership.id,
        order_deadline=datetime.now(UTC) + timedelta(days=1),
        status="archived",
    )
    db_session.add(harvest_list)

    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_harvest_list_item_is_unique_per_list_and_product(db_session):
    group, producer_membership = await _setup_group_and_producer(db_session)
    harvest_list = await _create_harvest_list(
        db_session,
        group=group,
        producer_membership=producer_membership,
    )
    product = await _create_product(db_session)
    item = await _create_harvest_item(db_session, harvest_list=harvest_list, product=product)

    assert item.price == Decimal("12.50")
    assert item.quantity_available == 10

    db_session.add(
        HarvestListItem(
            harvest_list_id=harvest_list.id,
            product_id=product.id,
            unit=product.unit,
            price=Decimal("10.00"),
            quantity_available=5,
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.parametrize("quantity", [-1, 100_001])
async def test_harvest_list_item_quantity_range(db_session, quantity: int):
    group, producer_membership = await _setup_group_and_producer(db_session)
    harvest_list = await _create_harvest_list(
        db_session,
        group=group,
        producer_membership=producer_membership,
    )
    product = await _create_product(db_session)

    db_session.add(
        HarvestListItem(
            harvest_list_id=harvest_list.id,
            product_id=product.id,
            unit=product.unit,
            price=Decimal("12.50"),
            quantity_available=quantity,
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_harvest_list_item_can_reach_zero_remaining_quantity(db_session):
    group, producer_membership = await _setup_group_and_producer(db_session)
    harvest_list = await _create_harvest_list(
        db_session,
        group=group,
        producer_membership=producer_membership,
    )
    product = await _create_product(db_session)

    item = await _create_harvest_item(
        db_session,
        harvest_list=harvest_list,
        product=product,
        quantity=0,
    )

    assert item.quantity_available == 0


async def test_order_defaults_and_status_payment_consistency(db_session):
    group, producer_membership = await _setup_group_and_producer(db_session)
    harvest_list = await _create_harvest_list(
        db_session,
        group=group,
        producer_membership=producer_membership,
    )
    consumer_membership = await _setup_consumer_membership(db_session, group=group)

    pending = await _create_order(
        db_session,
        harvest_list=harvest_list,
        consumer_membership=consumer_membership,
    )
    paid = await _create_order(
        db_session,
        harvest_list=harvest_list,
        consumer_membership=consumer_membership,
        status="paid",
        payment_status="paid",
    )

    assert pending.status == "pending_payment"
    assert pending.payment_status == "unpaid"
    assert pending.created_at is not None
    assert paid.status == "paid"
    assert paid.payment_status == "paid"


@pytest.mark.parametrize(
    ("status", "payment_status"),
    [
        ("paid", "unpaid"),
        ("pending_payment", "paid"),
        ("cancelled", "paid"),
        ("archived", "unpaid"),
    ],
)
async def test_order_rejects_inconsistent_status_and_payment(
    db_session,
    status: str,
    payment_status: str,
):
    group, producer_membership = await _setup_group_and_producer(db_session)
    harvest_list = await _create_harvest_list(
        db_session,
        group=group,
        producer_membership=producer_membership,
    )
    consumer_membership = await _setup_consumer_membership(db_session, group=group)

    db_session.add(
        Order(
            harvest_list_id=harvest_list.id,
            consumer_membership_id=consumer_membership.id,
            status=status,
            payment_status=payment_status,
            total_amount=Decimal("25.00"),
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


async def test_order_item_snapshot_and_positive_quantity(db_session):
    group, producer_membership = await _setup_group_and_producer(db_session)
    harvest_list = await _create_harvest_list(
        db_session,
        group=group,
        producer_membership=producer_membership,
    )
    product = await _create_product(db_session)
    harvest_item = await _create_harvest_item(
        db_session,
        harvest_list=harvest_list,
        product=product,
    )
    consumer_membership = await _setup_consumer_membership(db_session, group=group)
    order = await _create_order(
        db_session,
        harvest_list=harvest_list,
        consumer_membership=consumer_membership,
    )

    order_item = await _create_order_item(
        db_session,
        order=order,
        harvest_item=harvest_item,
        product_name=product.name,
    )

    assert order_item.product_name == "Domates"
    assert order_item.unit == "kg"
    assert order_item.quantity == 2
    assert order_item.unit_price == Decimal("12.50")
    assert order_item.line_total == Decimal("25.00")

    db_session.add(
        OrderItem(
            order_id=order.id,
            harvest_list_item_id=harvest_item.id,
            product_name=product.name,
            unit=product.unit,
            quantity=0,
            unit_price=harvest_item.price,
            line_total=Decimal("0.00"),
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()
