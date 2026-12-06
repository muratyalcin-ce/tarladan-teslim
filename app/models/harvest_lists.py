from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class HarvestList(Base):
    __tablename__ = "harvest_lists"

    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'published')",
            name="ck_harvest_lists_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    group_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("groups.id"),
        nullable=False,
    )
    # A user can have different roles in different groups.
    producer_membership_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("memberships.id"),
        nullable=False,
    )
    order_deadline: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    # Producers can add items to a draft before publishing it.
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="draft",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
