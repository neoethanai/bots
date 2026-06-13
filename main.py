import logging, json
from contextlib import asynccontextmanager
from datetime import datetime
from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, HTMLResponse

from config import get_settings
from database import init_db, create_tables, get_session, db_session
from whatsapp import send_message, send_template, send_interactive, validate_webhook, make_buttons, make_list
from worker import queue, OutgoingMessage, MessageType
from services.customer import (
    get_customer_by_phone, create_customer, update_customer_name,
    update_last_message_at, format_phone_for_whatsapp, get_all_customers,
)
from services.menu import get_categories, get_menu_items, get_menu_item, get_category_name
from services.order import (
    create_order, get_order_by_number, get_order_by_id, get_orders,
    update_order_status, update_payment_status, get_today_stats,
    generate_order_number, get_orders_by_phone,
)
from services.analytics import compute_analytics, get_analytics, get_overall_bestsellers

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("main")

session_state: dict[str, dict] = {}
_last_interactive: dict[str, float] = {}  # phone -> timestamp of last interactive click

ORDER_STATUS_FLOW = {
    "PLACED": {"label": "Placed", "color": "#0d6efb", "next": "CONFIRMED", "next_label": "Accept"},
    "CONFIRMED": {"label": "Confirmed", "color": "#6f42c1", "next": "PREPARING", "next_label": "Prepare"},
    "PREPARING": {"label": "Preparing", "color": "#fd7e14", "next": "READY", "next_label": "Ready"},
    "READY": {"label": "Ready", "color": "#198754", "next": "DELIVERED", "next_label": "Deliver"},
    "DELIVERED": {"label": "Delivered", "color": "#198754"},
    "CANCELLED": {"label": "Cancelled", "color": "#dc3545"},
}


async def send_categories(phone: str):
    cats = []
    async with db_session() as db:
        cats = await get_categories(db)
    if not cats:
        await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=phone, text="Menu is being updated. Check back soon!"))
        return
    rows = [{"id": f"cat_{c['id']}", "title": c['name'][:24]} for c in cats]
    payload = make_list("What would you like to order?\n\nReply CART to see cart, STATUS for order status, PAY to pay.", "View Menu", [{"title": "Menu Categories", "rows": rows}])
    await queue.enqueue(OutgoingMessage(type=MessageType.INTERACTIVE, to=phone, interactive_payload=payload))


async def send_menu_items(phone: str, category_id: int):
    items = []
    cat_name = ""
    async with db_session() as db:
        items = await get_menu_items(db, category_id=category_id)
        cat_name = await get_category_name(db, category_id)
    if not items:
        await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=phone, text=f"Sorry, {cat_name} is empty right now."))
        return
    def _row(i):
        return {"id": f"item_{i['id']}", "title": i["name"][:24], "description": f"Rs{i['price']:.0f}"}
    rows = [_row(i) for i in items[:10]]
    if len(items) > 10:
        for i in items[10:]:
            rows.append(_row(i))
            if len(rows) >= 20:
                break
    rows.append({"id": "nav_back_cat", "title": "⬅ Back to Categories"})
    payload = make_list(f"{cat_name} Menu:", "Select Item", [{"title": cat_name, "rows": rows}])
    await queue.enqueue(OutgoingMessage(type=MessageType.INTERACTIVE, to=phone, interactive_payload=payload))


async def show_cart(phone: str):
    state = session_state.get(phone, {})
    cart = state.get("cart", [])
    if not cart:
        return
    lines = []
    total = 0
    for item in cart:
        lines.append(f"{item['name']} x{item['qty']} = Rs{item['subtotal']:.0f}")
        total += item["subtotal"]
    text = "Your Order:\n" + "\n".join(lines) + f"\n\nTotal: Rs{total:.0f}\n\nReply MENU for main menu, CART to review, BACK to go back."
    btns = [
        ("action_add_more", "Add More"),
        ("action_place", "Place Order"),
        ("action_menu", "Main Menu"),
    ]
    payload = make_buttons(text, btns)
    await queue.enqueue(OutgoingMessage(type=MessageType.INTERACTIVE, to=phone, interactive_payload=payload))


