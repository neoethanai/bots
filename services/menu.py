from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from models import MenuCategory, MenuItem


async def get_categories(db: AsyncSession):
    result = await db.execute(
        select(MenuCategory).where(MenuCategory.is_active == 1).order_by(MenuCategory.sort_order, MenuCategory.name)
    )
    return [_to_dict(r) for r in result.scalars().all()]


async def get_menu_items(db: AsyncSession, category_id: int = None):
    q = select(MenuItem).where(MenuItem.is_available == 1)
    if category_id:
        q = q.where(MenuItem.category_id == category_id)
    q = q.order_by(MenuItem.sort_order, MenuItem.name)
    result = await db.execute(q)
    return [_to_dict(r) for r in result.scalars().all()]


async def get_menu_item(db: AsyncSession, item_id: int):
    result = await db.execute(select(MenuItem).where(MenuItem.id == item_id, MenuItem.is_available == 1))
    return _to_dict(result.scalar_one_or_none())


async def get_category_name(db: AsyncSession, category_id: int) -> str:
    result = await db.execute(select(MenuCategory.name).where(MenuCategory.id == category_id))
    r = result.scalar_one_or_none()
    return r or ""


def _to_dict(obj) -> dict:
    if not obj:
        return {}
    return {c.key: getattr(obj, c.key) for c in obj.__table__.columns}
