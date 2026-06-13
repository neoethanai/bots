from datetime import datetime
from sqlalchemy import select, update, func, and_
from sqlalchemy.ext.asyncio import AsyncSession
from models import Order, OrderItem


async def create_order(db: AsyncSession, data: dict) -> dict:
    from models import Order as OrderModel
    order = OrderModel(
        order_number=data["order_number"],
        customer_id=data["customer_id"],
        customer_name=data["customer_name"],
        phone=data["phone"],
        items_json=data["items_json"],
        total_amount=data["total_amount"],
        status="PLACED",
        payment_status=data.get("payment_status", "PENDING"),
        payment_method=data.get("payment_method", "CASH"),
        notes=data.get("notes", ""),
    )
    db.add(order)
    await db.flush()
    await db.refresh(order)

    for item in data["items_json"]:
        oi = OrderItem(
            order_id=order.id,
            menu_item_id=item["menu_item_id"],
            item_name=item["item_name"],
            quantity=item["quantity"],
            unit_price=item["unit_price"],
            subtotal=item["quantity"] * item["unit_price"],
        )
        db.add(oi)
    await db.commit()
    await db.refresh(order)
    return _to_dict(order)


async def get_order_by_number(db: AsyncSession, order_no: str):
    result = await db.execute(select(Order).where(Order.order_number == order_no.upper()))
    return _to_dict(result.scalar_one_or_none())


async def get_order_by_id(db: AsyncSession, order_id: int):
    result = await db.execute(select(Order).where(Order.id == order_id))
    return _to_dict(result.scalar_one_or_none())


async def get_orders(db: AsyncSession, status_filter: str = None, limit: int = 50):
    q = select(Order).order_by(Order.created_dt.desc())
    if status_filter:
        q = q.where(Order.status == status_filter.upper())
    q = q.limit(limit)
    result = await db.execute(q)
    return [_to_dict(r) for r in result.scalars().all()]


async def update_order_status(db: AsyncSession, order_id: int, status: str):
    await db.execute(
        update(Order).where(Order.id == order_id).values(status=status, updated_dt=datetime.utcnow())
    )
    await db.commit()


async def update_payment_status(db: AsyncSession, order_id: int, payment_status: str, method: str = None):
    vals = {"payment_status": payment_status, "updated_dt": datetime.utcnow()}
    if method:
        vals["payment_method"] = method
    await db.execute(update(Order).where(Order.id == order_id).values(**vals))
    await db.commit()


async def get_order_items(db: AsyncSession, order_id: int):
    result = await db.execute(select(OrderItem).where(OrderItem.order_id == order_id))
    return [_to_dict(r) for r in result.scalars().all()]


async def get_orders_by_phone(db: AsyncSession, phone: str):
    result = await db.execute(
        select(Order).where(Order.phone == phone).order_by(Order.created_dt.desc()).limit(10)
    )
    return [_to_dict(r) for r in result.scalars().all()]


async def get_today_stats(db: AsyncSession):
    today = datetime.utcnow().strftime("%Y-%m-%d")
    result = await db.execute(
        select(
            func.count(Order.id).label("total_orders"),
            func.coalesce(func.sum(Order.total_amount), 0).label("total_revenue"),
        ).where(func.date(Order.created_dt) == today)
    )
    row = result.one()
    pending = await db.execute(
        select(func.count(Order.id)).where(
            func.date(Order.created_dt) == today,
            Order.status.in_(["PLACED", "CONFIRMED", "PREPARING"]),
        )
    )
    return {
        "total_orders": row.total_orders,
        "total_revenue": float(row.total_revenue),
        "pending_orders": pending.scalar() or 0,
    }


async def generate_order_number(db: AsyncSession) -> str:
    today = datetime.utcnow().strftime("%Y%m%d")
    result = await db.execute(
        select(func.count(Order.id)).where(Order.order_number.like(f"ORD-JS-{today}-%"))
    )
    count = (result.scalar() or 0) + 1
    return f"ORD-JS-{today}-{count:03d}"


def _to_dict(obj) -> dict:
    if not obj:
        return {}
    return {c.key: getattr(obj, c.key) for c in obj.__table__.columns}