async def place_order(phone: str):
    state = session_state.get(phone, {})
    cart = state.get("cart", [])
    name = state.get("customer_name", "")
    customer_id = state.get("customer_id", 0)
    if not cart:
        return
    total = sum(item["subtotal"] for item in cart)
    async with db_session() as db:
        order_no = await generate_order_number(db)
        items_json = [{"menu_item_id": item["menu_item_id"], "item_name": item["name"], "quantity": item["qty"], "unit_price": item["price"]} for item in cart]
        order = await create_order(db, {
            "order_number": order_no,
            "customer_id": customer_id,
            "customer_name": name,
            "phone": phone,
            "items_json": items_json,
            "total_amount": total,
            "payment_status": "PENDING",
            "payment_method": "CASH",
        })
        await compute_analytics(db, datetime.utcnow().strftime("%Y-%m-%d"))

    order_summary = "\n".join(f"{item['name']} x{item['qty']} = Rs{item['subtotal']:.0f}" for item in cart)
    msg = (
        f"Order Confirmed!\n\n"
        f"Order #{order_no}\n"
        f"{order_summary}\n"
        f"Total: Rs{total:.0f}\n\n"
        f"Status: PLACED\n"
        f"Payment: PENDING\n\n"
        f"Reply PAY to simulate payment.\n"
        f"Reply STATUS to check order status."
    )
    await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=phone, text=msg))
    session_state.pop(phone, None)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await create_tables()
    queue.register_sender(MessageType.TEXT, send_message)
    queue.register_sender(MessageType.TEMPLATE, send_template)
    queue.register_sender(MessageType.INTERACTIVE, send_interactive)
    queue.start()
    logger.info(f"Started -- {get_settings().shop_name}")
    yield
    queue.stop()


app = FastAPI(title="Juice & Snacks Bot", lifespan=lifespan)


@app.get("/")
async def root():
    s = get_settings()
    return {"status": "running", "shop": s.shop_name, "assistant": s.assistant_name}


@app.get("/webhook/whatsapp")
async def verify_webhook(request: Request):
    params = request.query_params
    if validate_webhook(params.get("hub.mode", ""), params.get("hub.verify_token", ""), get_settings().whatsapp_verify_token):
        return PlainTextResponse(params.get("hub.challenge", ""))
    return PlainTextResponse("Verification failed", status_code=403)


@app.post("/webhook/whatsapp")
async def handle_whatsapp(request: Request):
    try:
        data = await request.json()
        entry = data.get("entry", [{}])[0]
        changes = entry.get("changes", [{}])[0]
        value = changes.get("value", {})
        messages = value.get("messages", [])
        if not messages:
            return {"status": "ok"}
        for msg in messages:
            phone = msg.get("from", "")
            if msg.get("type") == "text":
                await process_message(phone, msg["text"]["body"])
            elif msg.get("type") == "interactive":
                interactive = msg.get("interactive", {})
                irep = interactive.get("button_reply") or interactive.get("list_reply", {})
                btn_id = irep.get("id", "")
                await handle_nav_click(phone, btn_id)
        return {"status": "ok"}
    except Exception as e:
        logger.error(f"Webhook error: {e}")
        return {"status": "ok"}


