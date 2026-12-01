
import asyncio
import logging
import os
import sqlite3

from datetime import datetime
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup,
    InlineKeyboardButton, LabeledPrice, PreCheckoutQuery
)

TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
ADMIN_ID = 7021717575
SUPPORT = "gempip"

if not TOKEN:
    raise RuntimeError("Укажи BOT_TOKEN в переменных хостинга")

logging.basicConfig(level=logging.INFO)

bot = Bot(TOKEN)
dp = Dispatcher()
db = sqlite3.connect("shop.db")
db.row_factory = sqlite3.Row


def init_db():
    db.execute("""
    CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        description TEXT DEFAULT '',
        price INTEGER NOT NULL,
        stock INTEGER DEFAULT 0,
        active INTEGER DEFAULT 1
    )""")

    db.execute("""
    CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        product_name TEXT NOT NULL,
        price INTEGER NOT NULL,
        status TEXT DEFAULT 'pending',
        charge_id TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")

    db.commit()


def keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row]
        for row in rows
    ])


def menu(user_id):
    rows = [
        [("🛍 Каталог", "catalog")],
        [("📦 Мои заказы", "orders")],
        [("💬 Поддержка", "support")]
    ]
    if user_id == ADMIN_ID:
        rows.append([("⚙️ Админ-панель", "admin")])
    return keyboard(rows)


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Добро пожаловать в NUMBER SHOP!",
        reply_markup=menu(message.from_user.id)
    )


@dp.callback_query(F.data == "home")
async def home(call: CallbackQuery):
    await call.answer()
    await call.message.answer(
        "Главное меню:",
        reply_markup=menu(call.from_user.id)
    )


@dp.callback_query(F.data == "support")
async def support(call: CallbackQuery):
    await call.answer()
    await call.message.answer(f"💬 Поддержка: @{SUPPORT}")


@dp.callback_query(F.data == "catalog")
async def catalog(call: CallbackQuery):
    await call.answer()
    products = db.execute(
        "SELECT * FROM products WHERE active=1 AND stock>0"
    ).fetchall()

    if not products:
        await call.message.answer("Сейчас товаров нет.")
        return

    for p in products:
        await call.message.answer(
            f"📦 {p['name']}\n"
            f"{p['description']}\n"
            f"⭐ Цена: {p['price']} Stars\n"
            f"Остаток: {p['stock']}",
            reply_markup=keyboard([
                [(f"Купить ⭐ {p['price']}", f"buy:{p['id']}")]
            ])
        )


@dp.callback_query(F.data.startswith("buy:"))
async def buy(call: CallbackQuery):
    await call.answer()
    try:
        product_id = int(call.data.split(":")[1])
        p = db.execute(
            "SELECT * FROM products WHERE id=? AND active=1",
            (product_id,)
        ).fetchone()

        if not p or p["stock"] <= 0:
            await call.message.answer("Товар закончился.")
            return

        cursor = db.execute(
            """INSERT INTO orders
            (user_id, product_id, product_name, price)
            VALUES (?, ?, ?, ?)""",
            (call.from_user.id, p["id"], p["name"], p["price"])
        )
        order_id = cursor.lastrowid
        db.commit()

        await bot.send_invoice(
            chat_id=call.from_user.id,
            title=p["name"][:32],
            description=(p["description"] or "Цифровой товар")[:255],
            payload=f"order:{order_id}",
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(label=p["name"][:32], amount=p["price"])]
        )
    except Exception:
        logging.exception("INVOICE ERROR")
        await call.message.answer("Ошибка создания счёта. Обратись в поддержку.")


@dp.callback_query(F.data.startswith("cancel:"))
async def cancel_order(call: CallbackQuery):
    await call.answer()
    order_id = int(call.data.split(":")[1])

    order = db.execute(
        "SELECT * FROM orders WHERE id=? AND user_id=?",
        (order_id, call.from_user.id)
    ).fetchone()

    if not order or order["status"] != "pending":
        await call.message.answer("Этот заказ уже нельзя отменить.")
        return

    db.execute(
        "UPDATE orders SET status='cancelled' WHERE id=? AND status='pending'",
        (order_id,)
    )
    db.commit()
    await call.message.answer(f"❌ Заказ #{order_id} отменён.")


@dp.callback_query(F.data == "orders")
async def orders(call: CallbackQuery):
    await call.answer()
    rows = db.execute(
        "SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 20",
        (call.from_user.id,)
    ).fetchall()

    if not rows:
        await call.message.answer("Заказов пока нет.")
        return

    for o in rows:
        text = (
            f"📦 Заказ #{o['id']}\n"
            f"Товар: {o['product_name']}\n"
            f"Цена: {o['price']} ⭐\n"
            f"Статус: {o['status']}\n"
            f"Дата: {o['created_at']}"
        )
        buttons = []
        if o["status"] == "pending":
            buttons.append([("❌ Отменить заказ", f"cancel:{o['id']}")])
        await call.message.answer(
            text,
            reply_markup=keyboard(buttons) if buttons else None
        )


@dp.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery):
    try:
        order_id = int(query.invoice_payload.split(":")[1])
        order = db.execute(
            """SELECT * FROM orders
            WHERE id=? AND user_id=? AND status='pending'""",
            (order_id, query.from_user.id)
        ).fetchone()

        if not order:
            await query.answer(
                ok=False,
                error_message="Заказ отменён или не найден."
            )
            return

        await query.answer(ok=True)
    except Exception:
        logging.exception("PRECHECKOUT ERROR")
        await query.answer(
            ok=False,
            error_message="Ошибка проверки заказа."
        )


@dp.message(F.successful_payment)
async def payment(message: Message):
    payment = message.successful_payment
    order_id = int(payment.invoice_payload.split(":")[1])

    try:
        db.execute("BEGIN IMMEDIATE")
        order = db.execute(
            """SELECT * FROM orders
            WHERE id=? AND user_id=? AND status='pending'""",
            (order_id, message.from_user.id)
        ).fetchone()

        if not order:
            db.rollback()
            await message.answer(
                "Платёж получен. Заказ требует проверки администратором."
            )
            return

        product = db.execute(
            "SELECT * FROM products WHERE id=?",
            (order["product_id"],)
        ).fetchone()

        if not product or product["stock"] <= 0:
            db.rollback()
            await message.answer(
                "Оплата получена, но товар закончился. Обратись в поддержку."
            )
            await bot.send_message(
                ADMIN_ID, f"⚠️ Заказ #{order_id}: проверь остаток товара."
            )
            return

        db.execute(
            "UPDATE products SET stock=stock-1 WHERE id=?",
            (order["product_id"],)
        )
        db.execute(
            """UPDATE orders SET status='paid', charge_id=?
            WHERE id=? AND status='pending'""",
            (payment.telegram_payment_charge_id, order_id)
        )
        db.commit()

        await message.answer(
            f"✅ Оплата получена!\nЗаказ #{order_id}\nОжидай обработки."
        )
        await bot.send_message(
            ADMIN_ID,
            f"💰 Новая оплата!\nЗаказ #{order_id}\n"
            f"Товар: {order['product_name']}\n"
            f"Покупатель: {message.from_user.id}",
            reply_markup=keyboard([
                [("✅ Выполнен", f"done:{order_id}")]
            ])
        )
    except Exception:
        db.rollback()
        logging.exception("PAYMENT ERROR")
        await message.answer("Платёж получен, администратор проверит заказ.")


@dp.callback_query(F.data == "admin")
async def admin(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True)
        return

    await call.answer()
    products = db.execute(
        "SELECT * FROM products ORDER BY id"
    ).fetchall()

    text = "⚙️ АДМИН-ПАНЕЛЬ\n\n"
    for p in products:
        text += (
            f"#{p['id']} {p['name']}\n"
            f"Цена: {p['price']} ⭐ | Остаток: {p['stock']}\n\n"
        )

    await call.message.answer(
        text or "Товаров нет.",
        reply_markup=keyboard([
            [("📋 Заказы", "admin_orders")],
            [("➕ Как добавить товар", "add_help")],
            [("⬅️ Назад", "home")]
        ])
    )


@dp.callback_query(F.data == "admin_orders")
async def admin_orders(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True)
        return

    await call.answer()
    rows = db.execute(
        "SELECT * FROM orders ORDER BY id DESC LIMIT 20"
    ).fetchall()

    if not rows:
        await call.message.answer("Заказов пока нет.")
        return

    for o in rows:
        await call.message.answer(
            f"Заказ #{o['id']}\n"
            f"Покупатель: {o['user_id']}\n"
            f"Товар: {o['product_name']}\n"
            f"Цена: {o['price']} ⭐\n"
            f"Статус: {o['status']}"
        )


@dp.callback_query(F.data.startswith("done:"))
async def done(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True)
        return

    await call.answer()
    order_id = int(call.data.split(":")[1])
    order = db.execute(
        "SELECT * FROM orders WHERE id=? AND status='paid'",
        (order_id,)
    ).fetchone()

    if not order:
        await call.message.answer("Заказ не найден или уже обработан.")
        return

    db.execute(
        "UPDATE orders SET status='done' WHERE id=?",
        (order_id,)
    )
    db.commit()

    await bot.send_message(
        order["user_id"], f"✅ Заказ #{order_id} выполнен!"
    )
    await call.message.answer("Заказ отмечен выполненным.")


@dp.callback_query(F.data == "add_help")
async def add_help(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True)
        return

    await call.answer()
    await call.message.answer(
        "Добавление товара:\n"
        "/add Название | Описание | ЦенаВStars | Остаток\n\n"
        "Пример:\n"
        "/add SIM-карта | Обычная связь | 50 | 10"
    )


@dp.message(Command("add"))
async def add_product(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    try:
        parts = message.text[4:].split("|")
        if len(parts) != 4:
            raise ValueError()

        name, description = parts[0].strip(), parts[1].strip()
        price, stock = int(parts[2]), int(parts[3])

        if not name or price < 1 or stock < 0:
            raise ValueError()

        db.execute(
            """INSERT INTO products(name, description, price, stock)
            VALUES(?,?,?,?)""",
            (name, description, price, stock)
        )
        db.commit()
        await message.answer("✅ Товар добавлен в каталог!")
    except ValueError:
        await message.answer(
            "Формат:\n/add Название | Описание | Цена | Остаток"
        )


@dp.message(Command("stock"))
async def change_stock(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    try:
        product_id, amount = map(int, message.text.split()[1:3])
        if amount < 0:
            raise ValueError()

        cursor = db.execute(
            "UPDATE products SET stock=? WHERE id=?",
            (amount, product_id)
        )
        db.commit()

        if cursor.rowcount:
            await message.answer("✅ Остаток обновлён.")
        else:
            await message.answer("Товар с таким ID не найден.")
    except Exception:
        await message.answer("Формат: /stock ID количество")


async def main():
    init_db()
    logging.info("NUMBER SHOP STARTED")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
