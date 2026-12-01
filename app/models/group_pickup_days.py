from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, SmallInteger
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class GroupPickupDay(Base):
    __tablename__ = "group_pickup_days"
    __table_args__ = (
        CheckConstraint("weekday BETWEEN 1 AND 7", name="ck_group_pickup_days_weekday"),
    )

    group_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("groups.id"),
        primary_key=True,
    )
    # ISO weekday numbering: Monday is 1 and Sunday is 7.
    weekday: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