async def handle_nav_click(phone: str, btn_id: str):
    _last_interactive[phone] = __import__("datetime").datetime.utcnow().timestamp()
    parts = btn_id.split("_", 1)
    prefix = parts[0] if len(parts) > 0 else ""
    value = parts[1] if len(parts) > 1 else ""

    if prefix == "cat":
        session_state[phone] = {"step": "browsing", "category_id": int(value), "cart": session_state.get(phone, {}).get("cart", [])}
        await send_menu_items(phone, int(value))

    elif prefix == "item":
        item_id = int(value)
        async with db_session() as db:
            item = await get_menu_item(db, item_id)
        if not item:
            await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=phone, text="Sorry, that item is no longer available."))
            return
        state = session_state.get(phone, {})
        state["selected_item"] = item
        state["step"] = "qty"
        session_state[phone] = state
        rows = [{"id": f"qty_{i}", "title": str(i)} for i in range(1, 11)]
        payload = make_list(f"How many {item['name']} (Rs{item['price']:.0f})?\nFor more than 10, type the number.", "Select Qty", [{"title": "Quantity", "rows": rows}])
        await queue.enqueue(OutgoingMessage(type=MessageType.INTERACTIVE, to=phone, interactive_payload=payload))

    elif prefix == "qty":
        state = session_state.get(phone, {})
        item = state.get("selected_item", {})
        if not item:
            return
        if value in ("custom", "more"):
            state["awaiting_custom_qty"] = True
            session_state[phone] = state
            await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=phone, text="How many? Type a number (e.g. 3, 5, 10).\n\nReply BACK to go back."))
            return
        qty = int(value)
        await add_to_cart(phone, state, item, qty)

    elif prefix == "action":
        if value == "add_more":
            await send_categories(phone)
        elif value == "menu":
            session_state[phone] = {"step": "active", "cart": session_state.get(phone, {}).get("cart", [])}
            await send_categories(phone)
        elif value == "place":
            state = session_state.get(phone, {})
            name = state.get("customer_name", "")
            if not name or name == "Guest":
                async with db_session() as db:
                    cust = await get_customer_by_phone(db, phone)
                    if cust and cust.get("customer_name") and cust["customer_name"] != "Guest":
                        name = cust["customer_name"]
                        state["customer_name"] = name
                        session_state[phone] = state
            if not name or name == "Guest":
                state["step"] = "awaiting_name"
                session_state[phone] = state
                await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=phone, text="Please share your name for the order.\n\nReply BACK to go back."))
                return
            await place_order(phone)

    elif prefix == "nav":
        if value == "back_cat":
            await send_categories(phone)

    elif prefix == "pay":
        await process_payment(phone)

    elif prefix == "status":
        await send_order_status(phone)


async def add_to_cart(phone: str, state: dict, item: dict, qty: int):
    cart = state.get("cart", [])
    existing = None
    for c in cart:
        if c["menu_item_id"] == item["id"]:
            existing = c
            break
    if existing:
        existing["qty"] += qty
        existing["subtotal"] = existing["qty"] * existing["price"]
    else:
        cart.append({
            "menu_item_id": item["id"],
            "name": item["name"],
            "price": item["price"],
            "qty": qty,
            "subtotal": item["price"] * qty,
        })
    state["cart"] = cart
    state["step"] = "cart"
    session_state[phone] = state
    await show_cart(phone)


async def process_payment(phone: str):
    state = session_state.get(phone, {})
    order_no = state.get("pending_order_no", "")
    if not order_no:
        await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=phone, text="No pending order found. Reply HI to start."))
        return
    async with db_session() as db:
        order = await get_order_by_number(db, order_no)
        if order:
            await update_payment_status(db, order["id"], "PAID", "ONLINE")
    msg = (
        f"Payment Received!\n"
        f"Order #{order_no}: Rs{order['total_amount']:.0f} paid.\n"
        f"Your order is being prepared. We'll update you when ready!"
    )
    await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=phone, text=msg))
    session_state.pop(phone, None)
    order = await get_order_by_number(db, order_no)
    if order:
        await update_order_status(db, order["id"], "CONFIRMED")
        await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=phone,
            text=f"Order #{order_no} status: CONFIRMED. Getting fresh!"))
    async with db_session() as db:
        await compute_analytics(db, datetime.utcnow().strftime("%Y-%m-%d"))


async def send_order_status(phone: str):
    async with db_session() as db:
        orders = await get_orders_by_phone(db, phone)
    if not orders:
        await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=phone, text="No orders found. Reply HI to start ordering!"))
        return
    latest = orders[0]
    msg = (
        f"Latest Order:\n"
        f"Order #{latest['order_number']}\n"
        f"Status: {latest['status']}\n"
        f"Payment: {latest['payment_status']}\n"
        f"Total: Rs{latest['total_amount']:.0f}\n"
        f"Placed: {str(latest['created_dt'])[:19]}"
    )
    await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=phone, text=msg))


