"""
Pre-seed the database with demo data for the Juice & Snacks Bot.
Run: python seed_data.py
"""
import asyncio, json, random
from datetime import datetime, timedelta
from database import init_db, create_tables, db_session
from models import MenuCategory, MenuItem, Order, OrderItem, Customer, DailyAnalytics
from services.order import generate_order_number


async def seed():
    await init_db()
    await create_tables()

    async with db_session() as db:
        existing = await db.execute(__import__("sqlalchemy").select(MenuCategory))
        if existing.scalars().first():
            print("Database already seeded. Skipping.")
            return

        # --- Categories ---
        cats = [
            MenuCategory(id=1, name="Juices", description="Fresh fruit juices & shakes", sort_order=1),
            MenuCategory(id=2, name="Snacks", description="Tasty snacks & bites", sort_order=2),
            MenuCategory(id=3, name="Combos", description="Juice + Snack combos at great prices", sort_order=3),
        ]
        db.add_all(cats)
        await db.flush()

        # --- Menu Items ---
        items = [
            # Juices (category_id=1)
            MenuItem(category_id=1, name="Mango Shake", description="Fresh mango blended with milk", price=80),
            MenuItem(category_id=1, name="Banana Shake", description="Creamy banana milkshake", price=70),
            MenuItem(category_id=1, name="Strawberry Shake", description="Fresh strawberry milkshake", price=90),
            MenuItem(category_id=1, name="Watermelon Juice", description="Chilled fresh watermelon juice", price=50),
            MenuItem(category_id=1, name="Lemon Mint Cooler", description="Refreshing lemon mint drink", price=60),
            MenuItem(category_id=1, name="Orange Juice", description="Fresh squeezed orange juice", price=70),
            MenuItem(category_id=1, name="Mixed Fruit Punch", description="Seasonal mixed fruit juice", price=85),
            # Snacks (category_id=2)
            MenuItem(category_id=2, name="Veg Sandwich", description="Grilled veg sandwich", price=60),
            MenuItem(category_id=2, name="Paneer Wrap", description="Spicy paneer wrap", price=80),
            MenuItem(category_id=2, name="French Fries", description="Crispy golden fries", price=50),
            MenuItem(category_id=2, name="Spring Roll", description="Veg spring roll (4 pcs)", price=70),
            MenuItem(category_id=2, name="Samosa (2 pcs)", description="Crispy potato samosa", price=40),
            MenuItem(category_id=2, name="Chicken Roll", description="Spicy chicken wrap", price=90),
            MenuItem(category_id=2, name="Nachos with Cheese", description="Crispy nachos with cheese dip", price=80),
            # Combos (category_id=3)
            MenuItem(category_id=3, name="Mango Shake + Veg Sandwich", description="Refreshing combo", price=130),
            MenuItem(category_id=3, name="Banana Shake + Fries", description="Perfect snack combo", price=110),
            MenuItem(category_id=3, name="Lemon Mint + Spring Roll", description="Light & tasty combo", price=120),
            MenuItem(category_id=3, name="Orange Juice + Samosa", description="Classic combo", price=100),
        ]
        db.add_all(items)
        await db.flush()

        # --- Demo Customers ---
        customers_data = [
            ("9876543210", "Parag Shah", "Ahmedabad"),
            ("9876543211", "Priya Patel", "Mumbai"),
            ("9876543212", "Rahul Sharma", "Delhi"),
            ("9876543213", "Anita Desai", "Ahmedabad"),
            ("9876543214", "Vikram Singh", "Vadodara"),
            ("9876543215", "Neha Gupta", "Surat"),
        ]
        customers = []
        for phone, name, city in customers_data:
            c = Customer(mobile_number=phone, customer_name=name, city=city)
            db.add(c)
            customers.append(c)
        await db.flush()

        # --- Demo Orders with different time periods ---
        now = datetime.utcnow()
        today_str = now.strftime("%Y-%m-%d")

        order_configs = [
            # (customer_idx, items_list, hour, minute, status, payment)
            (0, [(1, 2), (7, 1)], 8, 15, "DELIVERED", "PAID"),
            (1, [(3, 1), (8, 2)], 9, 30, "DELIVERED", "PAID"),
            (2, [(4, 3)], 10, 0, "DELIVERED", "PAID"),
            (3, [(5, 2), (11, 1)], 11, 15, "DELIVERED", "PAID"),
            (4, [(1, 1)], 11, 45, "DELIVERED", "PAID"),
            (0, [(2, 2), (9, 1)], 13, 0, "DELIVERED", "PAID"),
            (5, [(6, 1), (12, 1)], 14, 30, "DELIVERED", "PAID"),
            (1, [(4, 2)], 15, 0, "DELIVERED", "PAID"),
            (2, [(1, 1), (7, 1), (8, 1)], 16, 15, "DELIVERED", "PAID"),
            (3, [(3, 2)], 16, 45, "DELIVERED", "PAID"),
            (4, [(5, 1), (10, 2)], 18, 0, "DELIVERED", "PAID"),
            (0, [(13, 1)], 18, 30, "DELIVERED", "PAID"),
            (5, [(14, 1)], 19, 15, "DELIVERED", "PAID"),
            (1, [(15, 1)], 20, 0, "DELIVERED", "PAID"),
            (2, [(1, 3), (9, 2)], 20, 45, "DELIVERED", "PAID"),
            (3, [(4, 1)], 21, 0, "DELIVERED", "PAID"),
            (0, [(2, 1), (8, 1)], 10, 30, "CONFIRMED", "PAID"),
            (4, [(6, 1)], 12, 0, "PREPARING", "PENDING"),
            (5, [(7, 2)], 14, 0, "PLACED", "PENDING"),
        ]

        for cfg in order_configs:
            cust_idx, item_list, hour, minute, status, payment = cfg
            cust = customers[cust_idx]
            order_dt = now.replace(hour=hour, minute=minute, second=0, microsecond=0)

            items_json = []
            total = 0
            for item_idx, qty in item_list:
                item = items[item_idx - 1]
                items_json.append({
                    "menu_item_id": item.id, "item_name": item.name,
                    "quantity": qty, "unit_price": item.price,
                })
                total += item.price * qty

            order_no = f"ORD-JS-{now.strftime('%Y%m%d')}-{order_configs.index(cfg) + 1:03d}"
            order = Order(
                order_number=order_no,
                customer_id=cust.customer_id,
                customer_name=cust.customer_name,
                phone=cust.mobile_number,
                items_json=items_json,
                total_amount=total,
                status=status,
                payment_status=payment,
                payment_method="ONLINE" if payment == "PAID" else "CASH",
                created_dt=order_dt,
                updated_dt=now,
            )
            db.add(order)
            await db.flush()

            for it in items_json:
                oi = OrderItem(
                    order_id=order.id, menu_item_id=it["menu_item_id"],
                    item_name=it["item_name"], quantity=it["quantity"],
                    unit_price=it["unit_price"],
                    subtotal=it["quantity"] * it["unit_price"],
                    created_dt=order_dt,
                )
                db.add(oi)

        await db.commit()

        # --- Pre-compute analytics ---
        from services.analytics import compute_analytics
        await compute_analytics(db, today_str)

        print(f"Seeded: {len(cats)} categories, {len(items)} items, {len(customers)} customers, {len(order_configs)} orders")
        print(f"Analytics computed for {today_str}")


if __name__ == "__main__":
    asyncio.run(seed())
