from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, SmallInteger
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.groups import Group


class GroupPickupDay(Base):
    __tablename__ = "group_pickup_days"
    __table_args__ = (
        CheckConstraint(
            "weekday BETWEEN 1 AND 7",
            name="ck_group_pickup_days_weekday_range",
        ),
    )

    group_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("groups.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # ISO weekday numbering: Monday is 1 and Sunday is 7.
    weekday: Mapped[int] = mapped_column(SmallInteger, primary_key=True)

    group: Mapped["Group"] = relationship(back_populates="pickup_days")