async def process_message(phone: str, message: str):
    # Dedup: WhatsApp sends both interactive + text for list taps; skip text within 2s of interactive
    from datetime import datetime as dt
    last_int = _last_interactive.get(phone, 0)
    if last_int and (dt.utcnow().timestamp() - last_int) < 2.0:
        return

    async with db_session() as db:
        customer = await get_customer_by_phone(db, phone)
        if not customer:
            customer = await create_customer(db, phone, {"name": "Guest"})
            await update_last_message_at(db, customer["customer_id"])
            session_state[phone] = {"step": "new", "customer_id": customer["customer_id"], "customer_name": "", "cart": []}
            welcome = f"Welcome to {get_settings().shop_name}! 🧃🥪\nWe have fresh juices and tasty snacks. Ready to order?"
            await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=format_phone_for_whatsapp(phone), text=welcome))
            await send_categories(format_phone_for_whatsapp(phone))
            return

        await update_last_message_at(db, customer["customer_id"])
        cid = customer["customer_id"]
        name = customer.get("customer_name", "")

        if phone not in session_state:
            session_state[phone] = {"step": "active", "customer_id": cid, "customer_name": name, "cart": []}
        state = session_state[phone]

        msg_lower = message.strip().lower()

        if msg_lower in ("back", "previous", "wapis", "piche"):
            if state.get("step") in ("qty", "awaiting_custom_qty"):
                await send_menu_items(format_phone_for_whatsapp(phone), state.get("category_id", 1))
            elif state.get("step") in ("cart", "awaiting_name"):
                await send_categories(format_phone_for_whatsapp(phone))
            else:
                await send_categories(format_phone_for_whatsapp(phone))
            return

        if msg_lower in ("menu", "main menu", "home"):
            session_state[phone] = {"step": "active", "customer_id": cid, "customer_name": name, "cart": session_state.get(phone, {}).get("cart", [])}
            await send_categories(format_phone_for_whatsapp(phone))
            return

        if msg_lower in ("order", "hi", "hello", "hey", "start", "namaste"):
            session_state[phone] = {"step": "active", "customer_id": cid, "customer_name": name, "cart": []}
            await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=format_phone_for_whatsapp(phone),
                text=f"Hey {name or 'there'}! What would you like today?"))
            await send_categories(format_phone_for_whatsapp(phone))
            return

        if msg_lower == "cart":
            await show_cart(format_phone_for_whatsapp(phone))
            return

        if msg_lower == "pay":
            await process_payment(format_phone_for_whatsapp(phone))
            return

        if msg_lower == "status":
            await send_order_status(format_phone_for_whatsapp(phone))
            return

        if msg_lower in ("unsubscribe", "stop", "quit"):
            session_state.pop(phone, None)
            await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=format_phone_for_whatsapp(phone),
                text="You have been unsubscribed. Reply HI to re-subscribe."))
            return

        # Handle category name typed as text (WhatsApp sends text + interactive for list taps)
        category_names = {"juices": 1, "snacks": 2, "combos": 3}
        if msg_lower in category_names:
            cat_id = category_names[msg_lower]
            session_state[phone] = {"step": "browsing", "category_id": cat_id, "cart": session_state.get(phone, {}).get("cart", [])}
            await send_menu_items(format_phone_for_whatsapp(phone), cat_id)
            return

        # If browsing a category, try matching text to item name or number
        if state.get("step") == "browsing":
            cat_id = state.get("category_id", 0)
            async with db_session() as db:
                items = await get_menu_items(db, category_id=cat_id)
            matched = None
            # Match by position number (1, 2, 3...)
            try:
                idx = int(msg_lower.strip())
                if 1 <= idx <= len(items):
                    matched = items[idx - 1]
            except ValueError:
                pass
            if not matched:
                for item in items:
                    if item["name"].lower().strip() == msg_lower.strip():
                        matched = item
                        break
            if not matched:
                for item in items:
                    if msg_lower.strip() in item["name"].lower():
                        matched = item
                        break
            if matched:
                state["selected_item"] = matched
                state["step"] = "qty"
                session_state[phone] = state
                rows = [{"id": f"qty_{i}", "title": str(i)} for i in range(1, 11)]
                payload = make_list(f"How many {matched['name']} (Rs{matched['price']:.0f})?\nFor more than 10, type the number.", "Select Qty", [{"title": "Quantity", "rows": rows}])
                await queue.enqueue(OutgoingMessage(type=MessageType.INTERACTIVE, to=format_phone_for_whatsapp(phone), interactive_payload=payload))
                return

        if state.get("awaiting_custom_qty"):
            try:
                qty = int(message.strip())
                if qty < 1:
                    raise ValueError
            except ValueError:
                await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=format_phone_for_whatsapp(phone),
                    text="Please type a number like 5 or 10."))
                return
            state["awaiting_custom_qty"] = False
            item = state.get("selected_item", {})
            if item:
                await add_to_cart(format_phone_for_whatsapp(phone), state, item, qty)
            return

        if state.get("step") == "qty":
            try:
                qty = int(message.strip())
                if qty < 1:
                    raise ValueError
            except ValueError:
                await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=format_phone_for_whatsapp(phone),
                    text="Please type a number (1, 2, 3, etc.). Reply BACK to go back."))
                return
            item = state.get("selected_item", {})
            if item:
                await add_to_cart(format_phone_for_whatsapp(phone), state, item, qty)
            return

        if state.get("step") == "awaiting_name":
            name = message.strip().title()
            state["customer_name"] = name
            session_state[phone] = state
            async with db_session() as db:
                await update_customer_name(db, cid, name)
            await place_order(format_phone_for_whatsapp(phone))
            return

        state["step"] = "active"
        session_state[phone] = state
        btns = [("action_menu", "View Menu"), ("action_status", "My Orders")]
        payload = make_buttons("I can help you order juices & snacks!\n\nReply MENU anytime to see options.", btns)
        await queue.enqueue(OutgoingMessage(type=MessageType.INTERACTIVE, to=format_phone_for_whatsapp(phone), interactive_payload=payload))


