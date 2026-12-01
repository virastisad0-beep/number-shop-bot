
import asyncio
import os
import sqlite3
import logging

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup,
    InlineKeyboardButton, LabeledPrice,
    PreCheckoutQuery
)

TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
ADMIN_ID = 7021717575

if not TOKEN:
    raise RuntimeError("Добавь BOT_TOKEN в переменные хостинга")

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
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            product_name TEXT NOT NULL,
            price INTEGER NOT NULL,
            status TEXT DEFAULT 'pending',
            charge_id TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    db.commit()

    count = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    if count == 0:
        db.executemany(
            "INSERT INTO products(name, description, price, stock) VALUES(?,?,?,?)",
            [
                ("Цифровой товар 1", "Демо-товар", 10, 100),
                ("Цифровой товар 2", "Демо-товар", 20, 100),
            ]
        )
        db.commit()

def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row]
        for row in rows
    ])

def main_kb(user_id):
    rows = [
        [("🛍 Каталог", "catalog")],
        [("📦 Мои заказы", "orders")]
    ]
    if user_id == ADMIN_ID:
        rows.append([("⚙️ Админ-панель", "admin")])
    return kb(rows)

@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Добро пожаловать в магазин!",
        reply_markup=main_kb(message.from_user.id)
    )

@dp.callback_query(F.data == "home")
async def home(call: CallbackQuery):
    await call.answer()
    await call.message.answer(
        "Главное меню:",
        reply_markup=main_kb(call.from_user.id)
    )

