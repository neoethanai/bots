from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from models import Customer
from typing import Optional


async def get_customer_by_phone(db: AsyncSession, phone: str) -> Optional[dict]:
    normalized = _normalize_phone(phone)
    result = await db.execute(select(Customer).where(Customer.mobile_number == normalized))
    row = result.scalar_one_or_none()
    return _to_dict(row) if row else None


async def create_customer(db: AsyncSession, phone: str, data: dict) -> dict:
    customer = Customer(
        mobile_number=_normalize_phone(phone),
        customer_name=data.get("name", "Guest"),
        city=data.get("city", ""),
    )
    db.add(customer)
    await db.commit()
    await db.refresh(customer)
    return _to_dict(customer)


async def update_customer_name(db: AsyncSession, customer_id: int, name: str):
    await db.execute(update(Customer).where(Customer.customer_id == customer_id).values(customer_name=name))
    await db.commit()


async def update_last_message_at(db: AsyncSession, customer_id: int):
    await db.execute(
        update(Customer).where(Customer.customer_id == customer_id).values(last_message_at=__import__("datetime").datetime.utcnow())
    )
    await db.commit()


async def get_all_customers(db: AsyncSession):
    result = await db.execute(select(Customer).where(Customer.unsubscribed == 0).order_by(Customer.customer_name))
    return [_to_dict(r) for r in result.scalars().all()]


def _normalize_phone(phone: str) -> str:
    phone = phone.strip().replace("+", "").replace(" ", "").replace("-", "")
    if phone.startswith("91") and len(phone) == 12:
        return phone[2:]
    if phone.startswith("0") and len(phone) == 11:
        return phone[1:]
    return phone


def format_phone_for_whatsapp(phone: str) -> str:
    phone = phone.strip().replace("+", "").replace(" ", "").replace("-", "")
    if not phone.startswith("91"):
        phone = "91" + phone
    return phone


def _to_dict(obj) -> dict:
    if not obj:
        return {}
    return {c.key: getattr(obj, c.key) for c in obj.__table__.columns}
