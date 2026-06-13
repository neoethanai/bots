from datetime import datetime
from sqlalchemy import (
    Column, Integer, String, Text, TIMESTAMP, Float, Boolean, JSON,
    UniqueConstraint, Index
)
from database import Base


class Customer(Base):
    __tablename__ = "customer"
    __table_args__ = (
        Index("idx_customer_phone", "mobile_number"),
    )

    customer_id = Column(Integer, primary_key=True, autoincrement=True)
    mobile_number = Column(String(15), nullable=False, unique=True)
    customer_name = Column(String(255), nullable=False, default="Guest")
    city = Column(String(100))
    created_dt = Column(TIMESTAMP, default=datetime.utcnow)
    last_message_at = Column(TIMESTAMP, nullable=True)
    unsubscribed = Column(Integer, default=0, nullable=False)


class MenuCategory(Base):
    __tablename__ = "menu_category"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False, unique=True)
    description = Column(String(255))
    sort_order = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    created_dt = Column(TIMESTAMP, default=datetime.utcnow)


class MenuItem(Base):
    __tablename__ = "menu_item"
    __table_args__ = (
        Index("idx_menu_category", "category_id"),
        Index("idx_menu_available", "is_available"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    category_id = Column(Integer, nullable=False)
    name = Column(String(200), nullable=False)
    description = Column(String(500))
    price = Column(Float, nullable=False, default=0.0)
    is_available = Column(Boolean, default=True)
    sort_order = Column(Integer, default=0)
    created_dt = Column(TIMESTAMP, default=datetime.utcnow)


class Order(Base):
    __tablename__ = "order"
    __table_args__ = (
        Index("idx_order_number", "order_number"),
        Index("idx_order_customer", "customer_id"),
        Index("idx_order_status", "status"),
        Index("idx_order_created", "created_dt"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    order_number = Column(String(30), unique=True, nullable=False)
    customer_id = Column(Integer, nullable=False)
    customer_name = Column(String(255), nullable=False)
    phone = Column(String(15), nullable=False)
    items_json = Column(JSON, nullable=False)
    total_amount = Column(Float, nullable=False, default=0.0)
    status = Column(String(30), default="PLACED")
    payment_status = Column(String(20), default="PENDING")
    payment_method = Column(String(30), default="CASH")
    notes = Column(String(500))
    created_dt = Column(TIMESTAMP, default=datetime.utcnow)
    updated_dt = Column(TIMESTAMP, default=datetime.utcnow, onupdate=datetime.utcnow)


class OrderItem(Base):
    __tablename__ = "order_item"
    __table_args__ = (
        Index("idx_oi_order", "order_id"),
        Index("idx_oi_menu", "menu_item_id"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(Integer, nullable=False)
    menu_item_id = Column(Integer, nullable=False)
    item_name = Column(String(200), nullable=False)
    quantity = Column(Integer, nullable=False, default=1)
    unit_price = Column(Float, nullable=False)
    subtotal = Column(Float, nullable=False)
    created_dt = Column(TIMESTAMP, default=datetime.utcnow)


class DailyAnalytics(Base):
    __tablename__ = "daily_analytics"
    __table_args__ = (
        Index("idx_analytics_date_period", "analytics_date", "period"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    analytics_date = Column(String(10), nullable=False)
    period = Column(String(20), nullable=False)
    menu_item_id = Column(Integer, nullable=False)
    item_name = Column(String(200), nullable=False)
    category_name = Column(String(100))
    total_qty_sold = Column(Integer, default=0)
    total_revenue = Column(Float, default=0.0)
    order_count = Column(Integer, default=0)
    rank_in_period = Column(Integer, default=0)
    created_dt = Column(TIMESTAMP, default=datetime.utcnow)


class ContactLog(Base):
    __tablename__ = "contact_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    phone = Column(String(15), nullable=False)
    name = Column(String(255), nullable=True)
    first_contacted_at = Column(TIMESTAMP, default=datetime.utcnow)
    last_contacted_at = Column(TIMESTAMP, default=datetime.utcnow, onupdate=datetime.utcnow)
