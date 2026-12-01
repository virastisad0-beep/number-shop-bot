import asyncio
import os
import sqlite3
from datetime import datetime

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton,
    LabeledPrice, PreCheckoutQuery
)

TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = 7021717575
SUPPORT = "https://t.me/gempip"

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN")

bot = Bot(TOKEN)
dp = Dispatcher()

db = sqlite3.connect("shop.db")
db.row_factory = sqlite3.Row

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
    created_at TEXT NOT NULL
)
""")

db.commit()


def seed():
    count = db.execute(
        "SELECT COUNT(*) FROM products"
    ).fetchone()[0]

    if count == 0:
        db.executemany(
            """
            INSERT INTO products
            (name, description, price, stock)
            VALUES (?, ?, ?, ?)
            """,
            [
                ("Чехол для телефона", "Защитный чехол", 50, 10),
                ("Брелок", "Аксессуар", 30, 15),
                ("Набор наклеек", "Декоративный набор", 20, 25),
            ]
        )
        db.commit()


seed()


def keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def main_keyboard():
    return keyboard([
        [InlineKeyboardButton(
            text="🛍 Каталог",
            callback_data="catalog"
        )],
        [InlineKeyboardButton(
            text="👤 Мой профиль",
            callback_data="profile"
        )],
        [InlineKeyboardButton(
            text="💬 Поддержка",
            url=SUPPORT
        )]
    ])


def back_button():
    return keyboard([
        [InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data="catalog"
        )]
    ])


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "✨ NUMBER SHOP\n\n"
        "Добро пожаловать в магазин!\n"
        "Выбирай нужный раздел ниже.",
        reply_markup=main_keyboard()
    )


@dp.callback_query(F.data == "catalog")
async def catalog(call: CallbackQuery):
    products = db.execute("""
        SELECT * FROM products
        WHERE active = 1
        ORDER BY id DESC
    """).fetchall()

    rows = []

    for p in products:
        rows.append([
            InlineKeyboardButton(
                text=f"📦 {p['name']} · ⭐ {p['price']}",
                callback_data=f"product:{p['id']}"
            )
        ])

    rows.append([
        InlineKeyboardButton(
            text="⬅️ Главное меню",
            callback_data="home"
        )
    ])

    await call.message.edit_text(
        "🛍 КАТАЛОГ\n\nВыбери товар:",
        reply_markup=keyboard(rows)
    )
    await call.answer()


@dp.callback_query(F.data == "home")
async def home(call: CallbackQuery):
    await call.message.edit_text(
        "✨ NUMBER SHOP\n\nВыбери раздел:",
        reply_markup=main_keyboard()
    )
    await call.answer()


@dp.callback_query(F.data.startswith("product:"))
async def show_product(call: CallbackQuery):
    product_id = int(call.data.split(":")[1])

    p = db.execute(
        "SELECT * FROM products WHERE id = ? AND active = 1",
        (product_id,)
    ).fetchone()

    if not p:
        await call.answer("Товар не найден", show_alert=True)
        return

    text = (
        f"📦 {p['name']}\n\n"
        f"📝 {p['description']}\n\n"
        f"⭐ Цена: {p['price']} Stars\n"
        f"📊 В наличии: {p['stock']} шт."
    )

    rows = []

    if p["stock"] > 0:
        rows.append([
            InlineKeyboardButton(
                text="⭐ Купить сейчас",
                callback_data=f"buy:{p['id']}"
            )
        ])

    rows.append([
        InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data="catalog"
        )
    ])

    await call.message.edit_text(
        text,
        reply_markup=keyboard(rows)
    )
    await call.answer()


@dp.callback_query(F.data.startswith("buy:"))
async def buy(call: CallbackQuery):
    product_id = int(call.data.split(":")[1])

    p = db.execute(
        "SELECT * FROM products WHERE id = ? AND active = 1",
        (product_id,)
    ).fetchone()

    if not p or p["stock"] <= 0:
        await call.answer(
            "Товар закончился",
            show_alert=True
        )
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
        datetime.now().isoformat()
    ))

    db.commit()
    order_id = cursor.lastrowid

    await bot.send_invoice(
        chat_id=call.from_user.id,
        title=p["name"],
        description=f"Заказ №{order_id}",
        payload=f"order:{order_id}",
        provider_token="",
        currency="XTR",
        prices=[
            LabeledPrice(
                label=p["name"],
                amount=p["price"]
            )
        ]
    )

    await call.answer("Счёт отправлен!")


@dp.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery):
    try:
        order_id = int(query.invoice_payload.split(":")[1])

        order = db.execute("""
            SELECT * FROM orders
            WHERE id = ? AND user_id = ? AND status = 'pending'
        """, (order_id, query.from_user.id)).fetchone()

        if not order or query.currency != "XTR":
            await query.answer(
                ok=False,
                error_message="Заказ недоступен."
            )
            return

        if query.total_amount != order["price"]:
            await query.answer(
                ok=False,
                error_message="Неверная сумма."
            )
            return

        p = db.execute("""
            SELECT stock FROM products
            WHERE id = ? AND active = 1
        """, (order["product_id"],)).fetchone()

        if not p or p["stock"] <= 0:
            await query.answer(
                ok=False,
                error_message="Товар закончился."
            )
            return

        await query.answer(ok=True)

    except Exception:
        await query.answer(
            ok=False,
            error_message="Ошибка проверки заказа."
        )


@dp.message(F.successful_payment)
async def payment_success(message: Message):
    payload = message.successful_payment.invoice_payload

    try:
        order_id = int(payload.split(":")[1])
    except Exception:
        return

    order = db.execute("""
        SELECT * FROM orders
        WHERE id = ? AND user_id = ? AND status = 'pending'
    """, (order_id, message.from_user.id)).fetchone()

    if not order:
        await message.answer(
            "Оплата получена. Обратись в поддержку."
        )
        return

    db.execute("BEGIN IMMEDIATE")

    p = db.execute("""
        SELECT stock FROM products
        WHERE id = ? AND active = 1
    """, (order["product_id"],)).fetchone()

    if not p or p["stock"] <= 0:
        db.rollback()
        await message.answer(
            "Оплата получена, но товар требует проверки. "
            "Напиши в поддержку."
        )
        return

    db.execute("""
        UPDATE products SET stock = stock - 1
        WHERE id = ? AND stock > 0
    """, (order["product_id"],))

    db.execute("""
        UPDATE orders SET status = 'paid'
        WHERE id = ? AND status = 'pending'
    """, (order_id,))

    db.commit()

    await message.answer(
        f"✅ Оплата прошла!\n\n"
        f"📦 Товар: {order['product_name']}\n"
        f"🧾 Заказ: #{order_id}\n"
        f"⭐ Оплачено: {order['price']} Stars\n\n"
        f"Поддержка: {SUPPORT}"
    )

    try:
        await bot.send_message(
            ADMIN_ID,
            f"💰 НОВЫЙ ЗАКАЗ\n\n"
            f"Номер: #{order_id}\n"
            f"Покупатель: {message.from_user.id}\n"
            f"Товар: {order['product_name']}\n"
            f"Оплата: {order['price']} Stars\n\n"
            f"Команда: /done {order_id}"
        )
    except Exception as error:
        print("Ошибка отправки админу:", error)


@dp.callback_query(F.data == "profile")
async def profile(call: CallbackQuery):
    orders = db.execute("""
        SELECT * FROM orders
        WHERE user_id = ?
        ORDER BY id DESC LIMIT 10
    """, (call.from_user.id,)).fetchall()

    text = "👤 МОЙ ПРОФИЛЬ\n\n"

    if not orders:
        text += "У тебя пока нет заказов."
    else:
        text += "📋 Последние заказы:\n\n"

        for order in orders:
            text += (
                f"#{order['id']} — {order['product_name']}\n"
                f"Статус: {order['status']}\n\n"
            )

    await call.message.edit_text(
        text,
        reply_markup=keyboard([[
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data="home"
            )
        ]])
    )
    await call.answer()


@dp.message(Command("admin"))
async def admin(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    products = db.execute(
        "SELECT * FROM products ORDER BY id"
    ).fetchall()

    text = "⚙️ АДМИН-ПАНЕЛЬ\n\n"

    for p in products:
        text += (
            f"ID: {p['id']}\n"
            f"📦 {p['name']}\n"
            f"⭐ Цена: {p['price']}\n"
            f"📊 Остаток: {p['stock']}\n\n"
        )

    text += (
        "Команды:\n"
        "/stock ID КОЛИЧЕСТВО\n"
        "/price ID ЦЕНА\n"
        "/add Название|Описание|Цена|Количество\n"
        "/done ID"
    )

    await message.answer(text)


@dp.message(Command("stock"))
async def change_stock(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    try:
        _, product_id, amount = message.text.split()
        product_id = int(product_id)
        amount = int(amount)

        if amount < 0:
            raise ValueError

        cursor = db.execute(
            "UPDATE products SET stock = ? WHERE id = ?",
            (amount, product_id)
        )
        db.commit()

        await message.answer(
            "✅ Остаток обновлён."
            if cursor.rowcount else "Товар не найден."
        )

    except Exception:
        await message.answer(
            "Формат: /stock ID КОЛИЧЕСТВО"
        )


@dp.message(Command("price"))
async def change_price(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    try:
        _, product_id, amount = message.text.split()
        product_id = int(product_id)
        amount = int(amount)

        if amount <= 0:
            raise ValueError

        cursor = db.execute(
            "UPDATE products SET price = ? WHERE id = ?",
            (amount, product_id)
        )
        db.commit()

        await message.answer(
            "✅ Цена обновлена."
            if cursor.rowcount else "Товар не найден."
        )

    except Exception:
        await message.answer(
            "Формат: /price ID ЦЕНА"
        )


@dp.message(Command("add"))
async def add_product(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    try:
        data = message.text.removeprefix("/add ").split("|")

        if len(data) != 4:
            raise ValueError

        name, description, price, stock = data

        price = int(price)
        stock = int(stock)

        if price <= 0 or stock < 0:
            raise ValueError

        db.execute("""
            INSERT INTO products
            (name, description, price, stock)
            VALUES (?, ?, ?, ?)
        """, (name.strip(), description.strip(), price, stock))

        db.commit()
        await message.answer("✅ Товар добавлен.")

    except Exception:
        await message.answer(
            "Формат:\n"
            "/add Название|Описание|Цена|Количество"
        )


@dp.message(Command("done"))
async def complete_order(message: Message):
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

        db.execute("""
            UPDATE orders SET status = 'done'
            WHERE id = ?
        """, (order_id,))
        db.commit()

        await bot.send_message(
            order["user_id"],
            f"✅ Заказ #{order_id} выполнен!"
        )

        await message.answer("✅ Готово!")

    except Exception:
        await message.answer("Формат: /done ID")


async def main():
    print("NUMBER SHOP запущен")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
