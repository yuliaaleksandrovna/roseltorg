from sqlalchemy import Column, DateTime, Integer, Text
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Procurement(Base):
    __tablename__ = "procurement"

    id = Column(Integer, primary_key=True)

    platform_brief = Column(Text)
    publish_date = Column(DateTime)
    platform_number = Column(Text)

    lot_number = Column(Integer)
    pn_lot = Column(Text)

    procedure_name = Column(Text)
    lot_subject = Column(Text)

    unit_name = Column(Text)
    unit_okpd_code = Column(Text)

    tags = Column(Text)