@app.get("/menu")
async def get_menu_api(key: str = ""):
    if key != get_settings().api_view_key:
        return {"error": "Unauthorized"}
    async with db_session() as db:
        cats = await get_categories(db)
        result = []
        for c in cats:
            items = await get_menu_items(db, category_id=c["id"])
            result.append({"category": c["name"], "items": items})
    return {"menu": result}


@app.get("/orders")
async def get_orders_api(key: str = "", status: str = ""):
    if key != get_settings().api_view_key:
        return {"error": "Unauthorized"}
    async with db_session() as db:
        orders = await get_orders(db, status_filter=status)
        enriched = []
        for o in orders:
            o["items"] = json.loads(o.get("items_json", "[]")) if isinstance(o.get("items_json"), str) else o.get("items_json", [])
            enriched.append(o)
    return {"orders": enriched}


@app.post("/orders/{order_id}/status")
async def update_order_status_api(order_id: int, request: Request, key: str = ""):
    if key != get_settings().api_view_key:
        return {"error": "Unauthorized"}
    body = await request.json()
    status = body.get("status", "")
    if status not in ORDER_STATUS_FLOW:
        return {"error": f"Invalid status. Valid: {', '.join(ORDER_STATUS_FLOW.keys())}"}
    async with db_session() as db:
        order = await get_order_by_id(db, order_id)
        if not order:
            return {"error": "Order not found"}
        await update_order_status(db, order_id, status)

        phone = format_phone_for_whatsapp(order.get("phone", ""))
        status_emoji = {"PLACED": "📋", "CONFIRMED": "✅", "PREPARING": "👨‍🍳", "READY": "🥡", "DELIVERED": "🎉", "CANCELLED": "❌"}
        emoji = status_emoji.get(status, "📋")
        msg = f"{emoji} Order #{order['order_number']} status: {ORDER_STATUS_FLOW[status]['label']}!"
        if status == "CONFIRMED":
            msg += " We're getting your order ready!"
        elif status == "PREPARING":
            msg += " Your order is being prepared."
        elif status == "READY":
            msg += " Your order is ready for pickup/delivery!"
        elif status == "DELIVERED":
            msg += " Enjoy your order! 🙏"
        if phone:
            async with db_session() as db:
                cust = await get_customer_by_phone(db, order.get("phone", ""))
                if cust:
                    from datetime import datetime, timedelta
                    last = cust.get("last_message_at")
                    within_24h = False
                    if last:
                        if isinstance(last, str):
                            try:
                                last_ts = datetime.strptime(last[:19], "%Y-%m-%d %H:%M:%S")
                            except:
                                last_ts = None
                        else:
                            last_ts = last
                        if last_ts and (datetime.utcnow() - last_ts).total_seconds() < 86400:
                            within_24h = True
                    if within_24h:
                        await queue.enqueue(OutgoingMessage(type=MessageType.TEXT, to=phone, text=msg))
        await compute_analytics(db, datetime.utcnow().strftime("%Y-%m-%d"))
    return {"message": f"Order {order_id} status updated to {status}"}


