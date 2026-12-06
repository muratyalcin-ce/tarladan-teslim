from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Numeric,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Order(Base):
    __tablename__ = "orders"

    __table_args__ = (
        CheckConstraint(
            "(status IN ('pending_payment', 'cancelled') AND payment_status = 'unpaid') OR "
            "(status IN ('paid', 'ready_for_pickup', 'picked_up') AND payment_status = 'paid')",
            name="ck_orders_status_payment",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    harvest_list_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("harvest_lists.id"),
        nullable=False,
    )
    consumer_membership_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("memberships.id"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        server_default="pending_payment",
    )
    # Store the result of the simulated payment.
    payment_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        server_default="unpaid",
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pickup_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    picked_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