@dp.callback_query(F.data == "catalog")
async def catalog(call: CallbackQuery):
    await call.answer()
    products = db.execute(
        "SELECT * FROM products WHERE active=1 AND stock>0 ORDER BY id"
    ).fetchall()

    if not products:
        await call.message.answer("Пока товаров нет.")
        return

    for p in products:
        await call.message.answer(
            f"📦 {p['name']}\n"
            f"{p['description']}\n"
            f"⭐ Цена: {p['price']} Stars\n"
            f"Остаток: {p['stock']}",
            reply_markup=kb([
                [(f"Купить за {p['price']} ⭐", f"buy:{p['id']}")]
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
        await call.message.answer(
            "Не удалось создать счёт. Проверь Logs на хостинге."
        )

@dp.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery):
    try:
        order_id = int(query.invoice_payload.split(":")[1])
        order = db.execute(
            "SELECT * FROM orders WHERE id=? AND user_id=? AND status='pending'",
            (order_id, query.from_user.id)
        ).fetchone()

        if not order:
            await query.answer(
                ok=False,
                error_message="Заказ не найден или уже обработан."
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
async def successful_payment(message: Message):
    payment = message.successful_payment
    try:
        order_id = int(payment.invoice_payload.split(":")[1])

        db.execute("BEGIN IMMEDIATE")
        order = db.execute(
            "SELECT * FROM orders WHERE id=? AND user_id=? AND status='pending'",
            (order_id, message.from_user.id)
        ).fetchone()

        if not order:
            db.rollback()
            await message.answer("Платёж получен, заказ требует проверки админом.")
            return

        product = db.execute(
            "SELECT * FROM products WHERE id=?",
            (order["product_id"],)
        ).fetchone()

        if not product or product["stock"] <= 0:
            db.rollback()
            await message.answer(
                "Платёж получен, но товар закончился. Напиши в поддержку магазина."
            )
            await bot.send_message(
                ADMIN_ID,
                f"⚠️ Заказ #{order_id}: оплата получена, но товара нет."
            )
            return

        db.execute(
            "UPDATE products SET stock=stock-1 WHERE id=? AND stock>0",
            (order["product_id"],)
        )
        db.execute(
            """UPDATE orders SET status='paid', charge_id=?
            WHERE id=? AND status='pending'""",
            (payment.telegram_payment_charge_id, order_id)
        )
        db.commit()

        await message.answer(
            f"✅ Оплата прошла!\nЗаказ #{order_id}\n"
            "Администратор скоро обработает заказ."
        )
        await bot.send_message(
            ADMIN_ID,
            f"💰 Новая оплата!\n"
            f"Заказ: #{order_id}\n"
            f"Товар: {order['product_name']}\n"
            f"Сумма: {order['price']} ⭐\n"
            f"Покупатель: {message.from_user.id}",
            reply_markup=kb([
                [( "✅ Выполнен", f"done:{order_id}")]
            ])
        )
    except Exception:
        db.rollback()
        logging.exception("PAYMENT ERROR")
        await message.answer(
            "Платёж получен, но обработка заказа задерживается. Администратор проверит его."
        )

@dp.callback_query(F.data == "orders")
async def orders(call: CallbackQuery):
    await call.answer()
    rows = db.execute(
        "SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10",
        (call.from_user.id,)
    ).fetchall()

    if not rows:
        await call.message.answer("У тебя пока нет заказов.")
        return

    text = "📦 Твои заказы:\n\n"
    for o in rows:
        text += (
            f"#{o['id']} — {o['product_name']}\n"
            f"{o['price']} ⭐ | {o['status']}\n\n"
        )
    await call.message.answer(text)

@dp.callback_query(F.data == "admin")
async def admin(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True)
        return

    await call.answer()
    try:
        products = db.execute(
            "SELECT * FROM products ORDER BY id"
        ).fetchall()
        pending = db.execute(
            "SELECT COUNT(*) FROM orders WHERE status='paid'"
        ).fetchone()[0]

        text = f"⚙️ АДМИН-ПАНЕЛЬ\nОплаченных заказов: {pending}\n\n"
        for p in products:
            text += (
                f"#{p['id']} {p['name']}\n"
                f"Цена: {p['price']} ⭐ | Остаток: {p['stock']}\n\n"
            )

        await call.message.answer(
            text,
            reply_markup=kb([
                [("📦 Все заказы", "admin_orders")],
                [("➕ Добавить товар", "help_add")],
                [("⬅️ Назад", "home")]
            ])
        )
    except Exception:
        logging.exception("ADMIN PANEL ERROR")
        await call.message.answer("Ошибка админ-панели. Проверь Logs.")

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
        await call.message.answer("Заказ не найден или уже выполнен.")
        return

    db.execute(
        "UPDATE orders SET status='done' WHERE id=?",
        (order_id,)
    )
    db.commit()

    await bot.send_message(
        order["user_id"],
        f"✅ Заказ #{order_id} выполнен!"
    )
    await call.message.answer(f"Заказ #{order_id} отмечен выполненным.")

@dp.callback_query(F.data == "help_add")
async def help_add(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True)
        return

    await call.answer()
    await call.message.answer(
        "Для добавления товара используй команду:\n"
        "/add Название | Описание | ЦенаВStars | Остаток\n\n"
        "Пример:\n"
        "/add Наклейки | Набор наклеек | 10 | 50"
    )

@dp.message(Command("add"))
async def add_product(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    try:
        data = message.text[4:].strip().split("|")
        if len(data) != 4:
            raise ValueError()

        name, description = data[0].strip(), data[1].strip()
        price, stock = int(data[2]), int(data[3])

        if not name or price < 1 or stock < 0:
            raise ValueError()

        db.execute(
            """INSERT INTO products(name, description, price, stock)
            VALUES(?,?,?,?)""",
            (name, description, price, stock)
        )
        db.commit()
        await message.answer("✅ Товар добавлен!")
    except ValueError:
        await message.answer(
            "Формат:\n/add Название | Описание | Цена | Остаток"
        )

@dp.message(Command("stock"))
async def stock(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    try:
        product_id, amount = map(int, message.text.split()[1:3])
        if amount < 0:
            raise ValueError()

        db.execute(
            "UPDATE products SET stock=? WHERE id=?",
            (amount, product_id)
        )
        db.commit()
        await message.answer("✅ Остаток обновлён.")
    except Exception:
        await message.answer("Формат: /stock ID количество")

async def main():
    init_db()
    logging.info("BOT STARTED")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
