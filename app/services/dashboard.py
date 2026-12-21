"""Read-only queries for the role-aware dashboard and group shortcuts."""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog_products import CatalogProduct
from app.models.groups import Group
from app.models.harvest_list_items import HarvestListItem
from app.models.harvest_lists import HarvestList
from app.models.memberships import Membership
from app.models.orders import Order
from app.models.users import User
from app.permissions import (
    LIST_STATUS_PUBLISHED,
    ROLE_CONSUMER,
    ROLE_MANAGER,
    ROLE_PRODUCER,
    STATUS_PENDING,
)
from app.services import harvest_lists as harvest_service
from app.services.groups import list_user_groups
from app.services.orders import pickup_expired_filters


async def list_product_summaries(
    db: AsyncSession,
    *,
    list_ids: list[int],
) -> dict[int, list[dict]]:
    """Return product rows for the given harvest lists, grouped by list id."""
    if not list_ids:
        return {}
    rows = (
        await db.execute(
            select(
                HarvestListItem.harvest_list_id,
                CatalogProduct.name,
                HarvestListItem.unit,
                HarvestListItem.price,
                HarvestListItem.quantity_available,
            )
            .join(CatalogProduct, CatalogProduct.id == HarvestListItem.product_id)
            .where(HarvestListItem.harvest_list_id.in_(list_ids))
            .order_by(HarvestListItem.harvest_list_id, HarvestListItem.id)
        )
    ).all()
    summaries: dict[int, list[dict]] = {}
    for row in rows:
        summaries.setdefault(row.harvest_list_id, []).append(
            {
                "name": row.name,
                "unit": row.unit,
                "price_label": harvest_service.format_price_tr(row.price),
                "quantity_available": row.quantity_available,
            }
        )
    return summaries


async def list_open_lists_for_groups(
    db: AsyncSession,
    *,
    group_ids: list[int],
    now: datetime | None = None,
) -> list[dict]:
    """Return open, published lists of the given groups for consumer shortcuts."""
    if not group_ids:
        return []
    now = now or harvest_service.utc_now()
    rows = (
        await db.execute(
            select(
                HarvestList.id,
                HarvestList.group_id,
                Group.name.label("group_name"),
                HarvestList.order_deadline,
                User.display_name.label("producer_name"),
            )
            .join(Group, Group.id == HarvestList.group_id)
            .join(Membership, Membership.id == HarvestList.producer_membership_id)
            .join(User, User.id == Membership.user_id)
            .where(
                HarvestList.group_id.in_(group_ids),
                HarvestList.status == LIST_STATUS_PUBLISHED,
                HarvestList.order_deadline > now,
            )
            .order_by(HarvestList.order_deadline, HarvestList.id)
        )
    ).all()
    summaries = await list_product_summaries(db, list_ids=[row.id for row in rows])
    return [
        {
            "id": row.id,
            "group_id": row.group_id,
            "group_name": row.group_name,
            "producer_name": row.producer_name,
            "deadline_label": harvest_service.format_order_deadline(row.order_deadline),
            "products": summaries.get(row.id, []),
            "product_count": len(summaries.get(row.id, [])),
        }
        for row in rows
    ]


async def list_owned_lists_for_producer(
    db: AsyncSession,
    *,
    membership_ids: list[int],
    now: datetime | None = None,
) -> list[dict]:
    """Return all harvest lists owned by the given producer memberships."""
    if not membership_ids:
        return []
    now = now or harvest_service.utc_now()
    rows = (
        await db.execute(
            select(
                HarvestList.id,
                HarvestList.group_id,
                Group.name.label("group_name"),
                HarvestList.status,
                HarvestList.order_deadline,
            )
            .join(Group, Group.id == HarvestList.group_id)
            .where(HarvestList.producer_membership_id.in_(membership_ids))
            .order_by(HarvestList.order_deadline, HarvestList.id)
        )
    ).all()
    summaries = await list_product_summaries(db, list_ids=[row.id for row in rows])
    return [
        {
            "id": row.id,
            "group_id": row.group_id,
            "group_name": row.group_name,
            "status": row.status,
            "status_label": harvest_service.get_status_label(row.status, row.order_deadline, now),
            "deadline_label": harvest_service.format_order_deadline(row.order_deadline),
            "products": summaries.get(row.id, []),
            "product_count": len(summaries.get(row.id, [])),
        }
        for row in rows
    ]


async def _managed_group_counts(
    db: AsyncSession,
    *,
    group_ids: list[int],
    now: datetime,
) -> tuple[dict[int, int], dict[int, int]]:
    if not group_ids:
        return {}, {}
    pending_rows = (
        await db.execute(
            select(Membership.group_id, func.count(Membership.id))
            .where(
                Membership.group_id.in_(group_ids),
                Membership.role == ROLE_PRODUCER,
                Membership.status == STATUS_PENDING,
            )
            .group_by(Membership.group_id)
        )
    ).all()
    uncollected_rows = (
        await db.execute(
            select(HarvestList.group_id, func.count(Order.id))
            .select_from(Order)
            .join(HarvestList, HarvestList.id == Order.harvest_list_id)
            .where(
                HarvestList.group_id.in_(group_ids),
                *pickup_expired_filters(now),
            )
            .group_by(HarvestList.group_id)
        )
    ).all()
    return (
        {group_id: count for group_id, count in pending_rows},
        {group_id: count for group_id, count in uncollected_rows},
    )


async def get_home_dashboard(db: AsyncSession, *, user_id: int) -> dict:
    """Build plain values for the logged-in home dashboard."""
    now = harvest_service.utc_now()
    groups = await list_user_groups(db, user_id=user_id)

    consumer_groups = [group for group in groups if group["role"] == ROLE_CONSUMER]
    producer_groups = [group for group in groups if group["role"] == ROLE_PRODUCER]
    manager_groups = [group for group in groups if group["role"] == ROLE_MANAGER]

    open_lists = await list_open_lists_for_groups(
        db,
        group_ids=[group["group_id"] for group in consumer_groups],
        now=now,
    )
    producer_lists = await list_owned_lists_for_producer(
        db,
        membership_ids=[group["membership_id"] for group in producer_groups],
        now=now,
    )

    pending_counts, uncollected_counts = await _managed_group_counts(
        db,
        group_ids=[group["group_id"] for group in manager_groups],
        now=now,
    )
    for group in manager_groups:
        group["pending_applications"] = pending_counts.get(group["group_id"], 0)
        group["uncollected_orders"] = uncollected_counts.get(group["group_id"], 0)

    lists_by_group: dict[int, list[dict]] = {}
    for harvest_list in producer_lists:
        lists_by_group.setdefault(harvest_list["group_id"], []).append(harvest_list)
    producer_blocks = [
        {**group, "lists": lists_by_group.get(group["group_id"], [])} for group in producer_groups
    ]

    return {
        "groups": groups,
        "consumer_groups": consumer_groups,
        "open_lists": open_lists,
        "producer_groups": producer_blocks,
        "producer_lists": producer_lists,
        "managed_groups": manager_groups,
    }
