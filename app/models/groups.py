from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.group_pickup_days import GroupPickupDay


class Group(Base):
    __tablename__ = "groups"
    __table_args__ = (
        CheckConstraint(
            "pickup_window_days BETWEEN 1 AND 7",
            name="ck_groups_pickup_window_days_range",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    pickup_point: Mapped[str] = mapped_column(Text, nullable=False)
    pickup_window_days: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        server_default=text("7"),
    )
    invite_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_by_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    pickup_days: Mapped[list["GroupPickupDay"]] = relationship(
        back_populates="group",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="GroupPickupDay.weekday",
    )
