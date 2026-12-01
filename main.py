
import asyncio
import os
import sqlite3
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message, CallbackQuery, PreCheckoutQuery,
    InlineKeyboardMarkup, InlineKeyboardButton,
    LabeledPrice
)

TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
ADMIN_ID = 7021717575
SUPPORT = "https://t.me/gempip"
DB_FILE = "shop.db"

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN")

bot = Bot(TOKEN)
dp = Dispatcher()
db = sqlite3.connect(DB_FILE)
db.row_factory = sqlite3.Row


def init_db():
    db.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            price INTEGER NOT NULL,
            stock INTEGER NOT NULL DEFAULT 0,
            active INTEGER NOT NULL DEFAULT 1
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            product_name TEXT NOT NULL,
            price INTEGER NOT NULL,
            status TEXT NOT NULL,
            charge_id TEXT UNIQUE,
            created_at TEXT NOT NULL
        )
    """)
    db.commit()

    # Демонстрационные товары для первого запуска
    count = db.execute(
        "SELECT COUNT(*) FROM products"
    ).fetchone()[0]
    if count == 0:
        db.executemany("""
            INSERT INTO products(name, description, price, stock)
            VALUES (?, ?, ?, ?)
        """, [
            ("Чехол для телефона", "Защитный чехол", 50, 10),
            ("Брелок", "Аксессуар", 30, 15),
            ("Набор наклеек", "Декоративный набор", 20, 25),
        ])
        db.commit()


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def home_kb(user_id):
    rows = [
        [InlineKeyboardButton(
            text="🛍 Каталог", callback_data="catalog"
        )],
        [InlineKeyboardButton(
            text="👤 Мои заказы", callback_data="orders"
        )],
        [InlineKeyboardButton(
            text="💬 Поддержка", url=SUPPORT
        )],
    ]
    if user_id == ADMIN_ID:
        rows.append([InlineKeyboardButton(
            text="⚙️ Админ-панель", callback_data="admin"
        )])
    return kb(rows)


def back_kb(target="catalog"):
    return kb([[
        InlineKeyboardButton(
            text="⬅️ Назад", callback_data=target
        )
    ]])


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "✨ NUMBER SHOP\n\nДобро пожаловать!\nВыбери раздел:",
        reply_markup=home_kb(message.from_user.id)
    )


@dp.callback_query(F.data == "home")
async def home(call: CallbackQuery):
    await call.message.edit_text(
        "✨ NUMBER SHOP\n\nВыбери раздел:",
        reply_markup=home_kb(call.from_user.id)
    )
    await call.answer()


@dp.callback_query(F.data == "catalog")
async def catalog(call: CallbackQuery):
    products = db.execute("""
        SELECT * FROM products
        WHERE active = 1 ORDER BY id DESC
    """).fetchall()

    rows = []
    for p in products:
        rows.append([InlineKeyboardButton(
            text=f"📦 {p['name']} · ⭐ {p['price']}",
            callback_data=f"product:{p['id']}"
        )])

    rows.append([InlineKeyboardButton(
        text="⬅️ Главное меню", callback_data="home"
    )])

    await call.message.edit_text(
        "🛍 КАТАЛОГ\n\nВыбери товар:",
        reply_markup=kb(rows)
    )
    await call.answer()


@dp.callback_query(F.data.startswith("product:"))
async def show_product(call: CallbackQuery):
    product_id = int(call.data.split(":")[1])
    p = db.execute("""
        SELECT * FROM products
        WHERE id = ? AND active = 1
    """, (product_id,)).fetchone()

    if not p:
        await call.answer("Товар не найден", show_alert=True)
        return

    rows = []
    if p["stock"] > 0:
        rows.append([InlineKeyboardButton(
            text="⭐ Купить сейчас",
            callback_data=f"buy:{p['id']}"
        )])
    rows.append([InlineKeyboardButton(
        text="⬅️ Назад", callback_data="catalog"
    )])

    await call.message.edit_text(
        f"📦 {p['name']}\n\n"
        f"📝 {p['description']}\n\n"
        f"⭐ Цена: {p['price']} Stars\n"
        f"📊 В наличии: {p['stock']} шт.",
        reply_markup=kb(rows)
    )
    await call.answer()


@dp.callback_query(F.data.startswith("buy:"))
async def buy(call: CallbackQuery):
    product_id = int(call.data.split(":")[1])
    p = db.execute("""
        SELECT * FROM products
        WHERE id = ? AND active = 1 AND stock > 0
    """, (product_id,)).fetchone()

    if not p:
        await call.answer("Товар закончился", show_alert=True)
        return

    cursor = db.execute("""
        INSERT INTO orders
        (user_id, product_id, product_name, price, status, created_at)
        VALUES (?, ?, ?, ?, 'pending', ?)
    """, (
        call.from_user.id,
        p["id"],
        p["name"],
        p["price"],
        datetime.now(timezone.utc).isoformat()
    ))
    db.commit()
    order_id = cursor.lastrowid

    try:
        await bot.send_invoice(
            chat_id=call.from_user.id,
            title=p["name"][:32],
            description=f"Заказ №{order_id}",
            payload=f"order:{order_id}",
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(
                label=p["name"][:32],
                amount=p["price"]
            )]
        )
        await call.answer("Счёт отправлен")
    except Exception as e:
        db.execute(
            "UPDATE orders SET status = 'invoice_error' WHERE id = ?",
            (order_id,)
        )
        db.commit()
        print("Invoice error:", repr(e))
        await call.answer(
            "Не удалось создать счёт. Попробуй позже.",
            show_alert=True
        )


@dp.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery):
    try:
        order_id = int(query.invoice_payload.split(":")[1])
        order = db.execute("""
            SELECT * FROM orders
            WHERE id = ? AND user_id = ? AND status = 'pending'
        """, (order_id, query.from_user.id)).fetchone()

        if not order:
            await query.answer(
                ok=False, error_message="Заказ не найден."
            )
            return

        p = db.execute("""
            SELECT * FROM products
            WHERE id = ? AND active = 1
        """, (order["product_id"],)).fetchone()

        if (
            not p or p["stock"] <= 0
            or query.currency != "XTR"
            or query.total_amount != order["price"]
        ):
            await query.answer(
                ok=False, error_message="Товар или цена изменились."
            )
            return

        await query.answer(ok=True)
    except Exception as e:
        print("Precheckout error:", repr(e))
        await query.answer(
            ok=False, error_message="Ошибка проверки заказа."
        )


@dp.message(F.successful_payment)
async def payment_success(message: Message):
    payment = message.successful_payment
    try:
        order_id = int(payment.invoice_payload.split(":")[1])
    except Exception:
        return

    try:
        db.execute("BEGIN IMMEDIATE")
        order = db.execute("""
            SELECT * FROM orders
            WHERE id = ? AND user_id = ? AND status = 'pending'
        """, (order_id, message.from_user.id)).fetchone()

        if not order:
            db.rollback()
            await message.answer(
                "Платёж получен. Обратись в поддержку."
            )
            return

        p = db.execute("""
            SELECT * FROM products
            WHERE id = ? AND active = 1 AND stock > 0
        """, (order["product_id"],)).fetchone()

        if not p:
            db.rollback()
            await message.answer(
                "Платёж получен, заказ требует проверки. "
                "Напиши в поддержку."
            )
            return

        db.execute("""
            UPDATE products SET stock = stock - 1
            WHERE id = ? AND stock > 0
        """, (order["product_id"],))

        db.execute("""
            UPDATE orders
            SET status = 'paid', charge_id = ?
            WHERE id = ? AND status = 'pending'
        """, (payment.telegram_payment_charge_id, order_id))
        db.commit()

    except Exception as e:
        db.rollback()
        print("Payment DB error:", repr(e))
        await message.answer(
            "Платёж получен. Напиши в поддержку для проверки."
        )
        return

    await message.answer(
        f"✅ Оплата получена!\n"
        f"📦 {order['product_name']}\n"
        f"🧾 Заказ №{order_id}\n"
        f"⭐ {order['price']} Stars\n\n"
        f"Поддержка: {SUPPORT}"
    )

    try:
        await bot.send_message(
            ADMIN_ID,
            f"💰 НОВЫЙ ЗАКАЗ\n\n"
            f"Заказ: #{order_id}\n"
            f"Покупатель: {message.from_user.id}\n"
            f"Товар: {order['product_name']}\n"
            f"Сумма: {order['price']} Stars\n\n"
            f"Команда: /done {order_id}"
        )
    except Exception as e:
        print("Admin notification error:", repr(e))


@dp.callback_query(F.data == "orders")
async def my_orders(call: CallbackQuery):
    orders = db.execute("""
        SELECT * FROM orders
        WHERE user_id = ?
        ORDER BY id DESC LIMIT 10
    """, (call.from_user.id,)).fetchall()

    text = "👤 МОИ ЗАКАЗЫ\n\n"
    if not orders:
        text += "Заказов пока нет."
    else:
        for o in orders:
            text += (
                f"№{o['id']} · {o['product_name']}\n"
                f"Статус: {o['status']}\n\n"
            )

    await call.message.edit_text(
        text, reply_markup=back_kb("home")
    )
    await call.answer()


@dp.callback_query(F.data == "admin")
async def admin_panel(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True)
        return

    products = db.execute(
        "SELECT * FROM products ORDER BY id"
    ).fetchall()

    text = "⚙️ АДМИН-ПАНЕЛЬ\n\n"
    for p in products:
        text += (
            f"ID {p['id']} · {p['name']}\n"
            f"Цена: {p['price']} Stars\n"
            f"Остаток: {p['stock']} шт.\n\n"
        )

    text += (
        "Команды:\n"
        "/stock ID КОЛИЧЕСТВО\n"
        "/price ID ЦЕНА\n"
        "/add Название|Описание|Цена|Количество\n"
        "/done ID"
    )

    await call.message.edit_text(
        text, reply_markup=back_kb("home")
    )
    await call.answer()


@dp.message(Command("stock"))
async def change_stock(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        _, pid, amount = message.text.split()
        pid, amount = int(pid), int(amount)
        if amount < 0:
            raise ValueError
        cur = db.execute(
            "UPDATE products SET stock = ? WHERE id = ?",
            (amount, pid)
        )
        db.commit()
        await message.answer(
            "Остаток изменён." if cur.rowcount else "Товар не найден."
        )
    except Exception:
        await message.answer("Формат: /stock ID КОЛИЧЕСТВО")


@dp.message(Command("price"))
async def change_price(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        _, pid, amount = message.text.split()
        pid, amount = int(pid), int(amount)
        if amount <= 0:
            raise ValueError
        cur = db.execute(
            "UPDATE products SET price = ? WHERE id = ?",
            (amount, pid)
        )
        db.commit()
        await message.answer(
            "Цена изменена." if cur.rowcount else "Товар не найден."
        )
    except Exception:
        await message.answer("Формат: /price ID ЦЕНА")


@dp.message(Command("add"))
async def add_product(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        parts = message.text.removeprefix("/add ").split("|")
        if len(parts) != 4:
            raise ValueError
        name, description, price, stock = parts
        price, stock = int(price), int(stock)
        if price <= 0 or stock < 0:
            raise ValueError
        db.execute("""
            INSERT INTO products(name, description, price, stock)
            VALUES (?, ?, ?, ?)
        """, (name.strip(), description.strip(), price, stock))
        db.commit()
        await message.answer("Товар добавлен.")
    except Exception:
        await message.answer(
            "/add Название|Описание|Цена|Количество"
        )


@dp.message(Command("done"))
async def done(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        order_id = int(message.text.split()[1])
        order = db.execute("""
            SELECT * FROM orders
            WHERE id = ? AND status = 'paid'
        """, (order_id,)).fetchone()
        if not order:
            await message.answer("Оплаченный заказ не найден.")
            return
        db.execute(
            "UPDATE orders SET status = 'done' WHERE id = ?",
            (order_id,)
        )
        db.commit()
        await bot.send_message(
            order["user_id"],
            f"✅ Заказ №{order_id} выполнен."
        )
        await message.answer("Заказ отмечен выполненным.")
    except Exception:
        await message.answer("Формат: /done ID")


async def main():
    init_db()
    print("NUMBER SHOP started")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
