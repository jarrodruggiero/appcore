"""One garden is what gets shared; everything in it is scoped to it. The
catalogue of plants is everybody's."""

from __future__ import annotations

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from appcore import Base
from appcore.shell.tables import declare


class GardenColumns:
    climate: Mapped[str] = mapped_column(String(20), default="temperate",
                                         server_default="temperate")


tables = declare("garden", tenant=GardenColumns)


class Plant(Base):
    __tablename__ = "plant"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40))
    plantings: Mapped[list[Planting]] = relationship(back_populates="plant")


class Bed(tables.Scoped, Base):
    __tablename__ = "bed"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40))


class Planting(tables.Scoped, Base):
    __tablename__ = "planting"

    id: Mapped[int] = mapped_column(primary_key=True)
    plant_id: Mapped[int] = mapped_column(ForeignKey("plant.id"))
    count: Mapped[int]
    plant: Mapped[Plant] = relationship(back_populates="plantings")


class Seedling(tables.Scoped, Base):
    """What the nursery last said was ready."""

    __tablename__ = "seedling"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40))