@app.post("/orders/{order_id}/payment")
async def update_payment_api(order_id: int, request: Request, key: str = ""):
    if key != get_settings().api_view_key:
        return {"error": "Unauthorized"}
    body = await request.json()
    payment_status = body.get("payment_status", "PAID")
    method = body.get("method", "CASH")
    async with db_session() as db:
        await update_payment_status(db, order_id, payment_status, method)
    return {"message": f"Payment updated to {payment_status}"}


@app.get("/analytics")
async def get_analytics_api(key: str = "", date: str = ""):
    if key != get_settings().api_view_key:
        return {"error": "Unauthorized"}
    if not date:
        date = datetime.utcnow().strftime("%Y-%m-%d")
    async with db_session() as db:
        by_period = await get_analytics(db, date)
        overall = await get_overall_bestsellers(db, date)
        stats = await get_today_stats(db)
    return {"date": date, "stats": stats, "by_period": by_period, "overall": overall}


@app.get("/dashboard")
async def dashboard(key: str = ""):
    if key != get_settings().api_view_key:
        return PlainTextResponse("Unauthorized", status_code=401)

    async with db_session() as db:
        pending = await get_orders(db, status_filter=None, limit=50)
        cats = await get_categories(db)
        stats = await get_today_stats(db)
        by_period = await get_analytics(db)
        overall = await get_overall_bestsellers(db)
        cat_map = {c["id"]: c["name"] for c in cats}
        menu_items = []
        for c in cats:
            items = await get_menu_items(db, category_id=c["id"])
            for item in items:
                item["category_name"] = c["name"]
                menu_items.append(item)

    pending_orders = [o for o in pending if o["status"] not in ("DELIVERED", "CANCELLED")]
    completed_orders = [o for o in pending if o["status"] in ("DELIVERED", "CANCELLED")][:5]

    def _order_card(o):
        si = ORDER_STATUS_FLOW.get(o["status"], {"label": o["status"], "color": "#6c757d"})
        nb = f'<button class="btn btn-sm btn-outline-primary" onclick="updateStatus({o["id"]},\'{si["next"]}\')">{si["next_label"]}</button>' if si.get("next") else ""
        cb = f'<button class="btn btn-sm btn-outline-danger" onclick="updateStatus({o["id"]},\'CANCELLED\')">Cancel</button>' if o["status"] not in ("DELIVERED", "CANCELLED") else ""
        pb = f'<button class="btn btn-sm btn-outline-success" onclick="markPaid({o["id"]})">Mark Paid</button>' if o["payment_status"] != "PAID" else ""
        items_txt = ', '.join(f"{i.get('item_name','?')} x{i.get('quantity',1)}" for i in (json.loads(o.get('items_json','[]')) if isinstance(o.get('items_json'), str) else (o.get('items_json') or [])))
        return f"""<div class="order-card" data-status="{o['status']}">
            <div class="order-header">
                <span class="order-number">#{o['order_number']}</span>
                <span class="order-time">{str(o.get('created_dt',''))[11:19]}</span>
                <span class="badge" style="background:{si['color']}">{si['label']}</span>
                <span class="badge {'bg-success' if o['payment_status']=='PAID' else 'bg-warning text-dark'}">{o['payment_status']}</span>
            </div>
            <div class="order-body">
                <div class="order-customer"><strong>{o['customer_name']}</strong> - {o['phone']}</div>
                <div class="order-items">{items_txt}</div>
                <div class="order-total">Rs{o['total_amount']:.0f}</div>
            </div>
            <div class="order-actions">{nb} {cb} {pb}</div>
        </div>"""

    pending_cards = "\n".join(_order_card(o) for o in pending_orders[:30])
    completed_cards = "\n".join(_order_card(o) for o in completed_orders)

    def _analytics_table(title, period_data):
        if not period_data:
            return f"<h4>{title}</h4><p class='text-muted'>No data yet.</p>"
        rows = "".join(f"<tr><td>{i['rank_in_period']}</td><td>{i['item_name']}</td><td>{i.get('category_name','')}</td><td>{i['total_qty_sold']}</td><td>Rs{i['total_revenue']:.0f}</td></tr>" for i in period_data[:5])
        return f"<h4>{title}</h4><table class='table'><thead><tr><th>#</th><th>Item</th><th>Cat</th><th>Qty</th><th>Rev</th></tr></thead><tbody>{rows}</tbody></table>"

    overall_rows = ""
    if overall:
        overall_rows = "".join(f"<tr><td>{i+1}</td><td>{r['item_name']}</td><td>{r['total_qty_sold']}</td><td>Rs{r['total_revenue']:.0f}</td></tr>" for i, r in enumerate(overall[:5]))

    html = f"""<!DOCTYPE html>
<html><head><title>{get_settings().shop_name} -- Dashboard</title>
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:-apple-system,sans-serif;background:#f0f2f5;color:#333;}}
.header{{background:linear-gradient(135deg,#667eea,#764ba2);color:#fff;padding:14px 18px;}}
.header h1{{font-size:20px;}} .header p{{font-size:12px;opacity:.9;}}
.container{{max-width:1200px;margin:0 auto;padding:12px;}}
.summary{{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin-bottom:14px;}}
.card{{background:#fff;border-radius:10px;padding:12px 14px;box-shadow:0 1px 4px rgba(0,0,0,.06);}}
.card h3{{font-size:24px;font-weight:700;}} .card p{{font-size:11px;color:#888;text-transform:uppercase;}}
.tabs{{display:flex;gap:3px;margin-bottom:12px;overflow-x:auto;flex-wrap:wrap;}}
.tab{{padding:6px 14px;border-radius:16px;font-size:12px;border:none;cursor:pointer;background:#e8ecf1;color:#555;}}
.tab.active{{background:#667eea;color:#fff;}}
.orders-grid{{display:grid;gap:10px;}}
.order-card{{background:#fff;border-radius:10px;padding:12px;box-shadow:0 1px 4px rgba(0,0,0,.06);}}
.order-header{{display:flex;align-items:center;gap:6px;margin-bottom:6px;flex-wrap:wrap;}}
.order-number{{font-weight:700;font-size:14px;}}
.order-time{{color:#999;font-size:11px;}}
.order-body{{margin-bottom:6px;}}
.order-customer{{margin-bottom:2px;font-size:13px;}}
.order-items{{color:#666;font-size:12px;}} .order-total{{font-weight:600;font-size:14px;color:#198754;}}
.order-actions{{display:flex;gap:4px;flex-wrap:wrap;}}
.btn{{padding:5px 12px;border:none;border-radius:5px;cursor:pointer;font-size:11px;font-weight:500;}}
.btn-sm{{padding:3px 8px;font-size:10px;}}
.btn-outline-primary{{border:1px solid #667eea;color:#667eea;background:transparent;}}
.btn-outline-danger{{border:1px solid #dc3545;color:#dc3545;background:transparent;}}
.btn-outline-success{{border:1px solid #198754;color:#198754;background:transparent;}}
.badge{{display:inline-block;padding:2px 7px;border-radius:8px;font-size:10px;font-weight:500;color:#fff;}}
.bg-success{{background:#198754;}} .bg-warning{{background:#ffc107;color:#333;}}
.section-title{{font-size:15px;font-weight:600;margin:16px 0 8px;}}
.grid-2{{display:grid;grid-template-columns:1fr 1fr;gap:14px;}}
@media(max-width:768px){{.grid-2{{grid-template-columns:1fr;}}}}
.table{{width:100%;border-collapse:collapse;background:#fff;border-radius:8px;overflow:hidden;font-size:12px;}}
.table th{{background:#f8f9fa;text-align:left;padding:7px 10px;font-size:10px;text-transform:uppercase;color:#888;}}
.table td{{padding:7px 10px;border-bottom:1px solid #f0f0f0;}}
.notification{{position:fixed;top:16px;right:16px;padding:10px 16px;border-radius:6px;color:#fff;font-size:13px;z-index:999;display:none;}}
.notification.success{{background:#198754;}} .notification.error{{background:#dc3545;}}
</style></head><body>
<div class="header"><h1>{get_settings().shop_name}</h1><p>Real-time Dashboard — {len(pending_orders)} pending / {len(completed_orders)} recent completed</p></div>
<div class="container">

<div class="summary">
<div class="card"><h3>{stats['total_orders']}</h3><p>Today's Orders</p></div>
<div class="card"><h3>Rs{stats['total_revenue']:.0f}</h3><p>Revenue Today</p></div>
<div class="card"><h3 style="color:#dc3545">{stats['pending_orders']}</h3><p>Pending</p></div>
<div class="card"><h3>{stats['total_orders'] - stats['pending_orders']}</h3><p>Completed</p></div>
</div>

<div class="tabs">
<button class="tab active" onclick="showSection('pending')">Pending ({len(pending_orders)})</button>
<button class="tab" onclick="showSection('completed')">Completed ({len(completed_orders)})</button>
</div>

<div id="section-pending" class="orders-grid">{pending_cards if pending_cards else '<div class="empty-state" style="text-align:center;padding:30px;color:#999;">All caught up! No pending orders.</div>'}</div>
<div id="section-completed" class="orders-grid" style="display:none;">{completed_cards if completed_cards else '<div class="empty-state" style="text-align:center;padding:30px;color:#999;">No completed orders yet.</div>'}</div>

<div class="section-title">Analytics & Reports</div>
<div class="grid-2">
<div>
{_analytics_table("Morning (6-12)", by_period.get("morning", []))}
{_analytics_table("Noon (12-17)", by_period.get("noon", []))}
</div>
<div>
{_analytics_table("Evening (17-23)", by_period.get("evening", []))}
<h4 style="margin-top:12px;">Overall Best Sellers</h4>
<table class="table"><thead><tr><th>#</th><th>Item</th><th>Qty</th><th>Revenue</th></tr></thead><tbody>{overall_rows}</tbody></table>
</div>
</div>

<div class="section-title">Menu ({len(menu_items)} items)</div>
<table class="table"><thead><tr><th>Name</th><th>Cat</th><th>Price</th></tr></thead><tbody>{"".join(f'<tr><td>{i["name"]}</td><td>{i.get("category_name","")}</td><td>Rs{i["price"]:.0f}</td></tr>' for i in menu_items)}</tbody></table>
</div>

<div id="notification" class="notification"></div>
<script>
function showSection(s) {{
    document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
    event.target.classList.add('active');
    document.getElementById('section-pending').style.display = s === 'pending' ? 'grid' : 'none';
    document.getElementById('section-completed').style.display = s === 'completed' ? 'grid' : 'none';
}}
async function updateStatus(orderId, status) {{
    showNotif('Updating...', 'success');
    try {{
        const resp = await fetch(`/orders/${{orderId}}/status?key={get_settings().api_view_key}`, {{method:'POST', headers:{{'Content-Type':'application/json'}}, body: JSON.stringify({{status: status}})}});
        const data = await resp.json();
        showNotif(data.message || data.error || 'Done', data.message ? 'success' : 'error');
    }} catch(e) {{ showNotif('Network error', 'error'); }}
    setTimeout(() => location.reload(), 1200);
}}
async function markPaid(orderId) {{
    showNotif('Marking paid...', 'success');
    try {{
        const resp = await fetch(`/orders/${{orderId}}/payment?key={get_settings().api_view_key}`, {{method:'POST', headers:{{'Content-Type':'application/json'}}, body: JSON.stringify({{payment_status: 'PAID', method: 'CASH'}})}});
        const data = await resp.json();
        showNotif(data.message || 'Done', 'success');
    }} catch(e) {{ showNotif('Error', 'error'); }}
    setTimeout(() => location.reload(), 1200);
}}
function showNotif(msg, type) {{ const n = document.getElementById('notification'); n.textContent = msg; n.className = 'notification ' + type; n.style.display = 'block'; setTimeout(() => n.style.display = 'none', 3000); }}
setInterval(() => {{ fetch(`/orders?key={get_settings().api_view_key}`).then(r => r.json()).then(d => {{ if (d.orders && d.orders.length > 0) location.reload(); }}).catch(() => {{}}); }}, 10000);
</script>
</body></html>"""
    return HTMLResponse(html)
