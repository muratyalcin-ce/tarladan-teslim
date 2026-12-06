from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class HarvestListItem(Base):
    __tablename__ = "harvest_list_items"

    __table_args__ = (
        UniqueConstraint(
            "harvest_list_id",
            "product_id",
            name="uq_harvest_list_items_list_product",
        ),
        # Remaining stock can reach zero after sales.
        CheckConstraint(
            "quantity_available BETWEEN 0 AND 100000",
            name="ck_harvest_list_items_quantity_range",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    harvest_list_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("harvest_lists.id"),
        nullable=False,
    )
    product_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("catalog_products.id"),
        nullable=False,
    )
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    quantity_available: Mapped[int] = mapped_column(Integer, nullable=False)
