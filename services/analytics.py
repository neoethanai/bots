from datetime import datetime
from sqlalchemy import select, func, and_, Integer
from sqlalchemy.ext.asyncio import AsyncSession
from models import DailyAnalytics, OrderItem, Order, MenuItem, MenuCategory


async def compute_analytics(db: AsyncSession, target_date: str = None):
    if not target_date:
        target_date = datetime.utcnow().strftime("%Y-%m-%d")

    def _period_from_hour(h: int) -> str:
        if 6 <= h < 12:
            return "morning"
        elif 12 <= h < 17:
            return "noon"
        else:
            return "evening"

    periods = {"morning": (6, 12), "noon": (12, 17), "evening": (17, 23)}

    for period_name, (h_start, h_end) in periods.items():
        items_data = await db.execute(
            select(
                OrderItem.menu_item_id,
                OrderItem.item_name,
                func.sum(OrderItem.quantity).label("total_qty"),
                func.sum(OrderItem.subtotal).label("total_revenue"),
                func.count(func.distinct(Order.id)).label("order_count"),
            )
            .join(Order, Order.id == OrderItem.order_id)
            .where(
                func.date(Order.created_dt) == target_date,
                func.cast(func.strftime("%H", Order.created_dt), Integer) >= h_start,
                func.cast(func.strftime("%H", Order.created_dt), Integer) < h_end,
                Order.status != "CANCELLED",
            )
            .group_by(OrderItem.menu_item_id, OrderItem.item_name)
        )
        rows = items_data.all()

        rows_sorted = sorted(rows, key=lambda r: r.total_qty or 0, reverse=True)

        for rank, row in enumerate(rows_sorted, 1):
            cat_name = await _get_category_for_item(db, row.menu_item_id)
            existing = await db.execute(
                select(DailyAnalytics).where(
                    DailyAnalytics.analytics_date == target_date,
                    DailyAnalytics.period == period_name,
                    DailyAnalytics.menu_item_id == row.menu_item_id,
                )
            )
            existing_row = existing.scalar_one_or_none()
            if existing_row:
                existing_row.total_qty_sold = row.total_qty or 0
                existing_row.total_revenue = float(row.total_revenue or 0)
                existing_row.order_count = row.order_count or 0
                existing_row.rank_in_period = rank
                existing_row.category_name = cat_name
            else:
                da = DailyAnalytics(
                    analytics_date=target_date,
                    period=period_name,
                    menu_item_id=row.menu_item_id,
                    item_name=row.item_name,
                    category_name=cat_name,
                    total_qty_sold=row.total_qty or 0,
                    total_revenue=float(row.total_revenue or 0),
                    order_count=row.order_count or 0,
                    rank_in_period=rank,
                )
                db.add(da)
        await db.commit()


async def get_analytics(db: AsyncSession, target_date: str = None):
    if not target_date:
        target_date = datetime.utcnow().strftime("%Y-%m-%d")
    result = await db.execute(
        select(DailyAnalytics)
        .where(DailyAnalytics.analytics_date == target_date)
        .order_by(DailyAnalytics.period, DailyAnalytics.rank_in_period)
    )
    rows = [_to_dict(r) for r in result.scalars().all()]
    grouped = {"morning": [], "noon": [], "evening": []}
    for r in rows:
        p = r.get("period", "")
        if p in grouped:
            grouped[p].append(r)
    return grouped


async def get_overall_bestsellers(db: AsyncSession, target_date: str = None):
    if not target_date:
        target_date = datetime.utcnow().strftime("%Y-%m-%d")
    result = await db.execute(
        select(DailyAnalytics)
        .where(DailyAnalytics.analytics_date == target_date)
        .order_by(DailyAnalytics.total_qty_sold.desc())
        .limit(10)
    )
    rows = [_to_dict(r) for r in result.scalars().all()]
    seen = {}
    for r in rows:
        key = r["menu_item_id"]
        if key not in seen:
            seen[key] = {"item_name": r["item_name"], "total_qty_sold": r["total_qty_sold"], "total_revenue": r["total_revenue"]}
        else:
            seen[key]["total_qty_sold"] += r["total_qty_sold"]
            seen[key]["total_revenue"] += r["total_revenue"]
    return sorted(seen.values(), key=lambda x: x["total_qty_sold"], reverse=True)[:10]


async def _get_category_for_item(db: AsyncSession, menu_item_id: int) -> str:
    from sqlalchemy import select
    result = await db.execute(
        select(MenuCategory.name)
        .select_from(MenuItem)
        .join(MenuCategory, MenuItem.category_id == MenuCategory.id)
        .where(MenuItem.id == menu_item_id)
    )
    return result.scalar() or ""


def _to_dict(obj) -> dict:
    if not obj:
        return {}
    return {c.key: getattr(obj, c.key) for c in obj.__table__.columns}
